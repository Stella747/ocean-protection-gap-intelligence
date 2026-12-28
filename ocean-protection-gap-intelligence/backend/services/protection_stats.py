"""Per-country marine protection stats for the national view.

Computed ONCE at build time (scripts/build_country_stats.py) and written to
data/processed/country_protection.json; the API only reads that file. Geometry
unions over real WDPA/KBA data take minutes for large countries, which is far
too slow to do per request.

Method (all indicative, see "notes" in each record):
- A country's marine area = its EEZ from Marine Regions (EEZ x IHO v5,
  pieces merged by ISO_TER1). Zones shared by two different territories
  (joint regimes) are excluded, so no sea area is counted for two countries;
  territories with disputed sovereignty keep their own waters
  (backend/core/eez_rules.py).
- Every region is clipped to the EEZ before measuring, so land parts of
  coastal WDPA sites and terrestrial KBAs are not counted as marine area.
  Regions are matched to a country spatially, not by their iso3 field, which
  also picks up EBSAs (they carry no iso3).
- Overlapping sites are merged before measuring, so areas aren't double counted.
- "Highly/fully protected" = WDPA sites with IUCN category Ia, Ib or II.
- Geometry is simplified to ~500 m first, so areas are approximate.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from backend.core.eez_rules import single_country_mask
from backend.core.schema import Dataset, RegionType
from backend.core.sources import SOURCES, check_schema, eez_shapefile

STATS_PATH = Path("data/processed/country_protection.json")

HIGHLY_PROTECTED_IUCN = {"Ia", "Ib", "II"}
EQUAL_AREA_CRS = "EPSG:6933"
SIMPLIFY_M = 500.0
# Overlay ops run on a fixed 10 m precision grid (GEOS snap-rounding / OverlayNG).
# Floating-point overlays on real WDPA/KBA data raise TopologyException
# ("unable to assign free hole", "ring edge missing"); fixed precision is
# GEOS's robust mode and 10 m is far below the 500 m simplification.
GRID_M = 10.0
KM2 = 1_000_000.0
CACHE_DIR = Path("data/processed/_stats_cache")

NOTES = [
    "Marine only: every region is clipped to the country's EEZ (Marine Regions, CC BY 4.0).",
    "Protected = MPAs + OECMs in force (WDPA STATUS Designated/Established/Inscribed/Adopted).",
    "Proposed sites (WDPA STATUS 'Proposed') are not counted as protected; pct_proposed "
    "covers only proposed area not already protected.",
    "mpa_count/oecm_count/proposed_count count polygon sites overlapping the EEZ "
    "(point-only sites have no area and are not included).",
    "Highly/fully protected = IUCN categories Ia, Ib and II (assumption).",
    "Geometry simplified to ~500 m, so areas are approximate.",
    "pressure_level is null until a pressure dataset (e.g. GFW) is ingested.",
    "Indicative only; not a recommendation to protect an area.",
]


# ---------------------------------------------------------------------------
# Read side (API)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _read_stats(mtime: float) -> dict[str, dict[str, Any]]:
    return json.loads(STATS_PATH.read_text(encoding="utf-8"))["countries"]


def load_country_stats() -> dict[str, dict[str, Any]]:
    """Cached by file mtime, so a rebuild is picked up without a restart."""
    if not STATS_PATH.exists():
        return {}
    return _read_stats(STATS_PATH.stat().st_mtime)


def get_country_protection(iso3: str) -> dict[str, Any] | None:
    return load_country_stats().get(iso3.upper())


# ---------------------------------------------------------------------------
# Build side (offline)
# ---------------------------------------------------------------------------

def _country_name(iso3: str) -> str | None:
    try:
        import pycountry
    except ImportError:
        return None
    country = pycountry.countries.get(alpha_3=iso3)
    return country.name if country else None


def _iucn(metadata: str | None) -> str | None:
    if not metadata:
        return None
    try:
        return json.loads(metadata).get("IUCN_CAT")
    except (ValueError, AttributeError):
        return None


def _polygonal(geoms: np.ndarray) -> np.ndarray:
    """Repair geometries and keep each one's areal part (or None).

    Real WDPA/KBA data has invalid polygons that make GEOS raise
    TopologyException in union/intersection; make_valid fixes that, but can
    return GeometryCollections with stray lines/points, which we drop.
    """
    repaired = shapely.make_valid(geoms)
    out = np.empty(len(repaired), dtype=object)
    for i, g in enumerate(repaired):
        if g is None or g.is_empty:
            continue
        if g.geom_type in ("Polygon", "MultiPolygon"):
            out[i] = g
            continue
        parts = [p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")]
        if parts:
            out[i] = shapely.union_all(parts, grid_size=GRID_M)
    return out


def load_eez(path: Path | None = None) -> gpd.GeoSeries:
    """One merged, equal-area EEZ geometry per ISO3 territory code, from the
    newest EEZ x IHO release in data/raw/EEZ (backend/core/sources.py)."""
    if path is None:
        path = eez_shapefile()
        check_schema(SOURCES["eez"], path)
    df = gpd.read_file(path, engine="pyogrio")
    df = df[single_country_mask(df["ISO_TER1"], df["ISO_TER2"])]  # drop shared zones
    df["code"] = df["ISO_TER1"].fillna(df["ISO_SOV1"])
    df = df[df["code"].notna()].to_crs(EQUAL_AREA_CRS)
    df["geometry"] = _polygonal(df.geometry.to_numpy())
    df = df[df.geometry.notna()]
    # Merge each country's sea-area pieces, then simplify the merged shape
    # (simplifying first would open slivers between neighbouring pieces).
    # Repair AFTER simplifying: simplification can itself make a polygon invalid.
    merged = {}
    for code, group in df.groupby("code"):
        union = shapely.union_all(group.geometry.to_numpy(), grid_size=GRID_M)
        merged[code] = _polygonal(np.array([shapely.simplify(union, SIMPLIFY_M)], dtype=object))[0]
    eez = gpd.GeoSeries(merged, crs=EQUAL_AREA_CRS)
    return eez[eez.notna()]


def prepare_regions(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Polygons only, equal-area CRS, simplified and repaired."""
    gdf = gdf[gdf.geom_type.isin(["Polygon", "MultiPolygon"])].to_crs(EQUAL_AREA_CRS)
    simplified = shapely.simplify(gdf.geometry.to_numpy(), SIMPLIFY_M, preserve_topology=True)
    out = gdf[["dataset", "region_type", "metadata"]].copy()
    out = gpd.GeoDataFrame(out, geometry=_polygonal(simplified), crs=EQUAL_AREA_CRS)
    out = out[out.geometry.notna()].reset_index(drop=True)
    out["highly"] = out["metadata"].map(_iucn).isin(HIGHLY_PROTECTED_IUCN)
    return out.drop(columns="metadata")


