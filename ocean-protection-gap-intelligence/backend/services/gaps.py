"""Opportunities & gaps: the parts of important areas not inside an MPA/OECM.

WWF's rule: any important area (KBA, EBSA, IMMA, ISRA, ...) that is not within
an MPA or OECM is a gap. Computed per important site, once, at build time
(scripts/build_gaps.py), using the same definitions as the country stats:

- "protected" = region_type protected_area: MPAs and OECMs in force.
  Proposed sites (STATUS "Proposed") don't count - they aren't protected yet.
- "important" = region_type important_area: KBA, EBSA, IMMA (ISRA once it lands).

For each important site: gap = site minus the union of overlapping protected
sites, measured in an equal-area projection on a fixed 10 m precision grid
(the robust GEOS mode needed for this data, see protection_stats.GRID_M).
Polygons only: point-only records have no area to compare.
"""
from __future__ import annotations

import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from backend.core.schema import RegionType
from backend.services.protection_stats import _polygonal

EQUAL_AREA_CRS = "EPSG:6933"
SIMPLIFY_M = 100.0   # finer than the stats' 500 m: many KBAs/MPAs are only a few km2
GRID_M = 10.0
KM2 = 1_000_000.0
GAPS_PATH = Path("data/processed/gaps/week1_gaps.parquet")

# Display thresholds for the "mostly unprotected" highlight in normal mode.
UNPROTECTED_BELOW_PCT = 10.0


def _snap(geom):
    """set_precision one geometry; on the rare GEOS failure, buffer(0) first."""
    if geom is None:
        return None
    try:
        return shapely.set_precision(geom, GRID_M)
    except shapely.errors.GEOSException:
        return shapely.set_precision(shapely.buffer(geom, 0), GRID_M)


def _prepare(gdf: gpd.GeoDataFrame) -> np.ndarray:
    """Equal-area, lightly simplified, valid polygons on the 10 m grid.

    Order matters: simplify (cheap on the full-detail input), then repair
    (make_valid, keeping only areal parts - same helper as the country stats),
    then snap. set_precision rejects some invalid inputs outright, so it must
    come after the repair.
    """
    geoms = gdf.to_crs(EQUAL_AREA_CRS).geometry.to_numpy()
    geoms = shapely.simplify(geoms, SIMPLIFY_M, preserve_topology=True)
    geoms = _polygonal(geoms)
    try:
        return shapely.set_precision(geoms, GRID_M)
    except shapely.errors.GEOSException:
        return np.array([_snap(g) for g in geoms], dtype=object)


# Important sites and MPAs are simplified separately (SIMPLIFY_M), so where an
# MPA boundary follows a site boundary the difference leaves thin strips that
# aren't real gaps. Measured on the Nov 2026 data: 128 sites had a "gap" yet
# rounded to 100% protected. A morphological opening (shrink, then grow, by
# half the tolerance) removes strips narrower than the tolerance itself.
SLIVER_OPENING_M = SIMPLIFY_M / 2


def remove_slivers(gaps: np.ndarray, sites: np.ndarray) -> np.ndarray:
    """Drop thin gap strips that run along a protection boundary.

    Only strips *next to the protected part* are artifacts. Thin parts of
    the site itself (narrow coastal KBAs, estuaries) are real and must stay,
    otherwise unprotected sites would look partly protected - an earlier
    version opened the whole gap and made 783 fully unprotected sites look
    partly protected. So:
        thin    = gap - opening(gap)              # strips narrower than 2r
        covered = site - gap                      # the protected part
        sliver  = thin within 2r of covered
        gap     = gap - sliver
    Fully unprotected sites have no covered part and are left untouched.
    """
    r = SLIVER_OPENING_M
    out = np.array([_areal(g) for g in gaps], dtype=object)
    failed = 0
    for i, site in enumerate(sites):
        gap = out[i]
        if gap is None or site is None:
            continue
        try:
            covered = _areal(shapely.difference(site, gap, grid_size=GRID_M))
            if covered is None:
                continue  # nothing protects this site: its whole gap is real
            opened = shapely.buffer(shapely.buffer(shapely.make_valid(gap), -r), r)
            thin = _areal(shapely.difference(gap, opened, grid_size=GRID_M))
            if thin is None:
                continue
            slivers = _areal(shapely.intersection(thin, shapely.buffer(covered, 2 * r), grid_size=GRID_M))
            if slivers is not None:
                out[i] = _areal(shapely.difference(gap, slivers, grid_size=GRID_M))
        except shapely.errors.GEOSException:
            # Conservative: keep the uncleaned gap (may include a sliver,
            # never hides a real gap).
            failed += 1
    if failed:
        print(f"  sliver cleaning skipped for {failed} sites (GEOS errors); their raw gap is kept", flush=True)
    return out


