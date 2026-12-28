"""GET /overlaps - where groups of regions overlap in the current map view (26 Nov).

Optional requirements of the 21 Nov list: "compare/see where several types of important areas
(IMMA, EBSA, KBA, ISRA) converge/overlap" and "display only the overlap between filtered
categories". Additive; not part of the grading contract.

    /overlaps?groups=EBSA;IMMA;KBA&min=2&bbox=w,s,e,n&zoom=5[&iso3=AUS][&week=4]

`groups`: 2 to 4 groups separated by ";", each a ","-separated list of dataset ids (the ids of
/regions, plus the map layers MPA and OECM, which are WDPA by site type). A group's regions are
joined first, so overlaps inside one group do not count. `min`: the fewest groups that must meet
(2 to the number of groups; default all of them). `bbox` and `zoom` (MIN_ZOOM or closer) are
required: like /regions, only regions in the view and big enough to see at that zoom are used, at
most PER_GROUP_CAP per group (largest first; `capped` says when that cut some). Shapes are
simplified to half a pixel first, so `area_km2` is approximate (more so at low zoom). Computed live from the newest weekly
snapshot (or `week`), under the same geometry gate as /regions; nothing is stored. The result
can include IMMA-derived shapes, like /regions and /gaps (cite IUCN-IMMA, contracts decision 15).

200: a GeoJSON FeatureCollection; each feature's properties are {"groups": [labels], "count",
"area_km2"} (largest combinations first), plus members "groups", "min", "week", "capped",
"considered" ({label: regions used}). 422: bad groups, min, bbox or zoom. 503: no snapshot, or busy.
"""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import shapely
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from backend.api.routes import regions as rg
from backend.services import overlaps as ov
from backend.services import regions_lod as lod
from backend.services.query_engine import data_access as da
from backend.services.query_engine import ontology

router = APIRouter()

PER_GROUP_CAP = 600
# Measured 26 Nov on week 4 (Windows laptop): zoom 4 views 1.4 to 1.7 s, zoom 3 views 1.9 to 4.6 s,
# the whole world at zoom 2 9 s. The deployed task has a quarter of a CPU and shares the geometry gate
# with /regions, so only views from zoom 4 are computed; the page asks the user to zoom in before that.
MIN_ZOOM = 4
ZOOM_DETAIL = f"Zoom in to see overlaps (zoom {MIN_ZOOM} or closer)"
WDPA_LAYERS = ("MPA", "OECM")
NO_SNAPSHOT = "No weekly snapshot found - run 'python scripts/build_data.py' first"


def parse_groups(text: str | None) -> list[list[str]]:
    """'EBSA;IMMA' -> [["EBSA"], ["IMMA"]]. Raises HTTP 422 with a fixed sentence when unusable."""
    allowed = set(ontology.ids("dataset")) | set(WDPA_LAYERS)
    groups: list[list[str]] = []
    for part in (text or "").split(";"):
        ids = []
        for item in part.split(","):
            code = item.strip().upper()
            if code and code not in ids:
                ids.append(code)
        if ids:
            groups.append(ids)
    if not 2 <= len(groups) <= ov.MAX_GROUPS or any(len(g) > 6 for g in groups):
        raise HTTPException(status_code=422, detail=f"groups must be 2 to {ov.MAX_GROUPS} groups separated by ';'")
    if any(code not in allowed for g in groups for code in g):
        raise HTTPException(status_code=422, detail="groups may only use dataset ids, MPA or OECM")
    return groups


def _group_mask(rows, ids: list[str], oecm_ids):
    plain = [i for i in ids if i not in WDPA_LAYERS]
    mask = rows["dataset"].isin(plain)
    parts = [i for i in ids if i in WDPA_LAYERS]
    if parts:
        is_wdpa = rows["dataset"] == "WDPA"
        if len(parts) == 2 or oecm_ids is None:
            mask |= is_wdpa
        else:
            is_oecm = rows["region_id"].isin(oecm_ids)
            mask |= is_wdpa & (is_oecm if parts == ["OECM"] else ~is_oecm)
    return mask


