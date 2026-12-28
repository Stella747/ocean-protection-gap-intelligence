"""GET /countries, /countries/search, /countries/{iso3}/summary and
/countries/{iso3}/protection.

`/countries` is the one endpoint the BA reference doc already gave as an
example (see challenge-platform/03_scoring_definition.md), so its
`countries` field (a plain list of ISO3 codes) is kept unchanged; names are
added alongside it in `details`. `/summary` extends the same idea to prove
per-country ingestion completeness, not just that *a* country list was returned.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from backend.core.country_names import country_options, display_name, resolve
from backend.core.ground_truth import country_summary, list_countries
from backend.services.protection_stats import get_country_protection as get_country_protection_stats
from backend.services.protection_stats import load_country_stats

router = APIRouter()


def _searchable_codes() -> set[str]:
    """Countries with ingested regions (WDPA) or marine stats (EEZ). The two
    sets overlap but differ, e.g. a territory with an EEZ but no WDPA site."""
    return set(list_countries()) | set(load_country_stats())


@router.get("/countries")
def get_countries() -> dict:
    return {
        "countries": list_countries(),
        "details": country_options(_searchable_codes()),
    }


@router.get("/countries/search")
def search_countries(
    q: str = Query(..., min_length=1, max_length=100, description="Country name or ISO3 code, e.g. 'France' or 'FRA'"),
) -> dict:
    """Resolve free text to one country. `match` is null when the text is
    ambiguous or unknown; `candidates` then lists possible countries."""
    return resolve(q, _searchable_codes())


@router.get("/countries/{iso3}/protection")
def get_country_protection(iso3: str) -> dict:
    """Precomputed marine protection stats (scripts/build_country_stats.py).

    Computing these needs minutes of geometry work for large countries, so it
    happens at build time; this endpoint only reads the result.
    """
    if not load_country_stats():
        raise HTTPException(
            status_code=503,
            detail="Country stats not built - run 'python scripts/build_country_stats.py' first",
        )
    result = get_country_protection_stats(iso3)
    if result is None:
        raise HTTPException(
            status_code=404, detail=f"No marine (EEZ) stats for ISO3 '{iso3.upper()}'"
        )
    # Same short name as the search box ('Bolivia', not 'Bolivia, Plurinational
    # State of'); copy so the cached stats dict isn't mutated.
    return {**result, "name": display_name(result["iso3"])}


@router.get("/countries/{iso3}/summary")
def get_country_summary(iso3: str) -> dict:
    summary = country_summary(iso3)
    if summary is None:
        raise HTTPException(status_code=404, detail=f"No data ingested for ISO3 '{iso3.upper()}'")
    return summary
