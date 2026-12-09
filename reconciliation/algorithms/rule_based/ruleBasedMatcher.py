#!/usr/bin/env python3
import asyncio
import aiohttp
import json
import ssl
import certifi
import re
from typing import Any, Dict, List, Optional, Tuple, Set
import logging
logger = logging.getLogger(__name__)


class RuleBasedMatcher:
    """
    Reconcile entities against multiple services, normalize scores to 0..1,
    filter by threshold, enrich/merge through Wikidata extend, and write JSON output.
    """

    SERVICE_ENDPOINTS = {
        "wikidata": [
            "https://wikidata-reconciliation.wmcloud.org/en/api",
        ],
        "factgrid": [
            "https://database.factgrid.de/reconcile/en/api",
        ],
        "getty": ["https://services.getty.edu/vocab/reconcile/"],
        "gnd": ["https://reconcile.gnd.network/"],
        "orcid": ["https://refine.codefork.com/reconcile/orcid"],
        "viaf": ["https://refine.codefork.com/reconcile/viaf"],
    }

    WD_EXTEND_PROPERTIES = ["P569", "P570", "P245", "P227", "P214", "P496", "P1566","P1667", "P8168"]

    TYPE_MAP = {
        "wikidata": {
            "person": "Q5",
            "place": "Q486972",
            "organization": "Q43229",
        },
        "factgrid": {
            "person": "Q7",
            "place": "Q8",
            "organization": "Q12",
        },
        "getty": {
            "person": "/ulan",
            "place": "/tgn",
            "organization": "/ulan",
        },
        "gnd": {
            "person": "/person",
            "place": "/place",
            "organization": "/corporateBody",
        },
        "orcid": {
            "person": "/person",
            "place": None,
            "organization": None,
        },
        "viaf": {
            "person": "/people/person",
            "place": "/places/place",
            "organization": None,
        },
    }

    ENTITY_SERVICE_FILTERS = {
        "person": {"wikidata", "factgrid", "getty", "gnd", "orcid", "viaf"},
        "place": {"wikidata", "getty", "gnd", "viaf"},
        "organization": {"wikidata", "getty", "gnd", "viaf"},
    }

    # Title stripping remains useful because many supplied names include honorifics
    # like "Mr.", "Ms.", "President", etc. [2][3][4]
    DEFAULT_TITLE_PREFIXES = [
        "mr.", "mrs.", "ms.", "miss", "dr.", "prof.", "professor", "sir", "madam", "madame",
        "his excellency", "her excellency", "his highness", "her highness", "his majesty", "her majesty",
        "prime minister", "president", "vice president", "deputy prime minister", "minister",
        "foreign minister", "ambassador", "secretary general", "secretary-general", "chairman", "chairwoman",
        "speaker", "governor", "mayor", "queen", "king", "prince", "princess", "judge", "prosecutor",
        "colonel", "general", "chief justice", "permanent representative", "special rapporteur",
        "special representative", "director general", "secretary of state"
    ]

    def __init__(
        self,
        timeout: float = 45.0,
        retries: int = 2,
        batch_limit: int = 5,
        strip_titles: bool = True,
        insecure_tls: bool = False,
        threshold: float = 0.9
    ):
        self.timeout = timeout
        self.retries = retries
        self.batch_limit = batch_limit
        self.strip_titles_flag = strip_titles
        self.threshold = threshold
        self.ssl_ctx = self._build_ssl_context(insecure_tls=insecure_tls)

    def match_file(self, source: str) -> Dict[str,  Any]:
        data = self._load_input(source)
        entities = self._validate_entities(data)
        results, error = asyncio.run(self._reconcile_all(entities))
        logger.info(results)
        # matches[record.get('id') or record.get('wikidata') or record.get('ulan')] = res
        # print({"result": results, "error": error})
        dc = {}
        for ob in results:
            dc[ob.get("uri")] = ob.get("matches")
        return dc
        # return {"result": results, "error": error}

    def write_matches(self, results: Dict[str,  Any], output: str) -> None:
        with open(output, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)

    # --------------------
    # Basic helpers
    # --------------------

    def _build_ssl_context(self, insecure_tls: bool) -> Optional[ssl.SSLContext]:
        if insecure_tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        return ssl.create_default_context(cafile=certifi.where())

    def _load_input(self, path: str) -> Dict[str,  Any]:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _validate_entities(self, input_data: Dict[str,  Any]) -> List[Dict[str,  Any]]:
        if isinstance(input_data, dict):
            entities = input_data.get("entities")
        elif isinstance(input_data, list):
            entities = input_data
        else:
            raise ValueError("Input JSON must contain an 'entities' array.")
        if not isinstance(entities, list):
            raise ValueError("Input JSON must contain an 'entities' array.")
        for e in entities:
            if "uri" not in e or "name" not in e:
                raise ValueError("Each entity must have at least 'uri' and 'name'.")
            if "entity_type" not in e:
                e["entity_type"] = "person"
        return entities

    def _strip_titles(self, name: str) -> str:
        s = name.strip()
        low = s.lower()
        changed = True
        while changed:
            changed = False
            for p in self.DEFAULT_TITLE_PREFIXES:
                p_space = p + " "
                if low.startswith(p_space):
                    s = s[len(p_space):].lstrip()
                    low = s.lower()
                    changed = True
                    break
        return s

    def _normalize_getty_id(self, v: str) -> str:
        s = str(v).strip()
        if not s:
            return s
        up = s.upper()
        if up.startswith("HTTP"):
            parts = s.rstrip("/").split("/")
            if len(parts) >= 2:
                vocab = parts[-2].lower()
                num = parts[-1]
                if vocab in ("ulan", "tgn", "aat"):
                    return f"{vocab.upper()}:{num}"
            return s
        if "/" in s:
            left, right = s.split("/", 1)
            return f"{left.upper()}:{right}"
        if ":" in s:
            left, right = s.split(":", 1)
            return f"{left.upper()}:{right}"
        return s # f"ULAN:{s}"

    def _is_empty_like(self, value: Any) -> bool:
        if value is None:
            return True
        if value == [] or value == {}:
            return True
        s = str(value).strip()
        return s in ("", "[]", "{}", "None", "null", "ULAN:[]")

    def _extract_first_str(self, value: Any) -> Optional[str]:
        """
        Extract the first meaningful string from values like:
        [{'str': '500240971'}]
        {'str': '500240971'}
        '500240971'
        []
        """
        if value is None:
            return None

        if isinstance(value, list):
            for item in value:
                extracted = self._extract_first_str(item)
                if extracted:
                    return extracted
            return None

        if isinstance(value, dict):
            if "str" in value and value["str"]:
                return str(value["str"]).strip()
            if "id" in value and value["id"]:
                return str(value["id"]).strip()
            if "name" in value and value["name"]:
                return str(value["name"]).strip()
            if "date" in value and value["date"]:
                return str(value["date"]).strip()
            return None

        s = str(value).strip()
        if self._is_empty_like(s):
            return None
        return s

    def _clean_year_value(self, value: Any) -> Optional[str]:
        """
        Extract YYYY from Wikidata extend date structures like:
        [{'date': '1947-08-08T00:00:00+00:00'}]
        """
        raw = self._extract_first_str(value)
        if not raw:
            return None
        m = re.search(r"(-?\d{3,4})", raw)
        return m.group(1) if m else None

    def _clean_external_id(self, source: str, value: Any) -> Optional[str]:
        raw = self._extract_first_str(value)
        if not raw:
            return None
        if source == "getty":
            raw = self._normalize_getty_id(raw)
            if self._is_empty_like(raw) or raw.endswith(":[]"):
                return None
        return raw

    def _prune_match(self, match: Dict[str,  Any]) -> Dict[str,  Any]:
        for key in ["getty", "gnd", "viaf", "orcid", "factgrid"]:
            if key in match and self._is_empty_like(match[key]):
                del match[key]

        if "information" in match:
            info = match["information"] or {}
            cleaned_info = {}
            birth = self._clean_year_value(info.get("birth_year"))
            death = self._clean_year_value(info.get("death_year"))
            if birth:
                cleaned_info["birth_year"] = birth
            if death:
                cleaned_info["death_year"] = death
            if cleaned_info:
                match["information"] = cleaned_info
            else:
                del match["information"]

        return match

    def _build_entity_url(self, source: str, entity_id: str) -> Optional[str]:
        if source == "wikidata":
            return f"https://www.wikidata.org/entity/{entity_id}"
        if source == "factgrid":
            return f"https://database.factgrid.de/wiki/Item:{entity_id}"
        if source == "viaf":
            return f"http://viaf.org/viaf/{entity_id}"
        if source == "getty":
            gid = self._normalize_getty_id(entity_id)
            if ":" in gid:
                vocab, num = gid.split(":", 1)
                vocab = vocab.lower()
                if vocab in ("ulan", "tgn", "aat"):
                    return f"https://vocab.getty.edu/{vocab}/{num}"
            return None
        if source == "gnd":
            return f"https://d-nb.info/gnd/{entity_id}"
        if source == "orcid":
            return f"https://orcid.org/{entity_id}"
        return None

    # --------------------
    # Query building
    # --------------------

    def _build_properties_for_service(
        self,
        service: str,
        entity_type: str,
        info: Dict[str,  Any]
    ) -> Optional[List[Dict[str,  Any]]]:
        if entity_type != "person":
            return None
        if not isinstance(info, dict):
            return None

        props: List[Dict[str,  Any]] = []
        birth_year = info.get("birth_year")
        death_year = info.get("death_year")
        first_name = info.get("first_name")
        last_name = info.get("last_name")
        nationality = info.get("nationality")

        if service == "wikidata":
            if birth_year:
                props.append({"pid": "P569", "v": str(birth_year)})
            if death_year:
                props.append({"pid": "P570", "v": str(death_year)})
            if first_name:
                props.append({"pid": "P735", "v": str(first_name)})
            if last_name:
                props.append({"pid": "P734", "v": str(last_name)})
            if nationality:
                props.append({"pid": "P27", "v": str(nationality)})

        elif service == "factgrid":
            if birth_year:
                props.append({"pid": "P77", "v": str(birth_year)})
            if death_year:
                props.append({"pid": "P38", "v": str(death_year)})

        elif service == "getty":
            if birth_year:
                props.append({"pid": "birthDate", "v": str(birth_year)})
            if death_year:
                props.append({"pid": "deathDate", "v": str(death_year)})
            if nationality:
                props.append({"pid": "nationality", "v": str(nationality)})
            props.append({"pid": "type", "v": "schema:Person"})

        elif service == "gnd":
            if birth_year:
                props.append({"pid": "dateOfBirth", "v": str(birth_year)})
            if death_year:
                props.append({"pid": "dateOfDeath", "v": str(death_year)})

        return props or None

    def _build_queries_payload(
        self,
        entities: List[Dict[str,  Any]],
        service: str
    ) -> Tuple[Dict[str,  Any], List[int]]:
        queries: Dict[str,  Any] = {}
        index_map: List[int] = []
        allowed_types = {t for t, svcs in self.ENTITY_SERVICE_FILTERS.items() if service in svcs}
        tmap = self.TYPE_MAP.get(service, {})
        q_counter = 0

        for idx, e in enumerate(entities):
            entity_type = (e.get("entity_type") or "").lower()
            if entity_type and entity_type not in allowed_types:
                continue

            name = e.get("name") or ""
            if self.strip_titles_flag and entity_type == "person":
                name = self._strip_titles(name)

            qobj: Dict[str,  Any] = {"query": name, "limit": self.batch_limit}

            svc_type = tmap.get(entity_type)
            if svc_type:
                qobj["type"] = svc_type

            info = e.get("information") or {}
            props = self._build_properties_for_service(service, entity_type, info)
            if props:
                qobj["properties"] = props

            queries[f"q{q_counter}"] = qobj
            index_map.append(idx)
            q_counter += 1

        return queries, index_map

    # --------------------
    # HTTP
    # --------------------

    async def _post_form_json(
        self,
        session: aiohttp.ClientSession,
        url: str,
        field: str,
        payload_obj: Dict[str,  Any]
    ) -> Tuple[Optional[Dict[str,  Any]], Optional[str]]:
        data = {field: json.dumps(payload_obj, ensure_ascii=False)}
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        try:
            async with session.post(
                url,
                data=data,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=self.timeout)
            ) as resp:
                if resp.status != 200:
                    return None, f"{url} HTTP {resp.status}"
                text = await resp.text()
                try:
                    return json.loads(text), None
                except Exception as e:
                    return None, f"{url} JSON parse error: {e}"
        except asyncio.TimeoutError:
            return None, f"{url} timeout"
        except aiohttp.ClientError as e:
            return None, f"{url} http error: {e}"
        except Exception as e:
            return None, f"{url} error: {e}"

    async def _call_with_retries(
        self,
        session: aiohttp.ClientSession,
        service: str,
        queries: Dict[str,  Any]
    ) -> Tuple[Optional[Dict[str,  Any]], Optional[str]]:
        endpoints = self.SERVICE_ENDPOINTS[service]
        last_error = None
        for endpoint in endpoints:
            attempt = 0
            delay = 1.0
            while attempt <= self.retries:
                resp, err = await self._post_form_json(session, endpoint, "queries", queries)
                if err is None and resp is not None:
                    return resp, None
                last_error = f"{endpoint}: {err}"
                attempt += 1
                if attempt <= self.retries:
                    await asyncio.sleep(delay)
                    delay *= 2
        return None, last_error

    # --------------------
    # Score normalization
    # --------------------

    def _normalize_scores_for_query(self, service: str, results: List[Dict[str,  Any]]) -> None:
        if not results:
            return

        if service in ("wikidata", "gnd", "factgrid"):
            for r in results:
                s = r.get("score")
                r["score"] = float(s) / 100.0 if s is not None else None

        elif service in ("viaf", "orcid"):
            for r in results:
                s = r.get("score")
                r["score"] = float(s) if s is not None else None

        elif service == "getty":
            max_s = 0.0
            for r in results:
                s = r.get("score")
                if s is not None:
                    try:
                        max_s = max(max_s, float(s))
                    except Exception:
                        pass
            if max_s > 0:
                # max_s = 0.5 * (1.0 + float(max_s))
                for r in results:
                    s = r.get("score")
                    r["score"] = float(s) / max_s * 0.5 * (1.0 + self.threshold) if s is not None else None
            else:
                for r in results:
                    r["score"] = None

    # --------------------
    # Response normalization
    # --------------------

    def _build_match_obj(
        self,
        service: str,
        rid: str,
        name: str,
        score: Optional[float],
        uri_field: Optional[str]
    ) -> Dict[str,  Any]:
        compact_id = rid
        url = uri_field

        if service == "wikidata":
            if isinstance(rid, str) and rid.startswith("http"):
                compact_id = rid.rstrip("/").split("/")[-1]
            if not url and compact_id:
                url = self._build_entity_url("wikidata", compact_id)

        elif service == "factgrid":
            if isinstance(rid, str) and rid.startswith("http"):
                compact_id = rid.rstrip("/").split("/")[-1]
            if not url and compact_id:
                url = self._build_entity_url("factgrid", compact_id)

        elif service == "viaf":
            if isinstance(rid, str) and rid.startswith("http"):
                compact_id = rid.rstrip("/").split("/")[-1]
            if not url and compact_id:
                url = self._build_entity_url("viaf", compact_id)

        elif service == "getty":
            if isinstance(rid, str):
                compact_id = self._normalize_getty_id(rid)
            if not url and compact_id:
                url = self._build_entity_url("getty", compact_id)

        elif service == "gnd":
            if isinstance(rid, str) and rid.startswith("http"):
                compact_id = rid.rstrip("/").split("/")[-1]
            if not url and compact_id:
                url = self._build_entity_url("gnd", compact_id)

        elif service == "orcid":
            if isinstance(rid, str) and rid.startswith("http"):
                compact_id = rid.rstrip("/").split("/")[-1]
            if not url and compact_id:
                url = self._build_entity_url("orcid", compact_id)

        match_obj: Dict[str,  Any] = {
            "title": name,
            "score": score,
            "url": url,
            "source": service,
            "id": compact_id or rid or "",
        }

        if service == "wikidata" and isinstance(compact_id, str) and compact_id.startswith("Q"):
            match_obj["wikidata_item_id"] = compact_id

        if service == "factgrid" and isinstance(compact_id, str) and compact_id.startswith("Q"):
            match_obj["factgrid_item_id"] = compact_id

        return match_obj

    def _normalize_response_for_service(
        self,
        service: str,
        entities: List[Dict[str,  Any]],
        response: Dict[str,  Any],
        index_map: List[int]
    ) -> Dict[str, List[Dict[str,  Any]]]:
        per_entity_matches: Dict[str, List[Dict[str,  Any]]] = {e["uri"]: [] for e in entities}

        for q_idx, orig_idx in enumerate(index_map):
            qid = f"q{q_idx}"
            block = response.get(qid) or {}
            results = block.get("result") or block.get("results") or []
            self._normalize_scores_for_query(service, results)

            e = entities[orig_idx]
            for r in results:
                rid = r.get("id") or r.get("uri") or ""
                name = r.get("name") or r.get("title") or ""
                score = r.get("score")
                uri_field = r.get("uri")
                m = self._build_match_obj(service, rid, name, score, uri_field)
                if m["score"] is not None and m["score"] >= self.threshold:
                    per_entity_matches[e["uri"]].append(m)

        return per_entity_matches

    def _merge_matches(
        self,
        per_service_matches: List[Dict[str, List[Dict[str,  Any]]]],
        entities: List[Dict[str,  Any]]
    ) -> List[Dict[str,  Any]]:
        merged = []
        for e in entities:
            uri = e["uri"]
            all_matches: List[Dict[str,  Any]] = []
            for svc_dict in per_service_matches:
                all_matches.extend(svc_dict.get(uri, []))

            all_matches.sort(key=lambda x: x.get("score") or 0.0, reverse=True)

            cleaned = []
            for m in all_matches:
                out = {
                    "url": m.get("url"),
                    "title": m.get("title"),
                    # "description": {"name": m.get("title")},
                    "score": m.get("score"),
                    "source": m.get("source"),
                    "id": m.get("id"),
                }
                
                if "wikidata_item_id" in m:
                    out["wikidata_item_id"] = m["wikidata_item_id"]
                if "factgrid_item_id" in m:
                    out["factgrid_item_id"] = m["factgrid_item_id"]
                if "information" in m and m["information"]:
                    out["information"] = m["information"]
                for ext in ("getty", "gnd", "viaf", "orcid", "factgrid"):
                    if ext in m:
                        out[ext] = m[ext]
                cleaned.append(self._prune_match(out))

            merged.append({"uri": uri, "matches": cleaned})
        return merged

    # --------------------
    # Wikidata extend
    # --------------------

    async def _wikidata_extend(
        self,
        session: aiohttp.ClientSession,
        qids: List[str]
    ) -> Tuple[Dict[str, Dict[str,  Any]], Optional[str]]:
        if not qids:
            return {}, None

        wd_eps = self.SERVICE_ENDPOINTS.get("wikidata", [])
        if not wd_eps:
            return {}, "no wikidata endpoint configured"
        endpoint = wd_eps[0]

        payload = {
            "ids": qids,
            "properties": [{"id": pid} for pid in self.WD_EXTEND_PROPERTIES]
        }

        resp, err = await self._post_form_json(session, endpoint, "extend", payload)
        if err or not resp:
            return {}, err or "extend failed"

        out: Dict[str, Dict[str,  Any]] = {}
        rows = resp.get("rows") or {}

        # Response shape follows the format you provided:
        # rows: {Q937: {'P214': [{'str': '75121530'}], 'P569': [{'date': '1879-03-14...'}], ...}} [1]
        for qid, cells in rows.items():
            if isinstance(cells, dict):
                out[qid] = cells

        return out, None

    # --------------------
    # Dedup + enrich
    # --------------------

    def _collapse_and_enrich_with_wikidata(
        self,
        merged: List[Dict[str,  Any]],
        wd_props_by_qid: Dict[str, Dict[str,  Any]]
    ) -> List[Dict[str,  Any]]:
        """
        Enrich Wikidata matches with external IDs and years, then remove redundant
        Getty/GND/VIAF/ORCID/FactGrid matches that correspond to the same entity.
        """
        for ent in merged:
            matches = ent.get("matches", [])
            if not matches:
                continue

            wd_indices = [i for i, m in enumerate(matches) if m.get("wikidata_item_id")]
            if not wd_indices:
                continue

            wd_index = max(wd_indices, key=lambda i: matches[i].get("score") or 0.0)
            wd_match = matches[wd_index]
            qid = wd_match.get("wikidata_item_id")
            if not qid:
                continue

            props = wd_props_by_qid.get(qid, {})

            birth = self._clean_year_value(props.get("P569"))
            death = self._clean_year_value(props.get("P570"))
            info_update = {}
            if birth:
                info_update["birth_year"] = birth
            if death:
                info_update["death_year"] = death
            if info_update:
                wd_match.setdefault("information", {}).update(info_update)

            ulan_id = self._clean_external_id("ulan", props.get("P245"))
            gnd_id = self._clean_external_id("gnd", props.get("P227"))
            viaf_id = self._clean_external_id("viaf", props.get("P214"))
            orcid_id = self._clean_external_id("orcid", props.get("P496"))
            tgn_id = self._clean_external_id("tgn", props.get("P1667"))
            geonames_id = self._clean_external_id("geonames", props.get("P1566"))
            factgrid_id = self._clean_external_id("factgrid", props.get("P8168"))

            if ulan_id:
                wd_match["ulan"] = ulan_id
            if gnd_id:
                wd_match["gnd"] = gnd_id
            if viaf_id:
                wd_match["viaf"] = viaf_id
            if orcid_id:
                wd_match["orcid"] = orcid_id
            if tgn_id:
                wd_match["tgn"] = tgn_id
            if geonames_id:
                wd_match["geonames"] = geonames_id
            if factgrid_id:
                wd_match["factgrid"] = factgrid_id

            to_delete: Set[int] = set()
            for i in wd_indices:
                if i != wd_index:
                    to_delete.add(i)

            ext_keys = set()
            if wd_match.get("ulan"):
                ext_keys.add(("ulan", str(wd_match["ulan"])))
            if wd_match.get("gnd"):
                ext_keys.add(("gnd", str(wd_match["gnd"])))
            if wd_match.get("viaf"):
                ext_keys.add(("viaf", str(wd_match["viaf"])))
            if wd_match.get("orcid"):
                ext_keys.add(("orcid", str(wd_match["orcid"])))
            if wd_match.get("tgn"):
                ext_keys.add(("tgn", str(wd_match["tgn"])))
            if wd_match.get("factgrid"):
                ext_keys.add(("factgrid", str(wd_match["factgrid"])))
            if wd_match.get("geonames"):
                ext_keys.add(("geonames", str(wd_match["geonames"])))

            for i, m in enumerate(matches):
                if i == wd_index or i in to_delete:
                    continue
                src = (m.get("source") or "").lower()
                mid = str(m.get("id") or "")
                if not src or not mid:
                    continue

                if src == "ulan":
                    key = ("ulan", self._normalize_getty_id(mid))
                else:
                    key = (src, mid)

                if key in ext_keys:
                    to_delete.add(i)

            if to_delete:
                ent["matches"] = [self._prune_match(m) for idx, m in enumerate(matches) if idx not in to_delete]
            else:
                ent["matches"] = [self._prune_match(m) for m in matches]

        return merged

    # --------------------
    # Main async orchestration
    # --------------------

    async def _reconcile_all(
        self,
        entities: List[Dict[str,  Any]]
    ) -> Tuple[List[Dict[str,  Any]], Optional[str]]:
        errors: List[str] = []
        per_service_results: List[Dict[str, List[Dict[str,  Any]]]] = []

        connector_kwargs = {}
        if self.ssl_ctx is not None:
            connector_kwargs["ssl"] = self.ssl_ctx

        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(**connector_kwargs)
        ) as session:
            tasks = []

            for svc in ["wikidata", "factgrid", # "getty",
                        "gnd", "orcid", "viaf"]:
                queries, index_map = self._build_queries_payload(entities, svc)
                if not queries:
                    per_service_results.append({e["uri"]: [] for e in entities})
                    continue
                tasks.append(
                    (svc, index_map, asyncio.create_task(self._call_with_retries(session, svc, queries)))
                )

            for svc, index_map, task in tasks:
                resp, err = await task
                if err:
                    errors.append(f"{svc}: {err}")
                    per_service_results.append({e["uri"]: [] for e in entities})
                else:
                    normalized = self._normalize_response_for_service(svc, entities, resp, index_map)
                    per_service_results.append(normalized)

            merged = self._merge_matches(per_service_results, entities)

            qids: Set[str] = set()
            for ent in merged:
                for m in ent.get("matches", []):
                    qid = m.get("wikidata_item_id")
                    if qid:
                        qids.add(qid)

            wd_props_by_qid: Dict[str, Dict[str,  Any]] = {}
            if qids:
                qid_list = sorted(qids)
                batch_size = 50
                for i in range(0, len(qid_list), batch_size):
                    chunk = qid_list[i:i + batch_size]
                    props_chunk, err = await self._wikidata_extend(session, chunk)
                    if err:
                        errors.append(f"wikidata-extend: {err}")
                    wd_props_by_qid.update(props_chunk)

            merged = self._collapse_and_enrich_with_wikidata(merged, wd_props_by_qid)

            for ent in merged:
                ent["matches"] = [self._prune_match(m) for m in ent.get("matches", [])]

        error_str = "; ".join(errors) if errors else None
        return merged, error_str


