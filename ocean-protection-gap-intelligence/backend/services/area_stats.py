"""Statistics inside an area the user drew on the map (26 Nov; optional requirement "user can draw their
own custom area directly on the map").

    measure(area, regions) -> dict      (pure: shapes in, figures out)

`area` is a Polygon or MultiPolygon in EPSG:4326 (longitudes -180..180). `regions` is a list of
(dataset, kind, shape, level) with kind "protected", "important" or "other" and `level` the MPAtlas
level for MPAtlas zones. Everything is clipped to the area, each kind is joined first (overlaps count
once) and areas are measured in the equal-area CRS of metrics.json (EPSG:6933), like the statistics.
The route (backend/api/routes/area.py) chooses the regions from the snapshot and the MPAtlas layer.
"""
from __future__ import annotations

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from backend.services.overlaps import polygonal

_EQUAL_AREA = Transformer.from_crs("EPSG:4326", "EPSG:6933", always_xy=True)
MAX_VERTICES = 500
MAX_AREA_KM2 = 5_000_000


class AreaError(ValueError):
    """The drawn area cannot be used; the message is a fixed sentence for the user."""


def _xy(coords):
    x, y = _EQUAL_AREA.transform(coords[:, 0], coords[:, 1])
    return np.column_stack([x, y])


def km2(geom: BaseGeometry | None) -> float:
    if geom is None or geom.is_empty:
        return 0.0
    return float(shapely.transform(geom, _xy).area) / 1e6


def parse_area(geojson) -> BaseGeometry:
    """A drawn GeoJSON Polygon or MultiPolygon as a valid shape inside -180..180 (parts beyond the
    180th meridian are moved back by 360 degrees). Raises AreaError with a fixed sentence."""
    if not isinstance(geojson, dict) or geojson.get("type") not in ("Polygon", "MultiPolygon"):
        raise AreaError("The area must be a GeoJSON Polygon or MultiPolygon.")
    try:
        geom = shapely.geometry.shape(geojson)
    except Exception:  # noqa: BLE001 - any malformed geometry is the same answer
        raise AreaError("The area's coordinates could not be read.") from None
    coords = shapely.get_coordinates(geom)
    if len(coords) > MAX_VERTICES:
        raise AreaError(f"The area has too many corners (at most {MAX_VERTICES}).")
    if not np.isfinite(coords).all() or (np.abs(coords[:, 1]) > 90).any() or (np.abs(coords[:, 0]) > 540).any():
        raise AreaError("The area's coordinates are outside the map.")
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    geom = polygonal(geom)
    if geom is None:
        raise AreaError("The area has no surface: draw at least three corners that do not lie on one line.")
    parts = []
    for shift in (0, -360, 360):
        piece = geom.intersection(box(-180 - shift, -90, 180 - shift, 90))
        piece = polygonal(piece)
        if piece is not None:
            parts.append(shapely.transform(piece, lambda xy, s=shift: xy + np.array([s, 0])))
    geom = polygonal(shapely.union_all(parts)) if parts else None
    if geom is None:
        raise AreaError("The area has no surface inside the map.")
    if km2(geom) > MAX_AREA_KM2:
        raise AreaError(f"The area is too large (more than {MAX_AREA_KM2:,} km2). Draw a smaller one.")
    return geom


def measure(area: BaseGeometry, regions: list[tuple[str, str, BaseGeometry, str | None]], highly_levels=("full", "high")) -> dict:
    total = km2(area)
    by_kind: dict[str, list] = {"protected": [], "important": [], "highly": []}
    counts: dict[str, int] = {}
    for dataset, kind, shape, level in regions:
        piece = polygonal(shape)
        if piece is None or not piece.intersects(area):
            continue
        piece = polygonal(piece.intersection(area))
        if piece is None:
            continue
        counts[dataset] = counts.get(dataset, 0) + 1
        if kind in by_kind:
            by_kind[kind].append(piece)
        if kind == "protected" and level in highly_levels:
            by_kind["highly"].append(piece)
    joined = {k: (polygonal(shapely.union_all(v)) if v else None) for k, v in by_kind.items()}
    prot, imp, high = joined["protected"], joined["important"], joined["highly"]
    imp_prot = polygonal(imp.intersection(prot)) if imp is not None and prot is not None else None
    p_km2, i_km2, h_km2, ip_km2 = km2(prot), km2(imp), km2(high), km2(imp_prot)

    def pct(part, whole):
        return round(100 * part / whole, 2) if whole > 0 else None

    return {
        "area_km2": round(total, 1),
        "protected_km2": round(p_km2, 1), "pct_protected": pct(p_km2, total),
        "highly_protected_km2": round(h_km2, 1), "pct_highly_protected": pct(h_km2, total),
        "important_km2": round(i_km2, 1), "pct_important": pct(i_km2, total),
        "important_protected_km2": round(ip_km2, 1), "pct_important_protected": pct(ip_km2, i_km2),
        "unprotected_important_km2": round(max(i_km2 - ip_km2, 0.0), 1),
        "regions_by_dataset": dict(sorted(counts.items())),
    }
