"""GET /regions - GeoJSON for the map, for the frontend demo only.

NOT part of the official grading
(it is about scoring a participant's data-ingestion quality, not
about serving geometry) - this exists purely so the reference frontend demo
(frontend/) has something real to draw on a map, showing what a participant's
own ingestion+serving backend would need to provide for Week 1's "map that
displays all regions" requirement (10_frontend_requirements.md).

Reads from the already-built weekly release snapshots
(data/processed/releases/week{N}.parquet - see scripts/build_data.py)
rather than the full ~315k-row corpus, and caps + simplifies geometry, since
this endpoint returns its payload directly to a browser tab.

GET /releases lists the weeks that have a snapshot file (and their datasets) so the frontend can pick the newest week.

Sampling: filters apply first; if more than `limit` rows match, the cap is split
equally per dataset (unused share redistributed). The response carries an extra
top-level member `matched` = number of features matching the filters before sampling.

Memory (changed 24 Nov): the deployed task has 512 MB, and loading a whole week 4
snapshot (with KBA) takes about 525 MB, so the container was killed (OutOfMemoryError)
and the site answered 503. Now the route first filters and samples a small table of
attributes (no geometry, no metadata; cached per week), then reads the geometry of
the sampled rows only, batch by batch (`_load_geometries`). Measured on Windows (24 Nov,
whole app in one process): 275 MB peak after the page's default request, at most 337 MB
for any 300-feature request across weeks 2 to 4, 416 MB for limit=5000; before, loading
week 4 alone took over 525 MB. Linux numbers will differ somewhat. The response is the same as before: same columns, same
sample (the attribute table keeps the snapshot's row index, so sample(random_state=0)
picks the same rows), same simplification.

View-based requests (spec regions-coverage): with `bbox` and/or `zoom` the route returns the
regions whose bounding box meets the box that are big enough to see at that zoom, largest
first when capped (default cap regions_lod.CAP with `zoom`), with geometry simplified to half
a pixel (backend/services/regions_lod.py). It never holds a whole snapshot either: bounding
boxes and a point flag come from a small per-week table (`_load_bounds`, built once by reading
the geometry in batches), the selection is made on that table and the attributes, and only the
selected geometries are read. Extra members: in_view, visible, returned, capped, min_area_km2,
tolerance_deg (matched >= in_view >= visible >= returned). Without `bbox` and `zoom` the
behaviour above is unchanged (a recorded-hash test guards it).
"""
from __future__ import annotations

import json
import threading
from functools import lru_cache, wraps
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import shapely
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pyproj import CRS

from backend.services import regions_lod as lod
from backend.services.query_engine import data_access as da

router = APIRouter()

RELEASES_DIR = Path("data/processed/releases")

# Coarsened for demo/browser-rendering purposes only - not used anywhere in
# the actual scoring pipeline. 0.01 deg ~ 1km at the equator, plenty for a
# whole-region overview map.
SIMPLIFY_TOLERANCE_DEG = 0.01
DEFAULT_LIMIT = 300  # the Legacy_Request default

# Snapshot columns returned to the browser (everything except geometry and metadata),
# in snapshot order.
ATTRIBUTE_COLUMNS = ["region_id", "source_id", "name", "region_type", "dataset", "iso3", "area_km2"]


# Concurrency (pre-merge review, 24 Nov). The deployed task has 512 MB. One request stays under about
# 400 MB, but nothing stopped requests from overlapping: 4 simultaneous cold requests peaked at 530 MB
# and 3 simultaneous zoom=18 requests at 752 MB (week 3). FastAPI runs these sync handlers in a thread
# pool, so a thread lock and a semaphore are enough:
# - one lock around the cold builds of the two per-week tables, so a burst of first requests builds
#   each table once and the others reuse it (lru_cache alone does not serialise a miss);
# - one gate around the heavy part (read geometry, simplify, to GeoJSON): only GEOMETRY_SLOTS requests
#   do it at a time, the others wait up to GEOMETRY_WAIT_S and then get a fixed 503 "busy" sentence.
_BUILD_LOCK = threading.Lock()
GEOMETRY_SLOTS = 1
GEOMETRY_WAIT_S = 20.0
_GEOMETRY_GATE = threading.BoundedSemaphore(GEOMETRY_SLOTS)
BUSY_DETAIL = "The map server is busy. Try again in a moment."


def _attributes(week: int) -> pd.DataFrame:
    with _BUILD_LOCK:
        return _load_attributes(week)


