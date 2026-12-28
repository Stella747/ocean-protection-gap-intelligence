"""GET /stats/country/{iso3} and GET /stats/countries - per-country protection stats.

Map-interaction support (country panel, filters, chat); not part of the graded
endpoint contract, and separate from stats.py so /stats/summary is untouched.
Reads data/processed/country_stats.json, built by scripts/build_stats.py from
the definitions in backend/config/metrics.json. 503 when the file is missing.
GET /stats/definitions returns backend/config/metrics.json as is (503 missing, 500 invalid JSON).
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException

from backend.services.query_engine import data_access as da

router = APIRouter()

DEFINITIONS_PATH = Path(__file__).resolve().parents[2] / "config" / "metrics.json"


def _load() -> dict:
    """country_stats.json, read and cached by query_engine.data_access (503 when not built)."""
    try:
        return da.load_country_stats()
    except da.DataNotBuilt as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.get("/stats/countries")
def list_country_stats() -> dict:
    data = _load()
    rows = [
        {
            "iso3": iso3,
            "name": v["name"],
            "pct_protected": v["pct_protected"],
            "pct_highly_protected": v["pct_highly_protected"],
            "pct_important_protected": v["pct_important_protected"],
            "pressure_level": v["pressure_level"],
        }
        for iso3, v in data["countries"].items()
    ]
    return {"generated_at": data["generated_at"], "week": data["week"], "countries": rows}


@router.get("/stats/country/{iso3}")
def get_country_stats(iso3: str) -> dict:
    data = _load()
    entry = data["countries"].get(iso3.upper())
    if entry is None:
        raise HTTPException(status_code=404, detail=f"No stats for ISO3 '{iso3.upper()}'")
    return {"iso3": iso3.upper(), "generated_at": data["generated_at"], "week": data["week"], **entry}


@router.get("/stats/definitions")
def get_definitions() -> dict:
    """Metric definitions exactly as in config/metrics.json; read per request so edits show on refresh."""
    try:
        text = DEFINITIONS_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail=f"Metric definitions file not found at {DEFINITIONS_PATH.name}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"Metric definitions file is not valid JSON: {exc.msg} (line {exc.lineno})")