if __name__ == "__main__":
    import argparse
    import time

    parser = argparse.ArgumentParser(
        description="Reconcile JSON entities against Wikidata, FactGrid, Getty, GND, ORCID and VIAF."
    )
    parser.add_argument("input", help="Path to input JSON")
    parser.add_argument("output", help="Path to output JSON")
    parser.add_argument("--timeout", type=float, default=45.0, help="Per-request timeout")
    parser.add_argument("--retries", type=int, default=2, help="Retries per endpoint")
    parser.add_argument("--limit", type=int, default=5, help="Result limit per service/entity")
    parser.add_argument("--threshold", type=float, default=0.9, help="Normalized score threshold")
    parser.add_argument("--no-strip-titles", action="store_true", help="Disable title stripping")
    parser.add_argument("--insecure", action="store_true", help="Disable TLS verification")
    args = parser.parse_args()

    matcher = RuleBasedMatcher(
        timeout=args.timeout,
        retries=args.retries,
        batch_limit=args.limit,
        strip_titles=not args.no_strip_titles,
        insecure_tls=args.insecure,
        threshold=args.threshold
    )

    t0 = time.perf_counter()
    results = matcher.match_file(args.input)
    print(results)
    matcher.write_matches(results, args.output)
    elapsed = time.perf_counter() - t0

    print(f"Time elapsed {elapsed:.2f} secs")
    print(f"Wrote results to {args.output}")
    if results.get("error"):
        print(f"Completed with errors: {results['error']}")
