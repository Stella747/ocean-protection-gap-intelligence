"""Geospatial utility functions shared across the assessment/ingestion pipeline."""
from __future__ import annotations

from pyproj import Geod
from shapely.geometry.base import BaseGeometry

# WGS84 ellipsoid - matches the CRS (EPSG:4326) all canonical-schema
# geometries are stored in (see backend/core/schema.py).
_GEOD = Geod(ellps="WGS84")


def compute_area_km2(geometry: BaseGeometry | None) -> float | None:
    
    if geometry is None or geometry.is_empty:
        return None
    if geometry.geom_type in ("Point", "MultiPoint", "LineString", "MultiLineString"):
        return None
    try:
        area_m2, _perimeter_m = _GEOD.geometry_area_perimeter(geometry)
    except Exception:
        return None
    return abs(area_m2) / 1_000_000.0
