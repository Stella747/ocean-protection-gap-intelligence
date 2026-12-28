"""GET /gaps - unprotected parts of important areas, for the map's gaps mode.

NOT part of the official grading. Serves the file built offline by
scripts/build_gaps.py (data/processed/gaps/week{N}.parquet): one row per
important-area feature that has a gap (important area minus protection).

Conventions follow regions.py: relative data path, lru_cache'd parquet read
(a rebuild needs a server restart, as for the other data routes), 503 with a
build hint when the file is missing, filters ANDed before sampling, and the
extra top-level members `matched` (count after filters, before sampling) and
`summary` (per dataset, over the matched rows, before sampling).

Filters: `types` (comma-separated dataset ids, case-insensitive; unknown ids
match nothing) and `iso3` (exact token match on the semicolon-separated iso3;
a sovereign code also matches its territory codes, like /regions). Sampling
reuses regions._sample_equal_share. The builder already simplified the
geometry, so it is not simplified again. `source_iso3` is not returned.
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
from fastapi import APIRouter, HTTPException, Query

from backend.api.routes.regions import _sample_equal_share
from backend.services.query_engine import data_access as da

router = APIRouter()

PROPERTIES = ["region_id", "dataset", "name", "iso3", "area_km2", "gap_km2", "pct_unprotected"]


def _gap_frame(week: int | None) -> gpd.GeoDataFrame:
    """Weekly gap file (default: the newest), read and cached by query_engine.data_access.

    Restart the server after a rebuild. A missing file is the same 503 as before.
    """
    try:
        return da.load_gaps(week if week is not None else da.newest_gap_week())
    except da.DataNotBuilt as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.get("/gaps")
def get_gaps(
    types: str | None = Query(
        None,
        description="Comma-separated dataset ids (case-insensitive), e.g. EBSA,IMMA. "
        "Absent or empty = every dataset in the file. Unknown ids match nothing.",
    ),
    iso3: str | None = Query(
        None,
        description="One sovereign or territory ISO3 code, matched against the semicolon-separated "
        "iso3 of each gap. A sovereign code also matches its territory codes (iso3=FRA includes NCL).",
    ),
    week: int | None = Query(None, ge=1, le=6, description="Weekly gap file; default = newest built week"),
    limit: int = Query(1000, ge=1, le=5000, description="Max features to return (equal share per dataset)"),
) -> dict:
    gdf = _gap_frame(week)

    if types is not None and types.strip():
        wanted_types = {t.strip().upper() for t in types.split(",") if t.strip()}
        gdf = gdf[gdf["dataset"].str.upper().isin(wanted_types)]
    if iso3 is not None and iso3.strip():
        code = iso3.strip().upper()
        wanted = {code} | set(da.territories_by_sovereign().get(code, ()))
        gdf = gdf[
            gdf["iso3"].fillna("").map(lambda s: not wanted.isdisjoint(t.strip().upper() for t in s.split(";"))).astype(bool)
        ]

    matched = len(gdf)  # after filters, BEFORE sampling
    summary = {
        str(ds): {
            "gap_features": int(len(g)),
            "area_km2": round(float(g["area_km2"].sum()), 1),
            "gap_km2": round(float(g["gap_km2"].sum()), 1),
        }
        for ds, g in gdf.groupby("dataset")
    }

    gdf = _sample_equal_share(gdf, limit)[PROPERTIES + ["geometry"]]
    result = json.loads(gdf.to_json())
    result["matched"] = int(matched)
    result["summary"] = summary
    return result


# --------------------------------------------------------------------------- well protected
WELL_PROPERTIES = ["region_id", "dataset", "name", "iso3", "area_km2", "highly_protected_km2", "pct_highly_protected"]


@router.get("/well-protected")
def get_well_protected(
    types: str | None = Query(None, description="Comma-separated important dataset ids, e.g. EBSA,IMMA; empty = all"),
    iso3: str | None = Query(None, description="One sovereign or territory ISO3 code, as in /gaps"),
    week: int | None = Query(None, ge=1, le=6, description="Week of the file; default = newest built"),
) -> dict:
    """Important areas that are well protected (26 Nov; optional requirement "shows which important
    areas are already well protected, using MPAtlas protection-level data").

    Well protected = at least `highly_protected.well_protected_min_pct` percent (metrics.json, 50)
    of the area lies inside MPAtlas zones at the highly protected levels (full, high), overlapping
    zones counted once. Built by scripts/build_gaps.py. A GeoJSON FeatureCollection, plus
    `matched`, `min_pct` and `levels`. 503 with a build hint when the file is missing. Not graded.
    """
    try:
        gdf = da.load_well_protected(week if week is not None else da.newest_well_protected_week())
    except da.DataNotBuilt as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if types is not None and types.strip():
        wanted_types = {t.strip().upper() for t in types.split(",") if t.strip()}
        gdf = gdf[gdf["dataset"].str.upper().isin(wanted_types)]
    if iso3 is not None and iso3.strip():
        code = iso3.strip().upper()
        wanted = {code} | set(da.territories_by_sovereign().get(code, ()))
        gdf = gdf[gdf["iso3"].fillna("").map(lambda s: not wanted.isdisjoint(t.strip().upper() for t in s.split(";"))).astype(bool)]
    hp = ontology_metrics()["highly_protected"]
    result = json.loads(gdf[WELL_PROPERTIES + ["geometry"]].to_json())
    result["matched"] = int(len(gdf))
    result["min_pct"] = hp["well_protected_min_pct"]
    result["levels"] = list(hp["levels"])
    return result


METRICS_PATH = Path(__file__).resolve().parents[2] / "config" / "metrics.json"


def ontology_metrics() -> dict:
    """backend/config/metrics.json (the definitions; never hard-coded here), read per request."""
    return json.loads(METRICS_PATH.read_text(encoding="utf-8"))