def _union_area(geoms) -> tuple[Any, float]:
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return None, 0.0
    union = shapely.union_all(geoms, grid_size=GRID_M)
    return union, float(union.area / KM2)


def _pct(part: float, whole: float) -> float | None:
    return round(min(part / whole * 100.0, 100.0), 2) if whole > 0 else None


def compute_country(code: str, eez_geom, regions: gpd.GeoDataFrame) -> dict[str, Any]:
    eez_km2 = float(eez_geom.area / KM2)
    hits = regions.iloc[regions.sindex.query(eez_geom, predicate="intersects")]

    # Clip every candidate to the EEZ: drops land parts of coastal sites and
    # terrestrial KBAs before the (expensive) union.
    # Snap inputs to the grid first: set_precision guarantees valid output, so
    # inputs that only become invalid once snapped (GBR) no longer break overlays.
    eez_geom = shapely.set_precision(eez_geom, GRID_M)
    candidates = shapely.set_precision(hits.geometry.to_numpy(), GRID_M)
    clipped = shapely.intersection(candidates, eez_geom, grid_size=GRID_M)
    clipped = _polygonal(clipped)
    keep = np.array([g is not None and not g.is_empty for g in clipped], dtype=bool)
    hits, clipped = hits[keep], clipped[keep]

    is_prot = (hits["region_type"] == RegionType.PROTECTED_AREA).to_numpy()
    is_imp = (hits["region_type"] == RegionType.IMPORTANT_AREA).to_numpy()
    is_high = is_prot & hits["highly"].to_numpy()

    prot_union, prot_km2 = _union_area(clipped[is_prot])
    _, high_km2 = _union_area(clipped[is_high])
    imp_union, imp_km2 = _union_area(clipped[is_imp])
    imp_prot_km2 = (
        float(shapely.intersection(prot_union, imp_union, grid_size=GRID_M).area / KM2)
        if prot_union is not None and imp_union is not None else 0.0
    )

    # Proposed sites only count where nothing is in force yet, so
    # pct_protected + pct_proposed never double-counts the same water.
    is_proposed = (hits["region_type"] == RegionType.PROPOSED_PROTECTED_AREA).to_numpy()
    proposed_union, _ = _union_area(clipped[is_proposed])
    proposed_only_km2 = 0.0
    if proposed_union is not None:
        proposed_only = (
            shapely.difference(proposed_union, prot_union, grid_size=GRID_M)
            if prot_union is not None else proposed_union
        )
        proposed_only_km2 = float(proposed_only.area / KM2)

    in_force = hits[is_prot]

    return {
        "iso3": code,
        "name": _country_name(code),
        "datasets": sorted(hits["dataset"].unique().tolist()),
        "region_count": int(len(hits)),
        "eez_area_km2": round(eez_km2, 1),
        "protected_area_km2": round(prot_km2, 1),
        "highly_protected_area_km2": round(high_km2, 1),
        "important_area_km2": round(imp_km2, 1),
        "proposed_area_km2": round(proposed_only_km2, 1),
        # in-force site counts by type (MPA vs OECM) and proposed sites
        "mpa_count": int((in_force["dataset"] == Dataset.MPA).sum()),
        "oecm_count": int((in_force["dataset"] == Dataset.OECM).sum()),
        "proposed_count": int(is_proposed.sum()),
        "pct_protected": _pct(prot_km2, eez_km2),
        "pct_highly_protected": _pct(high_km2, eez_km2),
        "pct_proposed": _pct(proposed_only_km2, eez_km2),
        # null (not 0) when the country has no mapped important areas at sea
        "pct_important_protected": _pct(imp_prot_km2, imp_km2),
        "pressure_level": None,
        "notes": NOTES,
    }


