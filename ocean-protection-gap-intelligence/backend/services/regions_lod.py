"""Level of detail for GET /regions (spec regions-coverage, task 1.2).

Pure helpers, no web framework: what a region needs to be to be visible at a zoom, how much
to simplify, how to read and split a bounding box, and how to cap a result by area.

Leaflet uses 256-pixel tiles, so one pixel at zoom z and latitude lat is
    pixel_km = 156.543 * cos(lat) / 2^z
A region is visible when its area is at least (3 pixels)^2. Simplification is half a pixel,
never finer than the snapshot's own detail (0.005 degree) and never coarser than 0.35.
The constants are tunable in one place (open decision A of the spec).
"""
from __future__ import annotations

import math

import pandas as pd

EQUATOR_PIXEL_KM_Z0 = 156.543  # kilometres per pixel at zoom 0 on the equator
TILE_PX = 256
VISIBLE_PIXELS = 3  # a region is visible at this many pixels across
SIMPLIFY_PIXELS = 0.5  # simplification tolerance, in pixels
TOLERANCE_MIN = 0.005  # degrees: the detail the snapshot already has
TOLERANCE_MAX = 0.35
POINT_MIN_ZOOM = 6  # point sites are shown from this zoom
# Most features in one view-based response. 5000 peaked at 392 MB and 3.6 s in the worst view on the
# week 3 snapshot (whole app in one process; the deployed task has 512 MB); 2000 peaked at 352 MB and
# 3.1 s. Real views at zoom 5 or more return far fewer (Europe zoom 5: 1,248). An explicit `limit`
# can still ask for up to 5000.
CAP = 2000
PAD = 0.25  # padding of the view, as a fraction of its size on each side
MAX_SCALE_LAT = 70.0  # latitude limit for the pixel size, so cos never nears 0
MIN_ZOOM, MAX_ZOOM = 0, 18
LAT_LIMIT = 90.0
LON_LIMIT = 540.0  # Leaflet wraps the world; a few copies either way are accepted

POINT_TYPES = ("Point", "MultiPoint")


class BBoxError(ValueError):
    """The bbox text is not a usable box. The message is a fixed sentence."""


# ------------------------------------------------------------------ zoom rules

def pixel_km(zoom: int, lat: float = 0.0) -> float:
    lat = max(-MAX_SCALE_LAT, min(MAX_SCALE_LAT, float(lat)))
    return EQUATOR_PIXEL_KM_Z0 * math.cos(math.radians(lat)) / (2 ** int(zoom))


def min_area_km2(zoom: int, lat: float = 0.0) -> float:
    """Smallest area (km2) that is visible at this zoom and latitude."""
    return (VISIBLE_PIXELS * pixel_km(zoom, lat)) ** 2


def tolerance_deg(zoom: int) -> float:
    """Simplification tolerance in degrees of longitude: half a pixel, clamped."""
    raw = SIMPLIFY_PIXELS * 360.0 / (TILE_PX * (2 ** int(zoom)))
    return max(TOLERANCE_MIN, min(TOLERANCE_MAX, raw))


def visible_mask_from(area_km2: pd.Series, is_point: pd.Series, zoom: int, lat: float = 0.0) -> pd.Series:
    """True for the rows visible at this zoom, from their area and a point flag (no geometry needed).

    A polygon is visible at or above min_area_km2. A point site has no area: it is visible
    from POINT_MIN_ZOOM. A region with an unknown area is kept (never silently dropped).
    """
    is_point = is_point.astype(bool)
    big_enough = area_km2.isna() | (area_km2 >= min_area_km2(zoom, lat))
    return (~is_point & big_enough) | (is_point & (int(zoom) >= POINT_MIN_ZOOM))


def visible_mask(gdf, zoom: int, lat: float = 0.0) -> pd.Series:
    """`visible_mask_from` for a GeoDataFrame (the point flag comes from the geometry type)."""
    return visible_mask_from(gdf["area_km2"], gdf.geometry.geom_type.isin(POINT_TYPES), zoom, lat)


# ------------------------------------------------------------------ bounding boxes

def parse_bbox(text) -> tuple[float, float, float, float]:
    """Read "west,south,east,north". Raises BBoxError (fixed sentence) when it is unusable.

    Longitude -540 to 540 (the map wraps), latitude -90 to 90, south below north,
    west different from east. A west greater than east is allowed: it crosses the 180th meridian.
    """
    sentence = "bbox must be four numbers: west,south,east,north"
    if not isinstance(text, str):
        raise BBoxError(sentence)
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4:
        raise BBoxError(sentence)
    try:
        west, south, east, north = (float(p) for p in parts)
    except ValueError:
        raise BBoxError(sentence) from None
    if not all(math.isfinite(v) for v in (west, south, east, north)):
        raise BBoxError(sentence)
    if not (-LAT_LIMIT <= south < north <= LAT_LIMIT):
        raise BBoxError("bbox south must be below north, both within -90 to 90")
    if not (-LON_LIMIT <= west <= LON_LIMIT and -LON_LIMIT <= east <= LON_LIMIT) or west == east:
        raise BBoxError("bbox west and east must differ and lie within -540 to 540")
    return west, south, east, north


