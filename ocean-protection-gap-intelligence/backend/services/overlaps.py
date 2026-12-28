"""Where groups of regions overlap (26 Nov; optional requirements "compare/see where several types of
important areas converge/overlap" and "display only the overlap between filtered categories").

    overlap_features(groups, clip, min_groups, tolerance) -> list[dict]

`groups` maps a label (for example "EBSA", or "WDPA+MPATLAS" for a category) to its shapes. Each
group's shapes are joined first (so overlaps inside one group do not count), clipped to the view,
and then every combination of `min_groups` or more groups is intersected. One feature per
combination that leaves an area, largest combinations first: {"geometry", "groups", "count",
"area_km2"}. Only polygon parts are kept (points and lines have no area). No file is read or
written here; GET /overlaps (backend/api/routes/overlaps.py) selects the shapes.
"""
from __future__ import annotations

from functools import reduce
from itertools import combinations

import shapely
from pyproj import Transformer
from shapely.geometry.base import BaseGeometry

MAX_GROUPS = 4
_EQUAL_AREA = Transformer.from_crs("EPSG:4326", "EPSG:6933", always_xy=True)  # same as the stats (metrics.json area_crs)


def polygonal(geom: BaseGeometry | None) -> BaseGeometry | None:
    """The polygon parts of a shape (made valid), or None when nothing with area is left."""
    if geom is None or geom.is_empty:
        return None
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom if geom.area > 0 else None
    # A collection (make_valid or an intersection can return one): keep its polygons, no union needed
    # (the parts of a valid result do not overlap).
    polys = [q for p in shapely.get_parts(geom) for q in shapely.get_parts(p)
             if q.geom_type == "Polygon" and not q.is_empty]
    if not polys:
        return None
    out = polys[0] if len(polys) == 1 else shapely.multipolygons(polys)
    if not out.is_valid:
        out = shapely.make_valid(out)
    return out if out.area > 0 else None


def area_km2(geom: BaseGeometry) -> float:
    """Area in km2 in the equal-area CRS the statistics use (EPSG:6933)."""
    projected = shapely.transform(geom, lambda xy: _xy(xy))
    return float(projected.area) / 1e6


def _xy(coords):
    import numpy as np
    x, y = _EQUAL_AREA.transform(coords[:, 0], coords[:, 1])
    return np.column_stack([x, y])


def overlap_features(groups: dict[str, list[BaseGeometry]], clip: BaseGeometry | None = None,
                     min_groups: int = 2, tolerance: float = 0.0) -> list[dict]:
    labels = list(groups)
    if not 2 <= len(labels) <= MAX_GROUPS:
        raise ValueError(f"give 2 to {MAX_GROUPS} groups")
    if not 2 <= min_groups <= len(labels):
        raise ValueError("min_groups must be from 2 to the number of groups")
    joined: dict[str, BaseGeometry] = {}
    for label in labels:
        shapes = [g for g in (polygonal(s) for s in groups[label]) if g is not None]
        if not shapes:
            continue
        geom = shapely.union_all(shapes)
        if clip is not None:
            geom = geom.intersection(clip)
        geom = polygonal(geom)
        if geom is not None:
            joined[label] = geom
    out: list[dict] = []
    for size in range(len(labels), min_groups - 1, -1):
        for combo in combinations(labels, size):
            if not all(label in joined for label in combo):
                continue
            inter = polygonal(reduce(lambda a, b: a.intersection(b), (joined[label] for label in combo)))
            if inter is None:
                continue
            area = area_km2(inter)
            if tolerance > 0:
                simplified = polygonal(inter.simplify(tolerance, preserve_topology=True))
                inter = simplified if simplified is not None else inter
            out.append({"geometry": inter, "groups": list(combo), "count": size, "area_km2": round(area, 1)})
    return out
