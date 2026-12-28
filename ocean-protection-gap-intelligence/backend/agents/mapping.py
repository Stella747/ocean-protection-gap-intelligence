"""Mapping Agent: map-ready outputs for the frontend.

- hotspots: GeoJSON of the top-ranked units (for habitats, their *unprotected*
  parts from the gap analysis; for protected areas, the site itself), with
  threat score and rank as properties;
- heatmap: [lat, lon, weight] points for every scored unit in scope;
- commands: what the map should do (fit bounds, outline a region, gaps mode).
"""
from __future__ import annotations

import json
import math

import geopandas as gpd
import pandas as pd

from backend.agents.base import Agent, Blackboard, register
from backend.agents.explanation import unit_label

MAX_HOTSPOTS = 25
MAX_HEAT_POINTS = 5000


def _hotspot_geojson(unit: str, ranking) -> dict:
    from backend.core import display_store as ds

    ids = list(ranking["region_id"]) if "region_id" in ranking else []
    if not ids:
        return {"type": "FeatureCollection", "features": []}
    week = ds.newest_week()
    # Only the ranked rows are read (the deployed task has 512 MB).
    if unit == "habitats":
        geo = ds.gap_rows(week, "low", ids)[["region_id", "geometry"]]
        missing = set(ids) - set(geo["region_id"])  # fully protected: draw the site itself
        if missing:
            extra = ds.display_rows(week, "low", missing)[["region_id", "geometry"]]
            geo = gpd.GeoDataFrame(pd.concat([geo, extra], ignore_index=True), geometry="geometry", crs="EPSG:4326")
    else:
        geo = ds.display_rows(week, "low", ids)[["region_id", "geometry"]]
    rank = {rid: i + 1 for i, rid in enumerate(ids)}
    info = ranking.set_index("region_id")
    geo = geo.assign(
        rank=geo["region_id"].map(rank),
        name=geo["region_id"].map(lambda r: unit_label(unit, info.loc[r])),
        threat_score=geo["region_id"].map(info["threat_score"]),
        confidence=geo["region_id"].map(info["confidence"]),
    ).sort_values("rank")
    return json.loads(geo.to_json())


def _fit_bounds(ids, bounds: dict) -> list | None:
    bb = [bounds[i] for i in ids if i in bounds]
    if not bb:
        return None
    w, s = min(b[0] for b in bb), min(b[1] for b in bb)
    e, n = max(b[2] for b in bb), max(b[3] for b in bb)
    if e - w > 180:  # spans the antimeridian or the globe: let the map stay global
        return None
    return [round(w, 3), round(s, 3), round(e, 3), round(n, 3)]


@register
class MappingAgent(Agent):
    name = "mapping"
    role = "Map layers: hotspot GeoJSON, heatmap points and map commands."
    reads = ("ranking", "scored")
    writes = ("map",)

    async def run(self, bb: Blackboard) -> None:
        unit, ranking, scored = bb.get("unit", "habitats"), bb.get("ranking"), bb.get("scored")
        top = ranking.head(MAX_HOTSPOTS)
        commands = {}
        if unit == "regions":
            hotspots = {"type": "FeatureCollection", "features": []}
            first = top.iloc[0] if len(top) else None
            if first is not None:
                if bb.get("region_kind") == "countries":
                    commands["select_country"] = first["id"]
                else:
                    commands["select_geo_region"] = first["id"]
            commands["highlight_regions"] = [{"id": r["id"], "name": r["name"], "rank": i + 1,
                                              "threat_score": r["threat_score"]}
                                             for i, (_, r) in enumerate(top.iterrows())]
        else:
            hotspots = await self.offload(_hotspot_geojson, unit, top)
            fit = _fit_bounds(list(top["region_id"]), bb.get("bounds", {}))
            if fit:
                commands["fit_bounds"] = fit
            if unit == "habitats":
                commands["gap_mode"] = True
        heat = [[round(float(r["lat"]), 3), round(float(r["lon"]), 3), round(float(r["threat_score"]) / 10, 2)]
                for _, r in scored.head(MAX_HEAT_POINTS).iterrows()
                if "lat" in r and not (isinstance(r["lat"], float) and math.isnan(r["lat"]))
                and r["threat_score"] is not None]
        bb.put("map", {"hotspots": hotspots, "heatmap": heat, "commands": commands}, self.name)