def _wrap(x: float) -> float:
    """Longitude into [-180, 180)."""
    return ((x + 180.0) % 360.0) - 180.0


def split_bbox(bbox) -> list[tuple[float, float, float, float]]:
    """Boxes inside -180..180 that together cover the bbox.

    One box normally, two when the box crosses the 180th meridian (west greater than east
    after wrapping), one whole-world box when it is 360 degrees or wider.
    """
    west, south, east, north = bbox
    if east > west and east - west >= 360.0:
        return [(-180.0, south, 180.0, north)]
    w, e = _wrap(west), _wrap(east)
    if east > west and e == -180.0:
        e = 180.0  # east sits on the date line: keep it as 180, not as a second box at -180
    if w <= e:
        return [(w, south, e, north)]
    return [(w, south, 180.0, north), (-180.0, south, e, north)]


def center_lat(bbox) -> float:
    return (bbox[1] + bbox[3]) / 2.0


# ------------------------------------------------------------------ geometry for the view

def coordinate_decimals(tolerance: float) -> int:
    """Decimals to keep in coordinates: one tenth of the tolerance is plenty (2 to 5)."""
    return max(2, min(5, math.ceil(-math.log10(tolerance / 10.0))))


def simplify_for_view(geoms, tolerance: float):
    """Simplify a GeoSeries for drawing.

    Uses the fast Douglas-Peucker (preserve_topology=False), which keeps about an eighth of the
    vertices and is about 13 times faster than the topology-preserving one on the world view.
    Any geometry that comes out empty or invalid (a thin sliver) is redone with
    preserve_topology=True, so nothing disappears. Geometry that was empty to begin with stays empty.
    """
    fast = geoms.simplify(tolerance, preserve_topology=False)
    bad = (fast.is_empty & ~geoms.is_empty) | ~fast.is_valid
    if bad.any():
        fast.loc[bad] = geoms[bad].simplify(tolerance, preserve_topology=True)
    return fast


def round_coordinates(geoms, decimals: int):
    """Round every coordinate to `decimals` places (shorter JSON); values only, no new vertices."""
    import numpy as np
    import shapely

    values = shapely.transform(geoms.values, lambda c: np.round(c, decimals))
    return geoms.__class__(values, index=geoms.index, crs=geoms.crs)


# ------------------------------------------------------------------ capping

def equal_shares(counts: dict[str, int], limit: int) -> dict[str, int]:
    """Equal-share allocation with redistribution (water-filling): how many rows each dataset keeps.

    Each of the k datasets gets limit // k; datasets with fewer rows give up the unused part,
    which is shared among the rest. The remainder is handed out one row at a time in sorted
    dataset-id order. If limit < k, the first `limit` ids (sorted) get one each.
    """
    ids = sorted(counts)
    alloc = {d: 0 for d in ids}
    remaining = limit
    open_ids = [d for d in ids if counts[d] > 0]
    while remaining > 0 and open_ids:
        share, extra = divmod(remaining, len(open_ids))
        if share == 0:
            for d in open_ids[:extra]:
                alloc[d] += 1
            break
        small = [d for d in open_ids if counts[d] - alloc[d] <= share]
        if small:
            for d in small:  # take everything they have, then redistribute
                remaining -= counts[d] - alloc[d]
                alloc[d] = counts[d]
            open_ids = [d for d in open_ids if d not in small]
            continue
        for i, d in enumerate(open_ids):  # all have capacity: share + remainder
            alloc[d] += share + (1 if i < extra else 0)
        break
    return alloc


def cap_by_area(gdf, limit: int):
    """At most `limit` rows: equal share per dataset, the largest areas first within each dataset.

    Repeatable: ties on area are broken by region_id, unknown areas rank last. No change when
    the frame already fits.
    """
    if len(gdf) <= limit:
        return gdf
    counts = gdf["dataset"].value_counts().to_dict()
    alloc = equal_shares(counts, limit)
    parts = []
    for dataset, n in sorted(alloc.items()):
        if n <= 0:
            continue
        part = gdf[gdf["dataset"] == dataset]
        part = part.sort_values(["area_km2", "region_id"], ascending=[False, True], na_position="last")
        parts.append(part.head(n))
    return pd.concat(parts)
