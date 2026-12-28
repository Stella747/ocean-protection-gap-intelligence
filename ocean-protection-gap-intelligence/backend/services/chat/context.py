"""Selected-region context for the chat (spec milestone 2026-11-28, criterion chat-region-data).

The page sends the region the user clicked as `selected_region`. This module is the one
security boundary for it: an allowlist of six public fields, bounded, never geometry, never
uploaded data. Anything invalid is treated as "no selection". The reply is deterministic
(no language model), so the answer does not depend on Bedrock.
"""
from __future__ import annotations

import math
import re

from backend.services.chat import entities
from backend.services.query_engine import ontology

MAX_TEXT = 120
FIELDS = ("region_id", "name", "dataset", "region_type", "iso3", "area_km2")
# Dataset ids the map can show (the ontology ids plus the two WDPA site-type layers).
# UPLOADED is deliberately absent: the user's own files are never sent to chat.
DATASETS = frozenset(entities.DATASET_IDS) | {"MPA", "OECM"}
REGION_TYPES = frozenset(ontology.ids("region_type"))
_TYPE_LABEL = {
    "protected_area": "protected area",
    "important_area": "important area",
    "pressure": "pressure layer",
}
_ISO3 = re.compile(r"^[A-Za-z]{3}$")
# Several countries are written "AUS;NZL" or "AUS,NZL" in the datasets.
_ISO3_LIST = re.compile(r"^[A-Za-z]{3}(?:\s*[;,]\s*[A-Za-z]{3}){0,19}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

NO_SELECTION_REPLY = "No region is selected. Click a region on the map, then ask again."

# "the region currently selected", "this selected region", "tell me about this region",
# "the currently selected area". "selected country" is not matched: that stays with the country rules.
_NOUN = r"(?:region|area|site|zone|feature|polygon)"
_ASKS_SELECTED = re.compile(
    rf"\b(?:selected|chosen|clicked|highlighted)\s+(?:map\s+)?{_NOUN}\b"
    rf"|\b{_NOUN}\b(?:\W+\w+){{0,3}}?\W+(?:currently\s+)?(?:selected|chosen|clicked|highlighted)\b"
    rf"|\b(?:about|describe|explain|summari[sz]e|details? (?:of|on|for)|info(?:rmation)? (?:on|about))\s+(?:this|the|that)\s+{_NOUN}\b"
    rf"|\bwhat(?:'s| is)\s+(?:this|that)\s+{_NOUN}\b",
    re.IGNORECASE,
)
_COUNTRY_SELECTED = re.compile(r"\b(?:selected|chosen)\s+countr(?:y|ies)\b", re.IGNORECASE)


def asks_about_selected_region(message: str) -> bool:
    """True for questions about the selected map region, not the selected country."""
    if not isinstance(message, str) or _COUNTRY_SELECTED.search(message):
        return False
    return bool(_ASKS_SELECTED.search(message))


def _text(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = _CONTROL.sub(" ", value).strip()
    return value if 0 < len(value) <= MAX_TEXT else None


def sanitise_selected_region(raw) -> dict | None:
    """Return the cleaned region (only the six known fields) or None when absent or invalid.

    Needs at least a name and a known dataset. Unknown keys (geometry, properties, anything else)
    are dropped. UPLOADED and unknown datasets or region types make the whole object invalid.
    """
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    name = _text(raw.get("name"))
    dataset = raw.get("dataset")
    if name is None or not isinstance(dataset, str) or dataset not in DATASETS:
        return None
    out["name"], out["dataset"] = name, dataset
    region_id = _text(raw.get("region_id"))
    if region_id is not None:
        out["region_id"] = region_id
    rtype = raw.get("region_type")
    if isinstance(rtype, str) and rtype in REGION_TYPES:
        out["region_type"] = rtype
    iso3 = raw.get("iso3")
    if isinstance(iso3, str) and _ISO3_LIST.match(iso3.strip()):
        out["iso3"] = re.sub(r"\s+", "", iso3).upper()
    area = raw.get("area_km2")
    if isinstance(area, (int, float)) and not isinstance(area, bool) and math.isfinite(area) and area >= 0:
        out["area_km2"] = float(area)
    return out


def selected_region_reply(region: dict | None) -> dict:
    """The ChatResponse for a question about the selected region (deterministic, no model)."""
    if region is None:
        return _response(NO_SELECTION_REPLY, False)
    dataset = region["dataset"]
    rtype = region.get("region_type")
    first = f"{region['name']} is selected on the map. It is in the {dataset} dataset"
    first += f" and is an {_TYPE_LABEL[rtype]}." if rtype == "important_area" else (
        f" and is a {_TYPE_LABEL[rtype]}." if rtype else ".")
    facts = []
    if "area_km2" in region:
        facts.append(f"Its area is {region['area_km2']:,.0f} km2.")
    if "iso3" in region:
        facts.append(f"Countries: {region['iso3'].replace(';', ', ').replace(',', ', ').replace(',  ', ', ')}.")
    if not facts:
        facts.append("No area or country is recorded for it in the map layer.")
    return _response(" ".join([first, *facts, f"Source: {dataset} map layer."]), dataset == "IMMA")


def _response(text: str, imma: bool) -> dict:
    return {"reply": text, "intent": "selected_region_summary", "commands": [], "offer": None,
            "table": None, "week": None, "tools": [], "imma_derived": imma}
