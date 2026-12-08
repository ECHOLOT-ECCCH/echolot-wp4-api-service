from pydantic import BaseModel


class Entity(BaseModel):
    uri: str
    name: str
    entity_type: str
    identifiers: dict[str, str] = {}
    # Lists occur in Echolot exports, e.g. several "publication" titles for one author.
    information: dict[str, str | list[str]] = {}
    context: str = ""


class ReconciliationMatch(BaseModel):
    url: str
    title: str
    score: float
    wikidata_item_id: str | None = None
    ulan_id: str | None = None
    gnd_item_id: str | None = None
    viaf_item_id: str | None = None
    orcid_item_id: str | None = None
    tgn_item_id: str | None = None
    factgrid_item_id: str | None = None
    geonames_item_id: str | None = None


class ReconciliationResult(BaseModel):
    matches: list[ReconciliationMatch]