def _bounds(week: int) -> pd.DataFrame:
    with _BUILD_LOCK:
        return _load_bounds(week)


def _release_path(week: int) -> Path:
    path = RELEASES_DIR / f"week{week}.parquet"
    if not path.exists():
        raise HTTPException(
            status_code=503,
            detail=f"{path} not found - run 'python scripts/build_data.py' first",
        )
    return path


@lru_cache(maxsize=6)
def _load_attributes(week: int) -> pd.DataFrame:
    """Cached attribute table of a weekly snapshot: no geometry, no metadata.

    A few MB even for week 4, so every week can stay cached. It keeps the
    snapshot's row order and index (0..n-1), which the sampling relies on.
    """
    return pd.read_parquet(_release_path(week), columns=ATTRIBUTE_COLUMNS)


@lru_cache(maxsize=6)
def _load_bounds(week: int) -> pd.DataFrame:
    """Cached bounding boxes of a weekly snapshot: minx, miny, maxx, maxy and is_point.

    Same row order and index (0..n-1) as `_load_attributes`, so the two line up. Built once per
    week by reading the geometry in batches of 1,000 rows and keeping only the numbers, so the
    shapes are never all in memory at once (about 40 bytes per region are kept). An empty
    geometry has NaN bounds and never meets a box.
    """
    pf = pq.ParquetFile(_release_path(week))
    parts = []
    for batch in pf.iter_batches(batch_size=1000, columns=["geometry"]):
        geoms = shapely.from_wkb(batch.column(0).to_pylist())
        bounds = shapely.bounds(geoms)
        type_ids = shapely.get_type_id(geoms)
        parts.append(pd.DataFrame({
            "minx": bounds[:, 0], "miny": bounds[:, 1], "maxx": bounds[:, 2], "maxy": bounds[:, 3],
            "is_point": np.isin(type_ids, (0, 4)),  # Point, MultiPoint
        }))
        del geoms
    return pd.concat(parts, ignore_index=True)


def _load_geometries(week: int, region_ids: list[str]) -> tuple[dict, object]:
    """({region_id: shapely geometry}, crs) for the given regions only.

    Reads the snapshot in batches of 1,000 rows and keeps only the wanted rows, so
    only their geometries are ever turned into shapes. (gpd.read_parquet with a
    filter peaked at about 370 MB for 300 rows of week 4; this peaks near 210 MB.)
    """
    pf = pq.ParquetFile(_release_path(week))
    wanted = pa.array(list(region_ids), type=pa.string())
    ids, wkb = [], []
    for batch in pf.iter_batches(batch_size=1000, columns=["region_id", "geometry"]):
        sub = batch.filter(pc.is_in(batch.column(0), value_set=wanted))
        if sub.num_rows:
            ids += sub.column(0).to_pylist()
            wkb += sub.column(1).to_pylist()
    geo = json.loads((pf.schema_arrow.metadata or {}).get(b"geo", b"{}"))
    crs = geo.get("columns", {}).get("geometry", {}).get("crs")
    crs = CRS.from_json_dict(crs) if isinstance(crs, dict) else "EPSG:4326"
    return dict(zip(ids, shapely.from_wkb(wkb))), crs


# Kept under their old names: gaps.py and the tests use them. One copy of each, in the shared modules.
_territories_by_sovereign = da.territories_by_sovereign
_shares = lod.equal_shares


def _sample_equal_share(gdf: gpd.GeoDataFrame, limit: int) -> gpd.GeoDataFrame:
    """Cap to `limit` rows with an equal share per dataset (repeatable).

    No sampling when len(gdf) <= limit. Output order: datasets in sorted id
    order, each dataset's rows in sample order (random_state=0). A single
    dataset behaves as sample(limit, random_state=0). Works on a plain
    DataFrame too (only the "dataset" column is used).
    """
    if len(gdf) <= limit:
        return gdf
    counts = gdf["dataset"].value_counts().to_dict()
    alloc = _shares(counts, limit)
    parts = [
        gdf[gdf["dataset"] == d].sample(n, random_state=0)
        for d, n in sorted(alloc.items())
        if n > 0
    ]
    return pd.concat(parts)


@router.get("/releases")
def get_releases() -> dict:
    """Weeks (1-6) whose releases/week{N}.parquet exists, sorted, plus the newest.

    The files are the truth; manifest.json only supplies "datasets" per week
    (null when the manifest is missing, invalid or lacks that week). Read on
    every request so a rebuild shows without a restart. No snapshots is a valid
    answer: {"weeks": [], "latest": null}.
    """
    return da.release_weeks()


