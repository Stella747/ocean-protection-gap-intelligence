"""Spatial Analysis Agent: overlaps and spatial relationships.

- convergence: which *other* important-area types overlap each important site
  (a KBA that also lies in an EBSA and an IMMA is a convergence hotspot);
- protected-area overlaps: which MPAs/OECMs touch which important sites;
- ISRA x fishing overlap, once both datasets exist (reported as not assessed
  until then - never guessed);
- scope: restrict to a country or a geographic region.

Overlaps use the "low" display geometry (fast, ~2 km detail) and are computed
once per data version, then cached. Protection *coverage* comes from the exact
gap analysis (backend/services/gaps.py), not from these approximate overlaps.
"""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache

import numpy as np
import pandas as pd
import shapely

from backend.agents.base import Agent, Blackboard, register
from backend.core.schema import RegionType


def _display_low():
    from backend.core import display_store as ds
    return ds.display(ds.newest_week(), "low")


@lru_cache(maxsize=2)
def _overlap_index(stamp: tuple) -> dict:
    gdf = _display_low()
    imp = gdf[gdf["region_type"] == RegionType.IMPORTANT_AREA]
    prot = gdf[gdf["region_type"].isin([RegionType.PROTECTED_AREA, RegionType.PROPOSED_PROTECTED_AREA])]
    imp_geoms = imp.geometry.to_numpy()
    imp_ids = imp["region_id"].to_numpy()
    imp_ds = imp["dataset"].to_numpy()

    # important x important -> convergence of different types
    tree = shapely.STRtree(imp_geoms)
    a, b = tree.query(imp_geoms, predicate="intersects")
    conv: dict[str, set] = defaultdict(set)
    for i, j in zip(a, b):
        if imp_ds[i] != imp_ds[j]:
            conv[imp_ids[i]].add(imp_ds[j])

    # protected x important
    p_idx, i_idx = tree.query(prot.geometry.to_numpy(), predicate="intersects")
    prot_ids = prot["region_id"].to_numpy()
    mpa_to_sites: dict[str, list] = defaultdict(list)
    site_to_mpas: dict[str, list] = defaultdict(list)
    for p, i in zip(p_idx, i_idx):
        mpa_to_sites[prot_ids[p]].append(imp_ids[i])
        site_to_mpas[imp_ids[i]].append(prot_ids[p])
    bounds = dict(zip(gdf["region_id"].to_numpy(), shapely.bounds(gdf.geometry.to_numpy()).tolist()))
    return {"convergence": dict(conv), "mpa_to_sites": dict(mpa_to_sites),
            "site_to_mpas": dict(site_to_mpas), "bounds": bounds}


def compute_overlap_index(week: int) -> dict:
    from backend.core import display_store as ds
    from backend.core.display import LEVELS, display_path
    return _overlap_index(ds.stamp(display_path(week, LEVELS[0]), ds.release_path(week)) + (week,))


@lru_cache(maxsize=1)
def _overlap_file(path: str, _mtime: float) -> dict:
    import json
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def overlap_index() -> dict:
    """Precomputed index (scripts/build_agent_data.py) when present, so the
    deployed app never holds the display geometry; else computed and cached."""
    from backend.core import display_store as ds
    week = ds.newest_week()
    path = ds.overlaps_path(week)
    if path.exists():
        return _overlap_file(str(path), path.stat().st_mtime)
    return compute_overlap_index(week)