def get_overlaps(groups: str, min_groups: int | None, bbox: str | None, zoom: str | None,
                 iso3: str | None = None, week: int | None = None) -> dict:
    parsed = parse_groups(groups)
    view, zoom_value = rg._parse_view(bbox, zoom)
    if view is None or zoom_value is None:
        raise HTTPException(status_code=422, detail="bbox and zoom are required")
    if zoom_value < MIN_ZOOM:
        raise HTTPException(status_code=422, detail=ZOOM_DETAIL)
    need = len(parsed) if min_groups is None else min_groups
    if not 2 <= need <= len(parsed):
        raise HTTPException(status_code=422, detail="min must be from 2 to the number of groups")
    if week is None:
        week = da.release_weeks()["latest"]
        if week is None:
            raise HTTPException(status_code=503, detail=NO_SNAPSHOT)
    rows = rg._attributes(week)
    if iso3 is not None and iso3.strip():
        code = iso3.strip().upper()
        wanted = {code} | set(rg._territories_by_sovereign().get(code, ()))
        rows = rows[rows["iso3"].fillna("").map(lambda s: not wanted.isdisjoint(t.strip().upper() for t in s.split(";"))).astype(bool)]
    bounds = rg._bounds(week)
    boxes = lod.split_bbox(view)
    lat = lod.center_lat(view)
    try:
        oecm_ids = frozenset(da.wdpa_site_types(week)["oecm_ids"]) if any(i in WDPA_LAYERS for g in parsed for i in g) else None
    except da.DataNotBuilt:
        oecm_ids = None

    labels = ["+".join(g) for g in parsed]
    chosen: dict[str, list[str]] = {}
    capped = False
    for label, ids in zip(labels, parsed):
        part = rows[_group_mask(rows, ids, oecm_ids)]
        if len(part):
            part = part[rg._in_boxes(bounds.loc[part.index], boxes)]
        if len(part):
            part = part[lod.visible_mask_from(part["area_km2"], bounds.loc[part.index, "is_point"], zoom_value, lat).to_numpy()]
            part = part[~bounds.loc[part.index, "is_point"].to_numpy()]  # points have no area to overlap
        if len(part) > PER_GROUP_CAP:
            capped = True
            part = part.sort_values(["area_km2", "region_id"], ascending=[False, True]).head(PER_GROUP_CAP)
        chosen[label] = part["region_id"].tolist()

    all_ids = sorted({i for ids in chosen.values() for i in ids})
    by_id, crs = rg._load_geometries(week, all_ids) if all_ids else ({}, "EPSG:4326")
    tolerance = lod.tolerance_deg(zoom_value)
    # Simplified to the view's detail (half a pixel) before joining: the full-detail shapes made a
    # whole-world view take 18 to 35 s and peak at 431 MB. Areas are therefore approximate, more so
    # at low zoom. The full-detail shapes are dropped at once.
    shapes = {label: list(shapely.simplify(np.array([by_id[i] for i in ids if i in by_id], dtype=object), tolerance))
              for label, ids in chosen.items()}
    del by_id
    clip = shapely.union_all([shapely.box(*b) for b in boxes])
    found = ov.overlap_features(shapes, clip=clip, min_groups=need)
    del shapes

    gdf = gpd.GeoDataFrame(
        {"groups": [f["groups"] for f in found], "count": [f["count"] for f in found],
         "area_km2": [f["area_km2"] for f in found]},
        geometry=[f["geometry"] for f in found], crs="EPSG:4326")
    if len(gdf):
        gdf["geometry"] = lod.round_coordinates(gdf.geometry, lod.coordinate_decimals(tolerance))
    result = json.loads(gdf.to_json(drop_id=True))
    result.update({"groups": labels, "min": need, "week": week, "capped": capped,
                   "considered": {label: len(ids) for label, ids in chosen.items()},
                   "tolerance_deg": round(float(tolerance), 5)})
    return result


@router.get("/overlaps", response_model=None)
def overlaps_endpoint(
    groups: str = Query(..., description="2 to 4 groups separated by ';', each a ','-separated list of dataset ids (MPA and OECM allowed)"),
    min: int | None = Query(None, ge=2, le=4, description="Fewest groups that must meet; default all"),  # noqa: A002
    bbox: str = Query(..., description="west,south,east,north in degrees"),
    zoom: str = Query(..., description="Map zoom, a whole number 0 to 18"),
    iso3: str | None = Query(None, description="One sovereign or territory ISO3 code, as in /regions"),
    week: int | None = Query(None, ge=1, le=6, description="Snapshot week; default the newest"),
) -> Response:
    parse_groups(groups)  # 422s before waiting for the gate
    _, zoom_value = rg._parse_view(bbox, zoom)
    if zoom_value is not None and zoom_value < MIN_ZOOM:
        raise HTTPException(status_code=422, detail=ZOOM_DETAIL)
    if not rg._GEOMETRY_GATE.acquire(timeout=rg.GEOMETRY_WAIT_S):
        raise HTTPException(status_code=503, detail=rg.BUSY_DETAIL)
    try:
        result = get_overlaps(groups, min, bbox, zoom, iso3, week)
        body = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        del result
    finally:
        rg._GEOMETRY_GATE.release()
    return Response(content=body, media_type="application/json")