def _areal(geom):
    """Polygonal part of an overlay result, or None. Overlays between touching
    polygons can return lines/points alongside polygons ("mixed-dimension"),
    which the next overlay rejects."""
    if geom is None or shapely.is_empty(geom):
        return None
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    parts = [p for p in shapely.get_parts(geom) if p.geom_type == "Polygon"]
    return shapely.multipolygons(parts) if parts else None


# Smallest gap that means anything: one 100 m x 100 m cell of the SIMPLIFY_M
# grid. Smaller leftovers are noise from simplifying sites and MPAs separately.
MIN_GAP_KM2 = (SIMPLIFY_M / 1000) ** 2  # 0.01 km2


def is_real_gap(gap_km2):
    return np.asarray(gap_km2) >= MIN_GAP_KM2


def cap_pct(pct, gap_km2):
    """Consistent % protected: a site with a real gap is never shown as 100%
    (a 0.04% gap would round to 100.0 while still appearing as a gap), and a
    site whose only 'gap' is below MIN_GAP_KM2 is fully protected."""
    pct = np.asarray(pct, dtype=float)
    return np.where(is_real_gap(gap_km2), np.minimum(pct, 99.9), np.where(np.asarray(gap_km2) > 0, 100.0, pct))


def compute_gaps(release: gpd.GeoDataFrame, log_every: int = 500) -> gpd.GeoDataFrame:
    """One row per important polygon site: how much is protected, and the gap
    geometry (EPSG:4326, None when fully protected)."""
    polys = release[release.geom_type.isin(["Polygon", "MultiPolygon"])]
    important = polys[polys["region_type"] == RegionType.IMPORTANT_AREA]
    protected = polys[polys["region_type"] == RegionType.PROTECTED_AREA]

    t0 = time.perf_counter()
    imp_geoms = _prepare(important)
    prot_geoms = _prepare(protected)
    tree = shapely.STRtree(prot_geoms)
    print(f"  prepared {len(imp_geoms)} important / {len(prot_geoms)} protected polygons "
          f"({time.perf_counter() - t0:.0f}s)", flush=True)

    # Which protected sites touch each important site, in one vectorised query.
    imp_idx, prot_idx = tree.query(imp_geoms, predicate="intersects")
    touching = pd.Series(prot_idx).groupby(imp_idx).agg(list)

    gaps = np.empty(len(imp_geoms), dtype=object)
    # None = nothing areal survived repair; counts as zero area, not NaN
    site_km2 = np.nan_to_num(shapely.area(imp_geoms) / KM2)
    n_protectors = np.zeros(len(imp_geoms), dtype=int)
    for i, geom in enumerate(imp_geoms):
        cands = touching.get(i)
        if geom is None or shapely.is_empty(geom) or cands is None:
            gaps[i] = geom
        else:
            n_protectors[i] = len(cands)
            cover = shapely.union_all(prot_geoms[cands], grid_size=GRID_M)
            gaps[i] = shapely.difference(geom, cover, grid_size=GRID_M)
        if log_every and (i + 1) % log_every == 0:
            print(f"  {i + 1}/{len(imp_geoms)} ({time.perf_counter() - t0:.0f}s)", flush=True)

    gaps = remove_slivers(gaps, imp_geoms)
    gap_km2 = np.nan_to_num(np.where(shapely.is_empty(gaps), 0.0, shapely.area(gaps) / KM2))
    with np.errstate(divide="ignore", invalid="ignore"):
        pct = np.where(site_km2 > 0, (1 - gap_km2 / site_km2) * 100, 0.0)
    pct = cap_pct(np.clip(np.round(pct, 1), 0, 100), gap_km2)

    # Keep only areal gap parts; a fully protected site gets no gap geometry.
    gap_out = np.empty(len(gaps), dtype=object)
    for i, g in enumerate(gaps):
        if g is None or shapely.is_empty(g) or gap_km2[i] < MIN_GAP_KM2:
            continue
        parts = [p for p in shapely.get_parts(g) if p.geom_type == "Polygon"]
        if parts:
            gap_out[i] = shapely.multipolygons(parts)

    out = gpd.GeoDataFrame(
        {
            "region_id": important["region_id"].to_numpy(),
            "name": important["name"].to_numpy(),
            "dataset": important["dataset"].to_numpy(),
            "iso3": important["iso3"].to_numpy(),
            "site_area_km2": np.round(site_km2, 2),
            "gap_area_km2": np.round(gap_km2, 2),
            "pct_protected": pct,
            "protected_by": n_protectors,
        },
        geometry=gpd.GeoSeries(gap_out, crs=EQUAL_AREA_CRS),
    )
    out = out.to_crs("EPSG:4326")
    print(f"  done ({time.perf_counter() - t0:.0f}s)", flush=True)
    return out
