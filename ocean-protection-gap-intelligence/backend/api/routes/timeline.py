"""GET /stats/timeline - how much of a country's sea was protected, year by year.

Reads data/processed/timeline.json, built by scripts/build_timeline.py (same method and
definitions as country_stats.json, counting only sites designated up to each year); the
reader is backend/services/timeline_stats.py, shared with the chat. Without a country the
world total is returned (all national waters; the high seas are not included). 503 when the
file is not built, 404 for a country with no figures. Nothing is computed per request.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend.services import timeline_stats as ts

router = APIRouter()


@router.get("/stats/timeline")
def get_timeline(country: str = "") -> dict:
    try:
        data = ts.load_timeline()
    except ts.TimelineNotBuilt:
        raise HTTPException(status_code=503, detail="The protection timeline has not been built yet.") from None
    found = ts.record_for(data, country)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No timeline for '{country.strip().upper()}'")
    code, record = found
    return {
        "iso3": code,
        "generated_at": data["generated_at"],
        "week": data["week"],
        "years": data["years"],
        **record,
        "notes": data["notes"],
    }
