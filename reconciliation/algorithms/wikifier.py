import json
import os
import re
import urllib.parse
import urllib.request
from urllib.error import URLError

from dotenv import load_dotenv

from reconciliation.algorithms import (
    NO_KEYS,
    AlgorithmNotConfigured,
    KeyMissing,
    KeyRefused,
    Keys,
)
from reconciliation.models import Entity, ReconciliationMatch, ReconciliationResult

load_dotenv()

# https: the key travels in the request body
WIKIFIER_URL = "https://www.wikifier.org/annotate-article"
KEY_HEADER = "X-Wikifier-Key"


class WikifierError(Exception):
    """Wikifier answered with an error status instead of annotations."""


# Network failures and malformed responses from wikifier.org.
UPSTREAM_ERRORS = (TimeoutError, URLError, json.JSONDecodeError, KeyError, WikifierError)


def _key(keys: Keys) -> str | None:
    """The caller's key, else the server's own (WIKIFIER_API_KEY), else None."""
    return keys.wikifier or os.getenv("WIKIFIER_API_KEY") or None


def check_configured(keys: Keys = NO_KEYS) -> None:
    if not _key(keys):
        raise KeyMissing("Wikifier", KEY_HEADER)


def reconcile(entity: Entity, keys: Keys = NO_KEYS) -> ReconciliationResult:
    key = _key(keys)
    if not key:
        raise KeyMissing("Wikifier", KEY_HEADER)
    raw = entity.model_dump_json()
    ch_from, ch_to = _find_name_span(raw, entity.name)
    if ch_from is None:
        return ReconciliationResult(matches=[])

    wikifier_response = _wikify(raw, key)
    if "annotations" not in wikifier_response and wikifier_response.get("status"):
        # e.g. {"userKey": "...", "status": "user-key-not-found"}, with HTTP 200; the reply
        # repeats the key, so it is never logged or passed on
        status = str(wikifier_response["status"])
        if "key" in status:
            if keys.wikifier:
                raise KeyRefused("Wikifier", KEY_HEADER)
            raise AlgorithmNotConfigured("Wikifier refused WIKIFIER_API_KEY")
        raise WikifierError(f"Wikifier answered {status!r}")

    matches = []
    for ann in wikifier_response.get("annotations", []):
        overlapping = [
            s
            for s in ann.get("support", [])
            if _spans_overlap(s["chFrom"], s["chTo"], ch_from, ch_to)
        ]
        if not overlapping:
            continue
        best = max(overlapping, key=lambda s: s.get("prbConfidence", 0))
        matches.append(
            ReconciliationMatch(
                url=ann["url"],
                wikidata_item_id=ann.get("wikiDataItemId"),
                title=ann["title"],
                score=best["prbConfidence"],
            )
        )

    matches.sort(key=lambda m: m.score, reverse=True)
    return ReconciliationResult(matches=matches)


def _wikify(text: str, key: str, lang: str = "en", threshold: float = 0.8) -> dict:
    data = urllib.parse.urlencode(
        [
            ("text", text),
            ("lang", lang),
            ("userKey", key),
            ("pageRankSqThreshold", "%g" % threshold),
            ("applyPageRankSqThreshold", "true"),
            ("nTopDfValuesToIgnore", "200"),
            ("nWordsToIgnoreFromList", "200"),
            ("wikiDataClasses", "true"),
            ("wikiDataClassIds", "false"),
            ("support", "true"),
            ("ranges", "false"),
            ("minLinkFrequency", "2"),
            ("includeCosines", "false"),
            ("maxMentionEntropy", "3"),
        ]
    )
    req = urllib.request.Request(
        WIKIFIER_URL,
        data=data.encode("utf8"),
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as f:
        return json.loads(f.read().decode("utf8"))


def _find_name_span(raw: str, name: str) -> tuple[int, int] | tuple[None, None]:
    m = re.search(r'"name"\s*:\s*"', raw)
    if not m:
        return None, None
    ch_from = m.end()
    return ch_from, ch_from + len(name) - 1


def _spans_overlap(a_from: int, a_to: int, b_from: int, b_to: int) -> bool:
    return a_from <= b_to and b_from <= a_to
