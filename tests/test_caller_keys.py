"""The caller's own keys (X-Wikifier-Key, X-Hitz-Key, X-Anthropic-Key): used instead of the
server's, required when the server has none, and a refused one named as such.

Runs the real endpoints; only the outgoing request (urlopen for Wikifier, requests.post for
HiTZ) and the enrichment itself are replaced, so nothing goes over the network.
"""

import io
import json
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from reconciliation import standalone_api
from reconciliation.algorithms import Keys, llm_based, wikifier
from reconciliation.standalone_api import app

SERVICE_KEY = "test-service-key"
AUTH = {"X-API-Key": SERVICE_KEY}
ENTITY = {"uri": "u1", "name": "Albert Einstein", "entity_type": "person"}
ENRICH = {
    "wikidata_id": "Q937",
    "wikipedia_url": "https://en.wikipedia.org/wiki/Albert_Einstein",
}
ANNOTATED = {
    "annotations": [
        {
            "url": "http://en.wikipedia.org/wiki/Albert_Einstein",
            "wikiDataItemId": "Q937",
            "title": "Albert Einstein",
            "support": [{"chFrom": 0, "chTo": 200, "prbConfidence": 0.98}],
        }
    ]
}


class FakeWikifier:
    """Stands in for urllib.request.urlopen: records the request, answers with `reply`."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.reply: dict = ANNOTATED

    def __call__(self, request, timeout: float):
        form = dict(urllib.parse.parse_qsl(request.data.decode("utf8")))
        self.requests.append({"url": request.full_url, "form": form})
        return io.BytesIO(json.dumps(self.reply).encode("utf8"))


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    for name in ("WIKIFIER_API_KEY", "HITZ_API_KEY", "ANTHROPIC_API_KEY", *llm_based.REQUIRED_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("API_KEY", SERVICE_KEY)
    return TestClient(app)


@pytest.fixture
def wikifier_org(monkeypatch: pytest.MonkeyPatch) -> FakeWikifier:
    fake = FakeWikifier()
    monkeypatch.setattr(wikifier.urllib.request, "urlopen", fake)
    return fake


def reconcile(client: TestClient, algorithm: str, **headers: str):
    return client.post(
        "/reconcile", params={"algorithm": algorithm}, json=ENTITY, headers={**AUTH, **headers}
    )


# --- wikifier ----------------------------------------------------------------------------------


def test_wikifier_uses_the_callers_key_over_https(
    client: TestClient, wikifier_org: FakeWikifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WIKIFIER_API_KEY", "the-servers-key")

    response = reconcile(client, "wikifier", **{"X-Wikifier-Key": " the-callers-key "})

    assert response.status_code == 200
    assert response.json()["matches"][0]["wikidata_item_id"] == "Q937"
    [sent] = wikifier_org.requests
    assert sent["url"] == "https://www.wikifier.org/annotate-article"
    assert sent["form"]["userKey"] == "the-callers-key"


def test_wikifier_falls_back_to_the_servers_key(
    client: TestClient, wikifier_org: FakeWikifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WIKIFIER_API_KEY", "the-servers-key")

    assert reconcile(client, "wikifier").status_code == 200
    assert wikifier_org.requests[0]["form"]["userKey"] == "the-servers-key"


def test_wikifier_without_any_key_asks_for_the_callers(
    client: TestClient, wikifier_org: FakeWikifier
) -> None:
    response = reconcile(client, "wikifier")

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Algorithm wikifier needs a Wikifier key: send yours in the X-Wikifier-Key header"
    )
    assert wikifier_org.requests == []


def test_a_refused_callers_key_is_a_400_and_never_echoed(
    client: TestClient, wikifier_org: FakeWikifier
) -> None:
    wikifier_org.reply = {"userKey": "wrong-key-1234", "status": "user-key-not-found"}

    response = reconcile(client, "wikifier", **{"X-Wikifier-Key": "wrong-key-1234"})

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Algorithm wikifier: Wikifier refused the key sent in the X-Wikifier-Key header"
    )
    assert "wrong-key-1234" not in response.text


def test_a_refused_servers_key_is_not_configured(
    client: TestClient, wikifier_org: FakeWikifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WIKIFIER_API_KEY", "the-servers-key")
    wikifier_org.reply = {"userKey": "the-servers-key", "status": "user-key-not-found"}

    response = reconcile(client, "wikifier")

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Algorithm wikifier is not configured: Wikifier refused WIKIFIER_API_KEY"
    )


def test_another_wikifier_error_status_is_a_502(
    client: TestClient, wikifier_org: FakeWikifier
) -> None:
    wikifier_org.reply = {"status": "too-many-requests"}

    response = reconcile(client, "wikifier", **{"X-Wikifier-Key": "k"})

    assert response.status_code == 502


# --- llm_based ---------------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int, body: object) -> None:
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body) if not isinstance(body, str) else body

    def json(self) -> object:
        return self._body


@pytest.fixture
def hitz(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []
    reply = {"desambiguation_result": "None", "full_results": []}

    def post(url: str, json: dict, headers: dict, timeout: float) -> FakeResponse:
        calls.append({"url": url, "headers": headers})
        if headers["apikey"] == "unknown-key-0001":
            return FakeResponse(401, {"message": "Authorization Failed"})
        if headers["apikey"] == "malformed-key-0002":  # HiTZ's own answer, 2026-11-27
            return FakeResponse(
                400,
                'property "apikey" validation failed: failed to match pattern '
                '"^[A-Za-z0-9+/=]{32}$" with "malformed-key-0002"',
            )
        return FakeResponse(200, reply)

    monkeypatch.setattr(llm_based.requests, "post", post)
    return calls


def test_llm_based_uses_the_callers_hitz_key(
    client: TestClient, hitz: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HITZ_API_KEY", "the-servers-key")

    response = reconcile(client, "llm_based", **{"X-Hitz-Key": "the-callers-key"})

    assert response.status_code == 200
    assert hitz[0]["headers"] == {"apikey": "the-callers-key"}


def test_llm_based_without_a_key_or_a_local_model_asks_for_the_callers(
    client: TestClient, hitz: list[dict]
) -> None:
    response = reconcile(client, "llm_based")

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Algorithm llm_based needs a HiTZ key: send yours in the X-Hitz-Key header"
    )
    assert hitz == []


@pytest.mark.parametrize("key", ["unknown-key-0001", "malformed-key-0002"])
def test_a_refused_callers_hitz_key_is_a_400(
    client: TestClient, hitz: list[dict], key: str
) -> None:
    response = reconcile(client, "llm_based", **{"X-Hitz-Key": key})

    assert response.status_code == 400
    assert key not in response.text
    assert response.json()["detail"] == (
        "Algorithm llm_based: HiTZ refused the key sent in the X-Hitz-Key header"
    )


def test_keys_do_not_show_their_values() -> None:
    assert repr(Keys(wikifier="secret-1", hitz=None)) == "Keys(sent=['wikifier'])"


# --- /enrich -----------------------------------------------------------------------------------


def test_enrich_without_any_key_asks_for_the_callers(client: TestClient) -> None:
    response = client.post("/enrich", json=ENRICH, headers=AUTH)

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Enrichment needs an Anthropic key: send yours in the X-Anthropic-Key header"
    )


def test_enrich_uses_the_callers_anthropic_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict = {}

    def get_provider(*, api_key: str | None = None):
        seen["api_key"] = api_key
        return object()

    def enrich(request, provider):
        raise ValueError("stop here")

    monkeypatch.setattr(standalone_api, "get_provider", get_provider)
    monkeypatch.setattr(standalone_api, "enrich", enrich)

    response = client.post(
        "/enrich",
        json=ENRICH,
        headers={**AUTH, "X-Anthropic-Key": "the-callers-key"},
    )

    assert response.status_code == 422
    assert seen == {"api_key": "the-callers-key"}
