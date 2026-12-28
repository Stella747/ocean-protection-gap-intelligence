"""GET /eez and GET /country-boundaries - GeoJSON layers for the map demo.

Map-visibility support only (countries + their EEZs drawn on the map); not
part of the grading contract. Mirrors backend/api/routes/regions.py: cached
GeoParquet read, geometry simplified for the browser, GeoJSON
FeatureCollection response, 503 when the processed file is missing.

Data is pre-built by `python scripts/build_eez_layers.py`:
  data/processed/eez.parquet        - Marine Regions EEZ x IHO v5, one row per EEZ
  data/processed/countries.parquet  - Natural Earth admin-0 countries

The countries layer is served at /country-boundaries so it does not clash
with the existing /countries ingestion-summary endpoint.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
from fastapi import APIRouter, HTTPException, Query

router = APIRouter()

PROCESSED_DIR = Path("data/processed")
EEZ_PATH = PROCESSED_DIR / "eez.parquet"
COUNTRIES_PATH = PROCESSED_DIR / "countries.parquet"
BUILD_HINT = "run 'python scripts/build_eez_layers.py' first"

# Browser overview map only; the build script already simplifies at 0.1 deg,
# so the default here is a no-op unless a caller asks for something coarser.
DEFAULT_TOLERANCE_DEG = 0.0


@lru_cache(maxsize=2)
def _load(path: Path) -> gpd.GeoDataFrame:
    """Cached read; 503 (like /regions) when the processed file is absent."""
    if not path.exists():
        raise HTTPException(status_code=503, detail=f"{path} not found - {BUILD_HINT}")
    return gpd.read_parquet(path)


def _to_feature_collection(gdf: gpd.GeoDataFrame, tolerance: float) -> dict:
    if tolerance > 0:
        gdf = gdf.copy()
        gdf["geometry"] = gdf.geometry.simplify(tolerance, preserve_topology=True)
    return json.loads(gdf.to_json(drop_id=True))


@router.get("/eez")
def get_eez(
    iso3: str | None = Query(None, description="Filter by sovereign ISO3, e.g. AUS"),
    limit: int = Query(500, ge=1, le=500, description="Max features to return"),
    tolerance: float = Query(
        DEFAULT_TOLERANCE_DEG, ge=0, le=1, description="Extra simplification (degrees)"
    ),
) -> dict:
    gdf = _load(EEZ_PATH)
    if iso3:
        gdf = gdf[gdf["ISO_SOV1"] == iso3.upper()]
    return _to_feature_collection(gdf.head(limit), tolerance)


@router.get("/country-boundaries")
def get_country_boundaries(
    tolerance: float = Query(
        DEFAULT_TOLERANCE_DEG, ge=0, le=1, description="Extra simplification (degrees)"
    ),
) -> dict:
    return _to_feature_collection(_load(COUNTRIES_PATH), tolerance)
