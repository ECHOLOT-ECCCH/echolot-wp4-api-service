# Changelog

What was added when, by commit, newest first. Each section names the branch the commits are on;
`main` is what has been merged. The ECHOLOT workbench that calls this API
([echolot-wp4-agentic-app](https://github.com/ECHOLOT-ECCCH/echolot-wp4-agentic-app)) keeps its
own changelog and decision log.

The history starts on 2026-12-03 with a fresh first commit (the workbench's DECISIONS
2026-12-03): it holds exactly the files of the earlier repository's `main` at `0ba2fea`, which is
kept private as an archive. The hashes in the sections below the first commit are commits of
that repository.

## Branch `docs/fresh-start` (2026-12-03, through a pull request)

| Commit | Date | Author | What it adds | Where |
|---|---|---|---|---|
| (this commit) | 2026-12-03 | andrazrepar | **A fresh start, the note** (owner): where the history starts; the hash of `8cde132` filled in below | `CHANGELOG.md` |

## The first commit (2026-12-03, pushed directly to the new repository)

| Commit | Date | Author | What it adds | Where |
|---|---|---|---|---|
| `64b53c2` | 2026-12-03 | andrazrepar | **A fresh start** (owner): the files of the earlier repository's `main` at `0ba2fea`, without its history; pzajec named as co-author | all files |

## Branch `docs/no-deployment-details` (2026-12-02, through a pull request)

| Commit | Date | Author | What it adds | Where |
|---|---|---|---|---|
| `8cde132` | 2026-12-02 | andrazrepar | **No deployment details in the repository** (owner): the deployments table and the rows that recorded a deployment taken out, a docstring made generic; deployments are no longer recorded here | `CHANGELOG.md`, `README.md`, `reconciliation/standalone_api.py` |

## Branch `feat/caller-keys` (merged into `main` on 2026-12-02 as `85e61c8`, pull request #1)

Callers bring their own keys: the ECHOLOT workbench lets each user enter their Wikifier and HiTZ
keys, and its runner sends them with each request (the workbench's DECISIONS 2026-11-27).

| Commit | Date | Author | What it adds | Where |
|---|---|---|---|---|
| `2938739` | 2026-12-02 | andrazrepar | **The caller's own keys:** `X-Wikifier-Key`, `X-Hitz-Key` and `X-Anthropic-Key` (for `/enrich`) are used instead of the server's keys, which become optional. Without a key from either, `400` names the key and its header; a refused key the caller sent is a `400`, the server's a `503` as before. **Wikifier over https**, and a key Wikifier does not know (HTTP 200 with `"status": "user-key-not-found"`) is reported as refused instead of as "no match". | `reconciliation/algorithms/`, `reconciliation/standalone_api.py`, `reconciliation/enrichment/llm.py`, `tests/test_caller_keys.py`, `README.md`, `.env.example` |

## `main` after the merge of 2026-11-24

New work branches off `main` and is merged back into it.

| Commit | Date | Author | What it adds | Where |
|---|---|---|---|---|
| `579e4f1` | 2026-11-24 | andrazrepar | The merge of `feat/hardening`, and with it `feat/wikidata-statements` and `llm-and-rule-based` (pzajec agreed) | |

## Branch `feat/hardening` (merged into `main` on 2026-11-24; built on `feat/wikidata-statements`)

Running ECHOLOT more safely on a shared host (the workbench's milestone 6, M6.5).

| Commit | Date | Author | What it adds | Where |
|---|---|---|---|---|
| `7266df4` | 2026-11-24 | andrazrepar | The three branches marked as merged into `main`, and the hashes filled in | `CHANGELOG.md` |
| `20e7e93` | 2026-11-24 | andrazrepar | **The image runs as a user** (`echolot`, uid 10001), not root; it writes only to `/tmp`, and a mounted datasheet must be readable by it. **`API_DOCS=false`** turns off `/docs`, `/redoc` and `/openapi.json`, which answer without a key (on by default). | `Dockerfile`, `reconciliation/standalone_api.py`, `tests/test_api_docs.py`, `README.md`, `.env.example` |

## Branch `feat/wikidata-statements` (merged into `main` on 2026-11-24; built on `llm-and-rule-based`)

| Commit | Date | Author | What it adds | Where |
|---|---|---|---|---|
| `8f9d2f4` | 2026-11-12 | andrazrepar | The hash of `ce6175f` filled in below | `CHANGELOG.md` |
| `ce6175f` | 2026-11-12 | andrazrepar | **`llm_based` through HiTZ's hosted service:** with `HITZ_API_KEY` set, each entity goes to `POST https://zerbitzuak.hitz.eus/api/reconciliation` (the Latxa pipeline of the draft, run by HiTZ) instead of the local draft and its OpenAI-compatible endpoint; same match format. A key HiTZ refuses gives 503 instead of 502. Tests with a fake HiTZ. | `reconciliation/algorithms/llm_based/__init__.py`, `standalone_api.py`, `tests/test_llm_based_hitz.py`, `README.md`, `.env.example` |
| `d0af95e` | 2026-11-12 | andrazrepar | This changelog | `CHANGELOG.md` |
| `eecc6a9` | 2026-11-11 | andrazrepar | **`POST /wikidata/statements`:** what Wikidata holds for up to 50 items as values a script can use. Item values come with QID and label, dates at their precision, quantities with their unit, preferred values first. Without `properties`, every property with a count and one example (exploring); with `properties`, every value of those (extracting). The first tests in this branch, with pytest as a dev dependency; a README section. | `reconciliation/enrichment/statements.py`, `models.py`, `standalone_api.py`, `tests/test_statements_api.py`, `README.md` |

## Branch `llm-and-rule-based` (merged into `main` on 2026-11-24, with pzajec's agreement)

| Commit | Date | Author | What it adds |
|---|---|---|---|
| `bdfd048` | 2026-11-10 | pzajec | The `llm_based` and `rule_based` algorithms beside `wikifier`, chosen per request with `?algorithm=`, adapted from the drafts in [echolot-WP4](https://github.com/ECHOLOT-ECCCH/echolot-WP4) |

## Branch `feat/enrich-model-and-key` (not merged; not part of the branches above)

| Commit | Date | Author | What it adds |
|---|---|---|---|
| `3d26da8` | 2026-11-05 | andrazrepar | `/enrich` callers choose the model and can send their own LLM key (`X-LLM-API-Key`), with tests |

## `main`

| Commit | Date | Author | What it adds |
|---|---|---|---|
| `1d6b173` | 2026-10-28 | andrazrepar | The repository is named echolot-wp4-api-service |
| `59961cc` | 2026-10-28 | andrazrepar | `POST /enrich`: suggested Wikidata statements for an item from its Wikipedia article, by an LLM |
| `9464611` | 2026-08-28 | pzajec | The reconciliation API (Wikifier), with Prefect and the standalone API |
| `508d364`, `920c88b` | 2026-06-17 | pzajec | The first commits |