def _in_boxes(bounds: pd.DataFrame, boxes) -> np.ndarray:
    """True for the rows whose bounding box meets any of the boxes (west, south, east, north)."""
    keep = np.zeros(len(bounds), dtype=bool)
    for west, south, east, north in boxes:
        keep |= ((bounds["maxx"] >= west) & (bounds["minx"] <= east)
                 & (bounds["maxy"] >= south) & (bounds["miny"] <= north)).to_numpy()
    return keep


def _parse_view(bbox: str | None, zoom: str | None):
    """(view, zoom_value) from the two view parameters, or a 422 with a fixed sentence."""
    box_text = bbox.strip() if bbox is not None else ""
    try:
        view = lod.parse_bbox(box_text) if box_text else None
    except lod.BBoxError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    zoom_value = None
    if zoom is not None and zoom.strip():
        text = zoom.strip()
        # Length first: int() of a very long digit string raises ValueError (a 500), so it never gets there.
        if not (len(text) <= 2 and text.isascii() and text.isdigit() and lod.MIN_ZOOM <= int(text) <= lod.MAX_ZOOM):
            raise HTTPException(status_code=422, detail="zoom must be a whole number from 0 to 18")
        zoom_value = int(text)
    return view, zoom_value


def get_regions(
    week: int = Query(1, ge=1, le=6, description="Which weekly release snapshot to read from"),
    dataset: str | None = Query(None, description="Filter to a single dataset, e.g. WDPA/EBSA/IMMA"),
    limit: int | None = Query(
        None, ge=1, le=5000,
        description="Max features to return (demo payload size cap). Default 300; with `zoom` the default is "
        "the view cap (regions_lod.CAP).",
    ),
    datasets: str | None = Query(
        None,
        description="Comma-separated dataset ids (case-insensitive), e.g. WDPA,EBSA. "
        "If `dataset` is also given, the result is the INTERSECTION of both. Unknown ids match nothing.",
    ),
    iso3: str | None = Query(
        None,
        description="One sovereign or territory ISO3 code. Matches a region when the code equals any "
        "token of its semicolon-separated iso3 (exact, case-insensitive). A sovereign code also "
        "matches that sovereign's territory codes from eez.parquet (iso3=FRA includes NCL, PYF); "
        "a territory code matches only itself.",
    ),
    category: str | None = Query(
        None,
        description="Comma-separated region_type values: protected_area, important_area, pressure "
        "(frontend maps its labels to these). Unknown values match nothing.",
    ),
    q: str | None = Query(None, description="Case-insensitive substring of the region name; empty = no filter"),
    bbox: str | None = Query(
        None,
        description="west,south,east,north in degrees; only regions whose bounding box meets it. west > east "
        "crosses the 180th meridian. Switches on area-ranked capping (largest first) instead of the random sample.",
    ),
    zoom: str | None = Query(
        None,
        description="Map zoom, a whole number 0 to 18. Drops regions too small to see at that zoom, simplifies "
        "the geometry to half a pixel, and makes the default `limit` the view cap.",
    ),
) -> dict:
    """The regions as a GeoJSON dict. The HTTP route is `regions_endpoint` below, which runs this
    inside the geometry gate and serialises the result there too; call this directly only in tests."""
    # New parameters are validated first so a bad one never costs a snapshot read.
    view, zoom_value = _parse_view(bbox, zoom)

    rows = _attributes(week)

    def _csv(value: str | None, upper: bool = False) -> set[str]:
        items = {t.strip() for t in (value or "").split(",") if t.strip()}
        return {t.upper() for t in items} if upper else {t.lower() for t in items}

    # All filters are ANDed and applied BEFORE sampling, on the attribute table.
    if dataset:
        rows = rows[rows["dataset"] == dataset.upper()]
    if datasets is not None and datasets.strip():
        rows = rows[rows["dataset"].isin(_csv(datasets, upper=True))]
    if category is not None and category.strip():
        rows = rows[rows["region_type"].str.lower().isin(_csv(category))]
    if iso3 is not None and iso3.strip():
        # iso3 is a ";"-separated string (e.g. "FRA;GBR") or null: exact token match.
        # A sovereign code also matches its territory codes (FRA -> NCL, PYF), taken from
        # eez.parquet; a territory or unknown code matches only itself.
        code = iso3.strip().upper()
        wanted = {code} | set(_territories_by_sovereign().get(code, ()))
        # astype(bool): on an empty frame map() gives an object series, which pandas would read as
        # a column selection and drop every column (500 KeyError 'region_id' on the live site).
        rows = rows[
            rows["iso3"].fillna("").map(lambda s: not wanted.isdisjoint(t.strip().upper() for t in s.split(";"))).astype(bool)
        ]
    if q is not None and q.strip():
        rows = rows[
            rows["name"].fillna("").str.contains(q.strip(), case=False, regex=False).astype(bool)
        ]
    matched = len(rows)  # count after the attribute filters, BEFORE the view and sampling

    legacy = view is None and zoom_value is None
    if legacy:
        # Legacy_Request: exactly the behaviour from before the view parameters existed.
        cap = limit if limit is not None else DEFAULT_LIMIT
        in_view = visible = matched
        rows = _sample_equal_share(rows, cap)
        min_area, tolerance = None, SIMPLIFY_TOLERANCE_DEG
    else:
        cap = limit if limit is not None else (lod.CAP if zoom_value is not None else DEFAULT_LIMIT)
        lat = lod.center_lat(view) if view is not None else 0.0
        bounds = _bounds(week)
        if view is not None and len(rows):
            rows = rows[_in_boxes(bounds.loc[rows.index], lod.split_bbox(view))]
        in_view = len(rows)
        if zoom_value is not None:
            if len(rows):
                is_point = bounds.loc[rows.index, "is_point"]
                rows = rows[lod.visible_mask_from(rows["area_km2"], is_point, zoom_value, lat).to_numpy()]
            min_area, tolerance = lod.min_area_km2(zoom_value, lat), lod.tolerance_deg(zoom_value)
        else:
            min_area, tolerance = None, SIMPLIFY_TOLERANCE_DEG
        visible = len(rows)
        rows = lod.cap_by_area(rows, cap)

    # Geometry for the selected rows only, joined on region_id (unique in weeks 1 to 4, checked 24 Nov).
    if len(rows):
        by_id, crs = _load_geometries(week, rows["region_id"].tolist())
    else:
        by_id, crs = {}, "EPSG:4326"
    gdf = gpd.GeoDataFrame(rows.copy(), geometry=rows["region_id"].map(by_id).tolist(), crs=crs)
    del by_id
    if legacy:
        gdf["geometry"] = gdf.geometry.simplify(tolerance, preserve_topology=True)  # byte for byte as before
    elif len(gdf):
        # View-based: fast simplification with a safe fallback, coordinates rounded to the zoom's precision.
        gdf["geometry"] = lod.round_coordinates(
            lod.simplify_for_view(gdf.geometry, tolerance), lod.coordinate_decimals(tolerance))
    result = json.loads(gdf.to_json())
    del gdf
    result["matched"] = int(matched)  # additive foreign member (GeoJSON allows it)
    # Additive members for the view-based map (docs/contracts.md): matched >= in_view >= visible >= returned.
    result["in_view"] = int(in_view)
    result["visible"] = int(visible)
    result["returned"] = len(result["features"])
    result["capped"] = bool(visible > cap)
    result["min_area_km2"] = None if min_area is None else round(float(min_area), 2)
    result["tolerance_deg"] = round(float(tolerance), 5)
    return result


@router.get("/regions", response_model=None)
@wraps(get_regions)  # same query parameters (FastAPI reads the signature through __wrapped__)
def regions_endpoint(**params) -> Response:
    """GET /regions. The whole request, including turning the result into JSON bytes, runs inside the
    geometry gate, so at most GEOMETRY_SLOTS requests hold big Python objects at once (FastAPI would
    otherwise serialise the dict after the gate, while the next request builds its geometry). The
    bytes are what FastAPI's default JSON response would send. Bad `bbox`/`zoom` get their 422 before
    waiting; a request that waits longer than GEOMETRY_WAIT_S gets a fixed 503 "busy" sentence."""
    _parse_view(params.get("bbox"), params.get("zoom"))
    if not _GEOMETRY_GATE.acquire(timeout=GEOMETRY_WAIT_S):
        raise HTTPException(status_code=503, detail=BUSY_DETAIL)
    try:
        result = get_regions(**params)
        body = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")).encode("utf-8")
        del result
    finally:
        _GEOMETRY_GATE.release()
    return Response(content=body, media_type="application/json")
