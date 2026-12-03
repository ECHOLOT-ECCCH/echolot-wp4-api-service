"""Reconciliation algorithms, and the registry the APIs use to pick one by name.

Each algorithm is a module that exposes:

- ``reconcile(entity: Entity, keys: Keys = NO_KEYS) -> ReconciliationResult``
- ``check_configured(keys: Keys = NO_KEYS) -> None``, which raises ``AlgorithmNotConfigured``
  when a key, endpoint or data file the algorithm needs is missing, so callers can fail
  before doing any work (``KeyMissing`` when the caller could send the key)
- ``UPSTREAM_ERRORS``, the exception types that mean a remote service failed

``keys`` are the caller's own keys for the external services an algorithm uses, sent with
the request. A key sent is used instead of the server's own from the environment, so each
caller can use their own account and quota; a server without its own keys serves only
callers who send theirs.

Modules are imported on first use, so an algorithm's dependencies and configuration
only matter once it is selected.

llm_based and rule_based contain the draft implementations, kept as they were; the
package __init__ modules only convert between this API's models and the drafts'
inputs and outputs.
"""

import importlib
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, cast

from reconciliation.models import Entity, ReconciliationResult


class AlgorithmName(str, Enum):
    WIKIFIER = "wikifier"
    LLM_BASED = "llm_based"
    RULE_BASED = "rule_based"


DEFAULT_ALGORITHM = AlgorithmName.WIKIFIER

_MODULES = {
    AlgorithmName.WIKIFIER: "reconciliation.algorithms.wikifier",
    AlgorithmName.LLM_BASED: "reconciliation.algorithms.llm_based",
    AlgorithmName.RULE_BASED: "reconciliation.algorithms.rule_based",
}


class AlgorithmNotConfigured(Exception):
    """A key, endpoint or data file the algorithm needs is not configured."""


@dataclass(frozen=True)
class Keys:
    """The caller's keys for external services, from the request headers X-Wikifier-Key and
    X-Hitz-Key. Never logged, and never put in an error message."""

    wikifier: str | None = None
    hitz: str | None = None

    def __repr__(self) -> str:  # keeps the values out of tracebacks and logs
        sent = [name for name in ("wikifier", "hitz") if getattr(self, name)]
        return f"Keys(sent={sent})"


NO_KEYS = Keys()


class KeyMissing(AlgorithmNotConfigured):
    """The algorithm needs a key for an external service; the caller sent none and the server
    has none of its own."""

    def __init__(self, service: str, header: str) -> None:
        super().__init__(f"needs a {service} key: send yours in the {header} header")


class KeyRefused(Exception):
    """The external service refused the key the caller sent."""

    def __init__(self, service: str, header: str) -> None:
        super().__init__(f"{service} refused the key sent in the {header} header")


class Algorithm(Protocol):
    UPSTREAM_ERRORS: tuple[type[Exception], ...]

    def check_configured(self, keys: Keys = NO_KEYS) -> None: ...

    def reconcile(self, entity: Entity, keys: Keys = NO_KEYS) -> ReconciliationResult: ...


def get_algorithm(name: str) -> Algorithm:
    """Return the algorithm registered under `name`; raises ValueError for an unknown name."""
    return cast(Algorithm, importlib.import_module(_MODULES[AlgorithmName(name)]))


def wikidata_entity_url(qid: str) -> str:
    return f"http://www.wikidata.org/entity/{qid}"