RELEASE_PATH = Path("data/processed/releases/week1.parquet")


def _invalidate_stale_cache(eez_cache: Path, regions_cache: Path) -> None:
    """The geometry cache is only valid for the exact inputs it was built from.
    Previously it was reused forever, so an updated WDPA/KBA/EEZ release would
    have been measured against old cached geometry. Each cache file is now
    tagged with a fingerprint of its inputs and rebuilt when they change."""
    from backend.core.sources import fingerprint

    stamps = {
        eez_cache: {"eez": fingerprint(eez_shapefile()), "simplify_m": SIMPLIFY_M}
        if SOURCES["eez"].available() else None,
        regions_cache: {"release": fingerprint(RELEASE_PATH), "simplify_m": SIMPLIFY_M}
        if RELEASE_PATH.exists() else None,
    }
    for cache, stamp in stamps.items():
        tag = cache.with_suffix(".inputs.json")
        current = json.dumps(stamp, sort_keys=True)
        if cache.exists() and (not tag.exists() or tag.read_text(encoding="utf-8") != current):
            print(f"  {cache.name}: inputs changed (or untagged) - rebuilding", flush=True)
            cache.unlink()
        if stamp is not None:
            tag.write_text(current, encoding="utf-8")


def build_all(regions_gdf: gpd.GeoDataFrame, only: list[str] | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    # Preparing geometry takes ~30 min on the real data, so cache it. Delete
    # data/processed/_stats_cache/ whenever the raw data or SIMPLIFY_M changes.
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    eez_cache, regions_cache = CACHE_DIR / "eez.parquet", CACHE_DIR / "regions.parquet"
    _invalidate_stale_cache(eez_cache, regions_cache)
    if eez_cache.exists():
        eez = gpd.read_parquet(eez_cache).set_index("code").geometry
    else:
        eez = load_eez()
        gpd.GeoDataFrame({"code": eez.index}, geometry=eez.values, crs=EQUAL_AREA_CRS).to_parquet(eez_cache)
    print(f"EEZ: {len(eez)} territories ({time.perf_counter() - t0:.0f}s)", flush=True)
    if regions_cache.exists():
        regions = gpd.read_parquet(regions_cache)
    else:
        regions = prepare_regions(regions_gdf)
        regions.to_parquet(regions_cache)
    print(f"regions prepared: {len(regions)} polygons ({time.perf_counter() - t0:.0f}s)", flush=True)

    codes = [c for c in eez.index if not only or c in only]
    countries: dict[str, Any] = {}
    for n, code in enumerate(codes, 1):
        t = time.perf_counter()
        try:
            countries[code] = compute_country(code, eez[code], regions)
        except Exception as exc:  # keep going; one bad country shouldn't sink the build
            print(f"  [{n}/{len(codes)}] {code} FAILED: {exc}", flush=True)
            continue
        s = countries[code]
        print(
            f"  [{n}/{len(codes)}] {code} {time.perf_counter() - t:5.1f}s "
            f"prot={s['pct_protected']} high={s['pct_highly_protected']} imp={s['pct_important_protected']}",
            flush=True,
        )
    return {
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "method": NOTES,
        "countries": countries,
    }