def _in_scope_ids(scope: dict, sites: pd.DataFrame, mpas: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    keep_s = pd.Series(True, index=sites.index)
    keep_m = pd.Series(True, index=mpas.index)
    if scope.get("geo_region"):
        from backend.core.geo_regions import site_ids_in
        members = site_ids_in(scope["geo_region"]["id"])
        keep_s &= sites["region_id"].isin(members)
        keep_m &= mpas["region_id"].isin(members)
    if scope.get("country"):
        code = scope["country"]["iso3"]
        def tagged(s):
            return s.fillna("").str.split(";").apply(lambda cs: code in cs)
        keep_s &= tagged(sites["iso3"])
        keep_m &= tagged(mpas["iso3"])
    return keep_s, keep_m


def isra_fishing_overlap(data: dict) -> dict:
    """Overlap of ISRAs with fishing activity. Needs both datasets; the
    fishing intensity column is detected from common GFW names."""
    isra, fishing = data["isra"], data["fishing"]
    if not (isra["available"] and fishing["available"]):
        need = [n for n, d in (("ISRA", isra), ("fishing activity", fishing)) if not d["available"]]
        return {"assessed": False, "missing": need,
                "reason": "; ".join(d.get("reason", "") for d in (isra, fishing) if not d["available"])}
    ig, fg = isra["gdf"], fishing.get("gdf")
    if fg is None:  # fishing comes from the GFW grid (scripts/build_pressure.py): cell centres with hours
        import geopandas as gpd

        from backend.services.fishing_grid import grid_path

        path = grid_path()
        if path is None:
            return {"assessed": False, "missing": ["fishing activity"], "reason": "fishing grid not built"}
        cells = pd.read_parquet(path, columns=["lat", "lon", "hours"])
        fg = gpd.GeoDataFrame({"hours": cells["hours"].to_numpy()},
                              geometry=shapely.points(cells["lon"] + 0.05, cells["lat"] + 0.05), crs="EPSG:4326")
    intensity_col = next((c for c in ("apparent_fishing_hours", "fishing_hours", "hours", "intensity", "effort")
                          if c in fg.columns), None)
    tree = shapely.STRtree(fg.geometry.to_numpy())
    ii, ff = tree.query(ig.geometry.to_numpy(), predicate="intersects")
    per = pd.DataFrame({"isra": ii, "f": ff})
    if intensity_col:
        per["intensity"] = fg[intensity_col].to_numpy()[ff]
        agg = per.groupby("isra")["intensity"].sum()
    else:
        agg = per.groupby("isra").size()
    name_col = next((c for c in ("ISRA_Name", "Name", "NAME", "name") if c in ig.columns), None)
    rows = [{"isra": str(ig.iloc[i][name_col]) if name_col else f"ISRA #{i}", "fishing": float(v)}
            for i, v in agg.sort_values(ascending=False).items()]
    return {"assessed": True, "intensity_column": intensity_col, "overlaps": rows,
            "isra_total": len(ig), "isra_overlapping": len(rows)}


@register
class SpatialAnalysisAgent(Agent):
    name = "spatial_analysis"
    role = "GIS analysis: overlaps between habitats, protected areas and fishing; scope filtering."
    reads = ("data",)
    writes = ("site_features", "mpa_features", "isra_fishing", "analysis_meta")

    async def run(self, bb: Blackboard) -> None:
        data = bb.get("data")
        scope = bb.get("scope", {})
        idx = await self.offload(overlap_index)
        sites, mpas = data["sites"], data["mpas"]
        keep_s, keep_m = _in_scope_ids(scope, sites, mpas)

        sf = sites[keep_s].copy()
        sf["converging_types"] = sf["region_id"].map(lambda r: sorted(idx["convergence"].get(r, ())))
        sf["n_converging"] = sf["converging_types"].map(len)
        sf["n_protected_overlaps"] = sf["region_id"].map(lambda r: len(idx["site_to_mpas"].get(r, ())))

        mf = mpas[keep_m].copy()
        mf["important_sites"] = mf["region_id"].map(lambda r: idx["mpa_to_sites"].get(r, []))
        mf = mf[mf["important_sites"].map(len) > 0]

        bb.put("site_features", sf, self.name)
        bb.put("mpa_features", mf, self.name)
        bb.put("bounds", idx["bounds"], self.name)
        bb.put("isra_fishing", isra_fishing_overlap(data) if bb.get("intent") == "isra_fishing_overlap"
               else {"assessed": False, "reason": "not requested"}, self.name)
        bb.put("analysis_meta", {
            "important_sites_in_scope": int(len(sf)),
            "protected_areas_overlapping_important_sites": int(len(mf)),
            "convergence_hotspots": int((sf["n_converging"] >= 2).sum()),
            "geometry_detail": "overlaps on ~2 km display geometry; coverage from exact gap analysis",
        }, self.name)
        bb.send(self.name, "risk_assessment", "info",
                f"{len(sf)} important sites and {len(mf)} overlapping protected areas in scope")
