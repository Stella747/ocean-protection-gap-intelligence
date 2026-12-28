"""Data Collection Agent: every source -> common, cached tables.

Reads the processed outputs of the pipeline (so it always reflects the
release refresh_pipeline.py last built) plus raw sources the pipeline doesn't
process yet (KBA trigger species; ISRA and fishing once WWF provides them).
Everything is EPSG:4326 and keyed by `region_id` (the canonical site id).
Caches are keyed by file modification times, so a pipeline refresh is picked
up automatically.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from backend.agents.base import Agent, Blackboard, register
from backend.core import display_store as ds
from backend.core.schema import RegionType
from backend.core.sources import RAW_DIR, SOURCES

PROCESSED = Path("data/processed")
MANIFEST = PROCESSED / "refresh_manifest.json"  # scripts/refresh_pipeline.py
# Per-KBA trigger-species summary (scripts/build_agent_data.py), used when the raw
# workbook isn't present (the deployed image only has data/processed/).
SPECIES_CACHE = PROCESSED / "agents" / "kba_species.parquet"
# MPAtlas zones carry a protection level instead of an IUCN category.
HIGHLY_PROTECTED_MPAGUIDE = {"full", "high"}

# IUCN Red List category -> sensitivity (0..1). Old "LR/*" codes map to their
# modern equivalents; DD/NE/NR carry no signal.
IUCN_WEIGHT = {"CR": 1.0, "EN": 0.8, "VU": 0.6, "NT": 0.35, "LR/nt": 0.35, "LR/cd": 0.35,
               "LC": 0.1, "LR/lc": 0.1}
THREATENED = {"CR", "EN", "VU"}
SHARK_RAY_CLASSES = {"CHONDRICHTHYES", "ELASMOBRANCHII"}
HIGHLY_PROTECTED_IUCN = {"Ia", "Ib", "II"}


def _mtime(path: Path) -> float:
    return path.stat().st_mtime if path.exists() else 0.0


# --- cached loaders -------------------------------------------------------------

def _release() -> Path:
    """Newest weekly release (the team's pipeline builds week1..week6)."""
    return ds.release_path(ds.newest_week())


def _gaps_stamp() -> tuple:
    try:
        src = ds.gaps_source(ds.newest_week())
    except ds.DisplayDataUnavailable:
        return (None, 0.0)
    return (str(src), _mtime(src))


def compute_site_points(week: int) -> pd.DataFrame:
    """Representative point of every important site, from the "low" display copy."""
    rel = ds.display(week, "low")[["region_id", "region_type", "geometry"]]
    rel = rel[rel["region_type"] == RegionType.IMPORTANT_AREA]
    pts = rel.geometry.representative_point()
    return pd.DataFrame({"region_id": rel["region_id"].to_numpy(), "lon": pts.x.to_numpy(), "lat": pts.y.to_numpy()})


def site_points(week: int) -> pd.DataFrame:
    """Precomputed points (scripts/build_agent_data.py) when present: loading the
    geometry to compute them would not fit the 512 MB ECS task next to /regions."""
    path = ds.site_points_path(week)
    if path.exists():
        return pd.read_parquet(path)
    return compute_site_points(week)


@lru_cache(maxsize=2)
def _sites(stamp: tuple) -> pd.DataFrame:
    """Important sites with protection coverage (from the gap analysis) and a
    representative point. Polygons only (point-only records have no area)."""
    week = ds.newest_week()
    gaps = ds.gap_table(week)
    loc = site_points(week)
    sites = gaps.merge(loc, on="region_id", how="left")
    sites["pct_protected"] = sites["pct_protected"].astype(float)
    return sites


@lru_cache(maxsize=2)
def _species(stamp: tuple) -> pd.DataFrame:
    """Per KBA: trigger-species counts, threatened counts, max IUCN weight,
    and threatened sharks/rays (a stand-in for shark habitat until ISRA)."""
    src = SOURCES["kba_species"]
    if not src.available():
        # Deployed image: no data/raw/, so use the summary built from the
        # workbook (scripts/build_agent_data.py, synced from the data bucket).
        if SPECIES_CACHE.exists():
            cached = pd.read_parquet(SPECIES_CACHE)
            # parquet returns list columns as numpy arrays; the agents expect lists (or NaN)
            cached["shark_ray_species"] = cached["shark_ray_species"].map(
                lambda v: list(v) if v is not None and not isinstance(v, float) else np.nan)
            return cached
        return pd.DataFrame(columns=["region_id"])
    sp = pd.read_excel(src.latest(), usecols=["SitRecID", "Class", "Scientific Name", "Common Name",
                                              "RedListCategoryCode"])
    sp["w"] = sp["RedListCategoryCode"].map(IUCN_WEIGHT)
    sp["threatened"] = sp["RedListCategoryCode"].isin(THREATENED)
    sp["shark_ray"] = sp["Class"].astype(str).str.upper().isin(SHARK_RAY_CLASSES) & sp["threatened"]
    g = sp.groupby("SitRecID")
    out = pd.DataFrame({
        "n_trigger_species": g.size(),
        "n_threatened": g["threatened"].sum(),
        "n_critically_endangered": g["RedListCategoryCode"].apply(lambda s: int((s == "CR").sum())),
        "max_iucn_weight": g["w"].max(),
        "n_threatened_shark_ray": g["shark_ray"].sum(),
    })
    sharks = sp[sp["shark_ray"]].groupby("SitRecID").apply(
        lambda d: [f"{r['Common Name']} ({r['RedListCategoryCode']})" for _, r in
                   d.sort_values("w", ascending=False).iterrows()][:5])
    out["shark_ray_species"] = sharks
    out = out.reset_index()
    out["region_id"] = "KBA:" + out["SitRecID"].astype(int).astype(str)
    return out.drop(columns="SitRecID")


@lru_cache(maxsize=2)
def _mpas(stamp: tuple) -> pd.DataFrame:
    """MPAs/OECMs (in force and proposed). Precomputed table when present
    (scripts/build_agent_data.py): parsing the release's metadata JSON costs
    about 90 MB, too much for the 512 MB ECS task."""
    path = ds.mpas_path(ds.newest_week())
    if path.exists():
        return pd.read_parquet(path)
    return compute_mpas()


def compute_mpas() -> pd.DataFrame:
    """MPAs/OECMs (in force and proposed) with the attributes that matter for
    'does this protected area need intervention?'."""
    rel = pd.read_parquet(_release(), columns=["region_id", "name", "dataset", "region_type", "iso3",
                                               "area_km2", "metadata"])
    rel = rel[rel["region_type"].isin([RegionType.PROTECTED_AREA, RegionType.PROPOSED_PROTECTED_AREA])]
    meta = rel["metadata"].map(lambda s: json.loads(s) if s else {})
    rel = rel.drop(columns="metadata").assign(
        iucn_cat=meta.map(lambda m: m.get("IUCN_CAT")),
        status=meta.map(lambda m: m.get("STATUS") or m.get("status")),
        no_take=meta.map(lambda m: m.get("NO_TAKE")),
        mpaguide=meta.map(lambda m: str(m.get("protection_mpaguide_level") or "").lower()),
    )
    # The team's build keeps proposed WDPA sites as protected_area with
    # STATUS "Proposed"; label them so the agents never count them as in force.
    proposed = rel["status"].astype(str).str.lower().eq("proposed")
    rel.loc[proposed, "region_type"] = RegionType.PROPOSED_PROTECTED_AREA
    rel["highly_protected"] = rel["iucn_cat"].isin(HIGHLY_PROTECTED_IUCN) | rel["mpaguide"].isin(
        HIGHLY_PROTECTED_MPAGUIDE)
    rel = rel.drop(columns="mpaguide")
    return rel.reset_index(drop=True)


# --- fishing pressure per site (Global Fishing Watch grid, scripts/build_pressure.py) --------

FISHING_CAP_QUANTILE = 0.99  # f = log1p(density) / log1p(p99 density), clipped to 0..1
ADJACENT_DEG = 0.05          # ~5 km margin for coastal sites that end short of the sea cells


def compute_site_fishing(week: int, grid_path: Path, eez_path: Path) -> pd.DataFrame:
    """Per site (important and protected): AIS apparent fishing hours per km2, main gear and
    the 0..1 risk factor f_fishing_pressure.

    density = hours of the 0.1 degree cells whose centre lies in the site / site area; a
    site too small to hold a cell centre takes the density of the cell its representative
    point is in. Sites inside an EEZ with no recorded fishing get 0; sites outside every
    EEZ (high seas: GFW cells were fetched per EEZ) get no value, so the factor is left
    out for them instead of guessed.
    """
    import shapely

    sites = ds.display(week, "low")[["region_id", "region_type", "area_km2", "geometry"]].reset_index(drop=True)
    grid = pd.read_parquet(grid_path, columns=["lat", "lon", "hours", "top_gear"])
    grid = grid[grid["hours"] > 0].reset_index(drop=True)
    res = 0.1
    lat = grid["lat"].to_numpy(dtype="float64")
    lon = grid["lon"].to_numpy(dtype="float64")
    hours = grid["hours"].to_numpy(dtype="float64")
    cell_km2 = (res * 111.32) ** 2 * np.clip(np.cos(np.radians(lat + res / 2)), 0.01, None)
    centres = shapely.points(lon + res / 2, lat + res / 2)

    geoms = sites.geometry.to_numpy()
    tree = shapely.STRtree(centres)
    site_idx, cell_idx = tree.query(geoms, predicate="contains")
    sum_h = np.bincount(site_idx, weights=hours[cell_idx], minlength=len(sites))
    n_cells = np.bincount(site_idx, minlength=len(sites))
    area = sites["area_km2"].to_numpy(dtype="float64")
    density = np.where((n_cells > 0) & (area > 0), sum_h / np.where(area > 0, area, 1), np.nan)

    # main gear: the gear of the busiest cell inside the site
    gear = np.full(len(sites), None, dtype=object)
    if len(site_idx):
        order = np.lexsort((-hours[cell_idx], site_idx))
        first = np.unique(site_idx[order], return_index=True)[1]
        gear[site_idx[order][first]] = grid["top_gear"].to_numpy()[cell_idx[order][first]]

    # Sites holding no cell centre (small, or coastal with most of the site on land): the mean
    # density of the fishing cells their shape overlaps. Using the representative point instead
    # put coastal parks on land, outside every cell and EEZ (30 Nov check: Ranobe Bay, Western Area).
    small = np.flatnonzero(n_cells == 0)
    if len(small):
        boxes = shapely.box(lon, lat, lon + res, lat + res)
        s_idx, c_idx = shapely.STRtree(boxes).query(geoms[small], predicate="intersects")
        if len(s_idx):
            cell_density = hours / cell_km2
            dens_sum = np.bincount(s_idx, weights=cell_density[c_idx], minlength=len(small))
            cnt = np.bincount(s_idx, minlength=len(small))
            has = cnt > 0
            density[small[has]] = dens_sum[has] / cnt[has]
            order = np.lexsort((-hours[c_idx], s_idx))
            first = np.unique(s_idx[order], return_index=True)[1]
            gear[small[s_idx[order][first]]] = grid["top_gear"].to_numpy()[c_idx[order][first]]

    # Coastal sites drawn mostly on land can end just short of the sea cells and of the
    # simplified EEZ coastline (Western Area Peninsula, Sierra Leone: ~500 m). They take the
    # cells within ADJACENT_DEG (about 5 km), and are labelled "adjacent" for the explanation.
    scope = np.where(np.isnan(density), None, "site").astype(object)
    left = np.flatnonzero(np.isnan(density))
    if len(left):
        boxes = shapely.box(lon, lat, lon + res, lat + res)
        near = shapely.buffer(geoms[left], ADJACENT_DEG)
        s_idx, c_idx = shapely.STRtree(boxes).query(near, predicate="intersects")
        if len(s_idx):
            cell_density = hours / cell_km2
            dens_sum = np.bincount(s_idx, weights=cell_density[c_idx], minlength=len(left))
            cnt = np.bincount(s_idx, minlength=len(left))
            has = cnt > 0
            density[left[has]] = dens_sum[has] / cnt[has]
            scope[left[has]] = "adjacent"
            order = np.lexsort((-hours[c_idx], s_idx))
            first = np.unique(s_idx[order], return_index=True)[1]
            gear[left[s_idx[order][first]]] = grid["top_gear"].to_numpy()[c_idx[order][first]]

    # No fishing cell at all: 0 when the site (with the same margin) touches EEZ water (no
    # AIS-recorded fishing), unknown when it does not (high seas, or inland).
    unknown = np.isnan(density)
    if unknown.any():
        eez = gpd.read_parquet(eez_path, columns=["geometry"])
        in_eez = np.zeros(len(sites), dtype=bool)
        hit = shapely.STRtree(eez.geometry.to_numpy()).query(shapely.buffer(geoms[unknown], ADJACENT_DEG),
                                                             predicate="intersects")[0]
        in_eez[np.flatnonzero(unknown)[np.unique(hit)]] = True
        density[unknown & in_eez] = 0.0
        scope[unknown & in_eez] = "site"

    known = density[~np.isnan(density)]
    cap = float(np.quantile(known[known > 0], FISHING_CAP_QUANTILE)) if (known > 0).any() else 1.0
    f = np.clip(np.log1p(density) / np.log1p(cap), 0.0, 1.0)
    return pd.DataFrame({"region_id": sites["region_id"].to_numpy(), "fishing_hours_per_km2": np.round(density, 5),
                         "main_gear": gear, "fishing_scope": scope, "f_fishing_pressure": np.round(f, 4)})


def site_fishing(week: int) -> pd.DataFrame | None:
    """The precomputed per-site table (scripts/build_agent_data.py), or None when not built."""
    path = ds.fishing_path(week)
    return _site_fishing_cached(str(path), path.stat().st_mtime) if path.exists() else None


@lru_cache(maxsize=2)
def _site_fishing_cached(path: str, mtime: float) -> pd.DataFrame:
    return pd.read_parquet(path)


def _optional_layer(key: str) -> dict:
    """Generic loader for datasets the pipeline doesn't build yet (ISRA,
    fishing). Vector formats are read as-is into EPSG:4326."""
    src = SOURCES[key]
    if not src.available():
        return {"available": False, "reason": f"no {src.label} files in {RAW_DIR / src.folder}"}
    path = src.latest()
    if path.suffix.lower() in (".shp", ".geojson", ".gpkg", ".parquet"):
        gdf = gpd.read_parquet(path) if path.suffix == ".parquet" else gpd.read_file(path)
        if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs("EPSG:4326")
        return {"available": True, "path": str(path), "features": len(gdf), "gdf": gdf}
    return {"available": False, "reason": f"{path.name}: format {path.suffix} not supported yet "
                                          "(vector .shp/.geojson/.gpkg/.parquet are)"}


@lru_cache(maxsize=4)
def _optional_cached(key: str, stamp: tuple) -> dict:
    return _optional_layer(key)


def _src_stamp(key: str) -> tuple:
    src = SOURCES[key]
    if not src.available():
        return (key, None)
    p = src.latest()
    return (key, str(p), p.stat().st_mtime)


def load_all() -> dict:
    """Synchronous entry point (also used by the startup warm-up)."""
    sites = _sites((_gaps_stamp(), str(_release()), _mtime(_release()),
                    _mtime(ds.site_points_path(ds.newest_week()))))
    species = _species(_src_stamp("kba_species") + (_mtime(SPECIES_CACHE),))
    sites = sites.merge(species, on="region_id", how="left") if len(species) else sites
    for col in ("n_trigger_species", "n_threatened", "n_critically_endangered", "n_threatened_shark_ray"):
        if col in sites:
            sites[col] = sites[col].fillna(0).astype(int)
    from backend.core.geo_regions import GeoRegionsUnavailable, catalog
    from backend.services.protection_stats import load_country_stats

    try:
        regions = catalog()
    except GeoRegionsUnavailable:
        regions = {}
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    week = ds.newest_week()
    # Fishing pressure per site from the GFW grid (precomputed); a raw fishing file under
    # data/raw/GFW/ (vector) is still loaded for the ISRA x fishing overlap.
    fishing = _optional_cached("fishing", _src_stamp("fishing"))
    per_site = site_fishing(week)
    if per_site is not None:
        fishing = {**fishing, "available": True, "reason": None,
                   "source": "Global Fishing Watch AIS apparent fishing effort (2024, 0.1 degree cells)",
                   "sites_with_value": int(per_site["f_fishing_pressure"].notna().sum())}
    fishing_by_site = (dict(zip(per_site["region_id"], per_site["f_fishing_pressure"])) if per_site is not None else {})
    cols = [c for c in ("fishing_hours_per_km2", "main_gear", "fishing_scope") if per_site is not None and c in per_site]
    fishing_detail = per_site.set_index("region_id")[cols].to_dict("index") if per_site is not None else {}
    return {
        "sites": sites,
        "mpas": _mpas((str(_release()), _mtime(_release()), _mtime(ds.mpas_path(week)))),
        "geo_regions": regions,
        "country_stats": load_country_stats(),
        "isra": _optional_cached("isra", _src_stamp("isra")),
        "fishing": fishing,
        "fishing_by_site": fishing_by_site,
        "fishing_detail": fishing_detail,
        "versions": {k: (v or {}).get("release_date") or (v or {}).get("path")
                     for k, v in manifest.get("sources", {}).items()},
    }


def coverage(data: dict) -> dict:
    """Which risk-model factors can be computed from the data present."""
    sites = data["sites"]
    kba = sites[sites["dataset"] == "KBA"]
    species_cov = float((kba["n_trigger_species"] > 0).mean()) if "n_trigger_species" in kba and len(kba) else 0.0
    return {
        "protection_gap": {"available": True, "source": "gap analysis (MPA/OECM vs important areas)"},
        "biodiversity_value": {"available": True, "source": "KBA/EBSA/IMMA overlap + species richness"},
        "species_sensitivity": {"available": species_cov > 0, "source": "KBA trigger species (IUCN Red List)",
                                "coverage": round(species_cov, 3),
                                "note": "KBAs only; EBSA/IMMA have no per-species Red List data"},
        "fishing_pressure": {"available": data["fishing"]["available"],
                             "source": data["fishing"].get("source") or SOURCES["fishing"].label,
                             "note": data["fishing"].get("reason") or (
                                 "AIS under-represents small-scale fisheries; high seas not covered"
                                 if data.get("fishing_by_site") else None)},
        "human_impact": {"available": False, "source": "none ingested",
                         "note": "no human-pressure dataset (shipping, coastal development) yet"},
        "isra": {"available": data["isra"]["available"], "note": data["isra"].get("reason")},
    }


@register
class DataCollectionAgent(Agent):
    name = "data_collection"
    role = "Retrieve and normalise every dataset into common cached tables; report data coverage."
    reads = ()
    writes = ("data", "coverage")

    async def run(self, bb: Blackboard) -> None:
        data = await self.offload(load_all)
        cov = coverage(data)
        bb.put("data", data, self.name)
        bb.put("coverage", cov, self.name)
        bb.provenance["dataset_versions"] = data["versions"]
        missing = [k for k, v in cov.items() if not v["available"]]
        if missing:
            bb.send(self.name, "risk_assessment", "info",
                    f"factors without data (will be excluded, lowering confidence): {missing}")
        bb.send(self.name, "*", "info", f"{len(data['sites'])} important sites, {len(data['mpas'])} protected areas, "
                                        f"{len(data['geo_regions'])} regions loaded")
