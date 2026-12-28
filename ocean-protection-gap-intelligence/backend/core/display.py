"""Map-display geometry: lighter copies of a release at three detail levels.

Display only. Areas, country stats and the release file itself are never
derived from these, so dropping tiny islands here changes no number.

Why it's needed (measured on the Nov 2026 release): the 0.01 deg simplified
geometry was 3.5 M vertices / 151 MB of GeoJSON, and simplifying harder barely
helped, because 67% of vertices sit in 420k small *holes* (islands cut out of
sites) and topology-preserving simplification keeps every ring. E.g. one MPA
alone ("Strictly protected") had 357k vertices in 24,774 parts. Dropping
parts and holes too small to see at a given zoom, then simplifying without
forcing every ring to survive, gives:

    low  (zoom <= 4):  0.21 M vertices  (17x less)
    mid  (zoom 5-7):   0.60 M vertices
    high (zoom >= 8):  2.17 M vertices  (finer than before, for close-ups)

Built by scripts/build_display.py into data/processed/display/.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from backend.core.schema import RegionType

DISPLAY_DIR = Path("data/processed/display")
PROPOSED_LAYER = "PROPOSED"
COORD_DECIMALS = 4  # ~11 m; plenty for any zoom the detail levels serve


@dataclass(frozen=True)
class DetailLevel:
    name: str
    max_zoom: int          # used for map zoom <= max_zoom
    min_part_deg2: float   # drop polygon parts/holes smaller than this
    tolerance_deg: float   # Douglas-Peucker tolerance


# Thresholds sized to what's visible: at zoom 4 a pixel is ~0.09 deg, so a
# 1e-3 deg2 island (~12 km2) is about a pixel; at zoom 8 a pixel is ~0.005 deg.
LEVELS: tuple[DetailLevel, ...] = (
    DetailLevel("low", max_zoom=4, min_part_deg2=1e-3, tolerance_deg=0.05),
    DetailLevel("mid", max_zoom=7, min_part_deg2=1e-4, tolerance_deg=0.01),
    DetailLevel("high", max_zoom=99, min_part_deg2=1e-5, tolerance_deg=0.002),
)


def level_for_zoom(zoom: int | None) -> DetailLevel:
    if zoom is None:
        return LEVELS[1]  # mid: sensible default when the caller has no map
    return next(level for level in LEVELS if zoom <= level.max_zoom)


def layer_of(gdf: pd.DataFrame) -> pd.Series:
    """Map layer id per region: its dataset, except proposed MPAs/OECMs get
    their own layer so they're shown apart from sites in force."""
    return gdf["dataset"].where(
        gdf["region_type"] != RegionType.PROPOSED_PROTECTED_AREA, PROPOSED_LAYER
    )


def _drop_small_holes(polys: np.ndarray, min_area: float) -> np.ndarray:
    out = polys.copy()
    for i in np.flatnonzero(shapely.get_num_interior_rings(polys) > 0):
        poly = polys[i]
        holes = [r for r in poly.interiors if shapely.area(shapely.Polygon(r)) >= min_area]
        out[i] = shapely.Polygon(poly.exterior, holes)
    return out


def simplify_for_display(geoms: np.ndarray, level: DetailLevel) -> np.ndarray:
    """Per-row display geometry. Points pass through untouched. Every site
    keeps at least its largest part, so nothing disappears from the map."""
    out = np.array(geoms, dtype=object)
    is_poly = np.isin(shapely.get_type_id(out), (3, 6))  # Polygon, MultiPolygon
    rows = np.flatnonzero(is_poly)
    if not len(rows):
        return out

    counts = shapely.get_num_geometries(out[rows])
    parts = shapely.get_parts(out[rows])
    owner = np.repeat(np.arange(len(rows)), counts)
    areas = shapely.area(parts)

    # Keep parts big enough to see, plus each site's largest part.
    order = np.lexsort((-areas, owner))
    largest = np.zeros(len(parts), dtype=bool)
    largest[order[np.r_[True, owner[order][1:] != owner[order][:-1]]]] = True
    keep = (areas >= level.min_part_deg2) | largest
    parts, owner = parts[keep], owner[keep]

    parts = _drop_small_holes(parts, level.min_part_deg2)
    simple = shapely.simplify(parts, level.tolerance_deg, preserve_topology=False)
    # Without topology preservation a small ring can collapse to nothing;
    # fall back to the topology-preserving result for those.
    collapsed = shapely.is_empty(simple) | shapely.is_missing(simple)
    if collapsed.any():
        simple[collapsed] = shapely.simplify(parts[collapsed], level.tolerance_deg, preserve_topology=True)
    simple = shapely.transform(simple, lambda c: np.round(c, COORD_DECIMALS))

    # Reassemble one MultiPolygon per site. Simplification can split a
    # polygon or reduce it to lines, so flatten and keep only polygons.
    flat, src = shapely.get_parts(simple, return_index=True)
    is_polygon = shapely.get_type_id(flat) == 3
    flat, flat_owner = flat[is_polygon], owner[src[is_polygon]]
    present = np.unique(flat_owner)
    rebuilt = shapely.multipolygons(flat, indices=np.searchsorted(present, flat_owner))
    out[rows[present]] = rebuilt

    # A site whose every part collapsed keeps a safe, topology-preserving copy.
    lost = np.setdiff1d(np.arange(len(rows)), present)
    if len(lost):
        out[rows[lost]] = shapely.simplify(out[rows[lost]], level.tolerance_deg, preserve_topology=True)
    return out


def build_display(release: gpd.GeoDataFrame, level: DetailLevel) -> gpd.GeoDataFrame:
    gdf = release.drop(columns=["metadata"], errors="ignore").copy()
    gdf["geometry"] = simplify_for_display(gdf.geometry.to_numpy(), level)
    gdf["layer"] = layer_of(gdf)
    return gdf


def display_path(week: int, level: DetailLevel) -> Path:
    return DISPLAY_DIR / f"week{week}_{level.name}.parquet"


def build_all_levels(release: gpd.GeoDataFrame, week: int) -> None:
    DISPLAY_DIR.mkdir(parents=True, exist_ok=True)
    for level in LEVELS:
        t = time.perf_counter()
        gdf = build_display(release, level)
        gdf.to_parquet(display_path(week, level))
        verts = shapely.get_num_coordinates(gdf.geometry.to_numpy()).sum()
        print(f"  {level.name:4s}: {verts / 1e6:.2f} M vertices -> {display_path(week, level)} "
              f"({time.perf_counter() - t:.0f}s)", flush=True)
