"""POST /area/stats - figures inside an area the user drew on the map (26 Nov).

Optional requirement "user can draw their own custom area directly on the map". Additive, not graded.

Body: {"geometry": GeoJSON Polygon or MultiPolygon in degrees (longitudes may pass 180; at most 500
corners; at most 5,000,000 km2)}.
200: {"area_km2", "protected_km2", "pct_protected", "highly_protected_km2", "pct_highly_protected",
"important_km2", "pct_important", "important_protected_km2", "pct_important_protected",
"unprotected_important_km2", "regions_by_dataset", "week", "imma_derived", "notes"}.
422: the area cannot be used (fixed sentence) or holds too many regions (draw a smaller area).
503: no snapshot, or the map server is busy.

Definitions come from backend/config/metrics.json: protected = WDPA polygons whose STATUS is not in
protected.exclude_statuses, plus MPAtlas zones (from the MPAtlas map layer); highly protected =
MPAtlas zones at highly_protected.levels; important = important.datasets. Shapes come from the newest
snapshot (already simplified, about 550 m) and the MPAtlas layer (simplified about 1 km), clipped to
the area, joined per kind (overlaps once) and measured in area_crs. So the figures are approximate,
and unlike the country statistics no KBA marine-only rule is applied. Computed live under the
/regions geometry gate; nothing is stored.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import shapely
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.api.routes import layers as layers_route
from backend.api.routes import regions as rg
from backend.services import area_stats
from backend.services.query_engine import data_access as da

router = APIRouter()

METRICS_PATH = Path(__file__).resolve().parents[2] / "config" / "metrics.json"
MAX_REGIONS = 3000
NOTES = [
    "Approximate: shapes are simplified (about 0.5 to 1 km) and clipped to the drawn area.",
    "Protected: WDPA areas (not Proposed) and MPAtlas zones; highly protected: MPAtlas full or high zones.",
    "Important: EBSA, IMMA, KBA and ISRA areas, each counted once where they overlap. KBAs are not limited to their marine part here.",
    "Indicative only: an area with no protection status may still be important, and nothing here is a recommendation to protect an area.",
]


class AreaRequest(BaseModel):
    geometry: dict


@lru_cache(maxsize=1)
def _mpatlas(path: str, mtime_ns: int):
    """MPAtlas layer shapes, levels and a spatial index (small: 1,567 zones, about 2 MB)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    shapes, levels = [], []
    for f in data.get("features", []):
        try:
            shapes.append(shapely.geometry.shape(f["geometry"]))
            levels.append((f.get("properties") or {}).get("level"))
        except Exception:  # noqa: BLE001 - skip one unreadable shape
            continue
    arr = shapely.make_valid(shapely.from_wkb(shapely.to_wkb(shapes))) if shapes else []
    return list(arr), levels, shapely.STRtree(list(arr)) if shapes else None


def _mpatlas_shapes():
    path = layers_route.MPATLAS_PATH
    if not path.is_file():
        return [], [], None
    return _mpatlas(str(path), path.stat().st_mtime_ns)


def _read(week: int, ids: list[str]) -> dict:
    """{region_id: (shape, STATUS or None)} for the given snapshot rows, read in batches."""
    pf = pq.ParquetFile(rg._release_path(week))
    wanted = pa.array(ids, type=pa.string())
    out: dict = {}
    for batch in pf.iter_batches(batch_size=1000, columns=["region_id", "geometry", "metadata"]):
        sub = batch.filter(pc.is_in(batch.column(0), value_set=wanted))
        if not sub.num_rows:
            continue
        for rid, wkb, meta in zip(sub.column(0).to_pylist(), sub.column(1).to_pylist(), sub.column(2).to_pylist()):
            status = None
            if isinstance(meta, str):
                try:
                    status = json.loads(meta).get("STATUS")
                except ValueError:
                    status = None
            out[rid] = (shapely.from_wkb(wkb), status)
    return out


def area_stats_for(geometry: dict) -> dict:
    try:
        area = area_stats.parse_area(geometry)
    except area_stats.AreaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    metrics = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    week = da.release_weeks()["latest"]
    if week is None:
        raise HTTPException(status_code=503, detail="No weekly snapshot found - run 'python scripts/build_data.py' first")
    protected_ds = set(metrics["protected"]["datasets"])
    excluded = set(metrics["protected"]["exclude_statuses"])
    important_ds = set(metrics["important"]["datasets"])
    levels = tuple(metrics["highly_protected"]["levels"])

    rows = rg._attributes(week)
    bounds = rg._bounds(week)
    boxes = [tuple(b) for b in (shapely.bounds(p) for p in shapely.get_parts(area))]
    keep = rg._in_boxes(bounds.loc[rows.index], boxes) & ~bounds.loc[rows.index, "is_point"].to_numpy()
    rows = rows[keep]
    if len(rows) > MAX_REGIONS:
        raise HTTPException(status_code=422, detail=f"The area holds too many regions (more than {MAX_REGIONS}). Draw a smaller area.")
    shapes = _read(week, rows["region_id"].tolist()) if len(rows) else {}
    regions = []
    for rid, dataset in zip(rows["region_id"], rows["dataset"]):
        if rid not in shapes:
            continue
        shape, status = shapes[rid]
        if dataset in protected_ds:
            if status in excluded:
                continue
            kind = "protected"
        elif dataset in important_ds:
            kind = "important"
        else:
            kind = "other"
        regions.append((dataset, kind, shape, None))
    del shapes
    if "MPATLAS" in protected_ds:
        mp_shapes, mp_levels, tree = _mpatlas_shapes()
        if tree is not None:
            for i in tree.query(area, predicate="intersects"):
                regions.append(("MPATLAS", "protected", mp_shapes[i], mp_levels[i]))
    result = area_stats.measure(area, regions, highly_levels=levels)
    result.update({"week": week, "imma_derived": "IMMA" in result["regions_by_dataset"], "notes": NOTES})
    return result


@router.post("/area/stats")
def post_area_stats(body: AreaRequest) -> dict:
    if not rg._GEOMETRY_GATE.acquire(timeout=rg.GEOMETRY_WAIT_S):
        raise HTTPException(status_code=503, detail=rg.BUSY_DETAIL)
    try:
        return area_stats_for(body.geometry)
    finally:
        rg._GEOMETRY_GATE.release()
