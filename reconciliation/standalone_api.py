import json
import logging
import os
import secrets
from typing import Annotated
from urllib.error import URLError

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Security, status
from fastapi.security import APIKeyHeader
from pydantic import BaseModel

from reconciliation.algorithms import (
    DEFAULT_ALGORITHM,
    AlgorithmName,
    AlgorithmNotConfigured,
    KeyMissing,
    KeyRefused,
    Keys,
    get_algorithm,
)
from reconciliation.enrichment.llm import (
    LLMError,
    LLMKeyMissing,
    LLMNotConfigured,
    get_provider,
)
from reconciliation.enrichment.models import (
    EnrichmentRequest,
    EnrichmentResult,
    StatementsRequest,
    StatementsResult,
)
from reconciliation.enrichment.service import enrich
from reconciliation.enrichment.statements import statements
from reconciliation.enrichment.wikimedia import NotFound, UpstreamError
from reconciliation.models import Entity, ReconciliationMatch

logger = logging.getLogger(__name__)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def docs_enabled() -> bool:
    """``API_DOCS=false`` turns off /docs, /redoc and /openapi.json, which answer without a key
    (on by default; turn them off where the API is public)."""
    return os.getenv("API_DOCS", "true").strip().lower() not in ("0", "false", "no", "off")


_DOCS = docs_enabled()
app = FastAPI(
    title="ECHOLOT Standalone Reconciliation API",
    version="0.1.0",
    docs_url="/docs" if _DOCS else None,
    redoc_url="/redoc" if _DOCS else None,
    openapi_url="/openapi.json" if _DOCS else None,
)


class EntityResult(BaseModel):
    uri: str
    algorithm: AlgorithmName
    matches: list[ReconciliationMatch]


def require_api_key(provided_key: str | None = Security(api_key_header)) -> None:
    expected_key = os.getenv("API_KEY")
    if not expected_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="API key is not configured",
        )
    if provided_key is None or not secrets.compare_digest(provided_key, expected_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )


def _sent(value: str | None) -> str | None:
    return (value or "").strip() or None


def caller_keys(
    x_wikifier_key: Annotated[
        str | None,
        Header(description="Your Wikifier key, for algorithm=wikifier (free at wikifier.org)"),
    ] = None,
    x_hitz_key: Annotated[
        str | None,
        Header(description="Your HiTZ key, for algorithm=llm_based (zerbitzuak.hitz.eus)"),
    ] = None,
) -> Keys:
    """The caller's own keys for the algorithms' external services. A key sent is used instead
    of the server's own; a server without its own keys needs them. Never logged."""
    return Keys(wikifier=_sent(x_wikifier_key), hitz=_sent(x_hitz_key))


def _not_configured(algorithm: AlgorithmName, exc: AlgorithmNotConfigured) -> HTTPException:
    if isinstance(exc, KeyMissing):  # the caller can fix it by sending a key: not a 503
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"Algorithm {algorithm.value} {exc}"
        )
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"Algorithm {algorithm.value} is not configured: {exc}",
    )


@app.get("/health", include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/reconcile",
    response_model=EntityResult,
    dependencies=[Security(require_api_key)],
)
def reconcile_entity(
    entity: Entity,
    keys: Annotated[Keys, Depends(caller_keys)],
    algorithm: Annotated[
        AlgorithmName, Query(description="Reconciliation approach to run")
    ] = DEFAULT_ALGORITHM,
) -> EntityResult:
    implementation = get_algorithm(algorithm)
    try:
        implementation.check_configured(keys)
    except AlgorithmNotConfigured as exc:
        raise _not_configured(algorithm, exc) from exc

    try:
        result = implementation.reconcile(entity, keys)
    except AlgorithmNotConfigured as exc:  # found only when calling, e.g. the server's key refused
        raise _not_configured(algorithm, exc) from exc
    except KeyRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"Algorithm {algorithm.value}: {exc}"
        ) from exc
    except implementation.UPSTREAM_ERRORS as exc:
        logger.exception("%s request failed for %s", algorithm.value, entity.uri)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Reconciliation service request failed",
        ) from exc

    return EntityResult(uri=entity.uri, algorithm=algorithm, matches=result.matches)


@app.post(
    "/enrich",
    response_model=EnrichmentResult,
    dependencies=[Security(require_api_key)],
)
def enrich_entity(
    request: EnrichmentRequest,
    x_anthropic_key: Annotated[
        str | None,
        Header(description="Your Anthropic key; used instead of the server's own"),
    ] = None,
) -> EnrichmentResult:
    try:
        provider = get_provider(api_key=_sent(x_anthropic_key))
    except LLMKeyMissing as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enrichment needs an Anthropic key: send yours in the X-Anthropic-Key header",
        ) from exc
    except LLMNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"LLM is not configured: {exc}",
        ) from exc

    try:
        return enrich(request, provider)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except NotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except LLMError as exc:
        logger.exception("LLM request failed for %s", request.wikidata_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM request failed: {exc}",
        ) from exc
    except (TimeoutError, URLError, UpstreamError, json.JSONDecodeError, KeyError) as exc:
        logger.exception("Wikimedia request failed for %s", request.wikidata_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Wikidata or Wikipedia request failed",
        ) from exc


@app.post(
    "/wikidata/statements",
    response_model=StatementsResult,
    response_model_exclude_none=True,
    dependencies=[Security(require_api_key)],
)
def wikidata_statements(request: StatementsRequest) -> StatementsResult:
    try:
        return statements(request)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except (TimeoutError, URLError, UpstreamError, json.JSONDecodeError, KeyError) as exc:
        logger.exception("Wikidata request failed for %s", request.ids)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Wikidata request failed",
        ) from exc
