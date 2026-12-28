"""Tests for GET /regions with bbox and zoom (spec regions-coverage, task 1.3).

Validates: Requirements 1.3, 1.4, 4.1-4.8, 8.1, 8.3, 8.4 of spec regions-coverage.
The route function is called directly (httpx is not installed); every parameter is given.
Tests that need the snapshot skip when it is absent.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import geopandas as gpd
import pytest
from fastapi import HTTPException
from hypothesis import given, settings, strategies as st

from backend.api.routes import regions as route
from backend.services import regions_lod as lod
from backend.services.query_engine import data_access as da

ROOT = Path(__file__).resolve().parents[2]
needs_snapshots = pytest.mark.skipif(
    not (ROOT / "data" / "processed" / "releases" / "week3.parquet").is_file(),
    reason="release snapshots not present (not in git)",
)

EUROPE = "-12,34,35,60"
CARIBBEAN = "-90,8,-58,27"
FIJI = "170,-25,-170,-10"  # crosses the 180th meridian


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def call(**given) -> dict:
    names = inspect.signature(route.get_regions).parameters
    kwargs = {name: given.get(name) for name in names}
    kwargs.setdefault("week", 3)
    if kwargs["week"] is None:
        kwargs["week"] = 3
    return route.get_regions(**kwargs)


def endpoint(**given) -> dict:
    """The registered HTTP route (inside the geometry gate), its JSON body parsed."""
    names = inspect.signature(route.get_regions).parameters
    kwargs = {name: given.get(name) for name in names}
    kwargs["week"] = kwargs["week"] or 3
    return json.loads(route.regions_endpoint(**kwargs).body)


def ids(result: dict) -> set[str]:
    return {f["properties"]["region_id"] for f in result["features"]}


def relation_holds(r: dict) -> bool:
    return r["matched"] >= r["in_view"] >= r["visible"] >= r["returned"] == len(r["features"])


@needs_snapshots
@pytest.mark.parametrize("params", [
    {"bbox": EUROPE, "zoom": "5"}, {"bbox": CARIBBEAN, "zoom": "6"}, {"bbox": FIJI, "zoom": "6"},
    {"zoom": "2"}, {"bbox": EUROPE}, {"zoom": "2", "datasets": "WDPA"}, {"bbox": CARIBBEAN, "zoom": "4", "q": "reef"},
    {"bbox": EUROPE, "zoom": "5", "limit": 40}, {"limit": 300}, {},
])
def test_counts_relation_and_members(params):
    r = call(**params)
    assert relation_holds(r)
    assert r["capped"] == (r["visible"] > (params.get("limit") or (lod.CAP if "zoom" in params else 300)))
    assert {"matched", "in_view", "visible", "returned", "capped", "min_area_km2", "tolerance_deg"} <= set(r)
    assert r["type"] == "FeatureCollection"


@needs_snapshots
def test_legacy_request_members_are_uniform():
    r = call(limit=300)
    assert r["in_view"] == r["visible"] == r["matched"] == 18653
    assert r["returned"] == 300 and r["capped"] is True and r["min_area_km2"] is None and r["tolerance_deg"] == 0.01
    assert call(datasets="EBSA", limit=1000)["capped"] is False


@needs_snapshots
def test_zoom_sets_default_limit_threshold_and_tolerance():
    r = call(zoom="2")
    assert r["min_area_km2"] == pytest.approx(lod.min_area_km2(2), abs=0.01)
    assert r["tolerance_deg"] == pytest.approx(lod.tolerance_deg(2), abs=1e-5)
    assert r["returned"] <= lod.CAP
    assert all(f["properties"]["area_km2"] >= r["min_area_km2"] for f in r["features"])


@needs_snapshots
def test_bbox_without_zoom_applies_no_threshold_and_default_tolerance():
    r = call(bbox=CARIBBEAN, limit=5000)
    assert r["visible"] == r["in_view"] and r["min_area_km2"] is None and r["tolerance_deg"] == 0.01
    assert r["in_view"] == r["returned"] and r["in_view"] > 300  # more than the legacy default sample


@needs_snapshots
def test_world_view_shows_every_visible_region_when_not_capped():
    r = call(zoom="2")
    assert r["capped"] is False
    assert r["visible"] == r["returned"] and r["returned"] > 300


@needs_snapshots
def test_dense_view_is_not_a_random_sample_the_largest_come_first():
    full = call(bbox=EUROPE, zoom="6", datasets="WDPA", limit=5000)
    small = call(bbox=EUROPE, zoom="6", datasets="WDPA", limit=60)
    assert small["capped"] is True and small["returned"] == 60
    areas = sorted(((-f["properties"]["area_km2"], f["properties"]["region_id"]) for f in full["features"]))
    assert ids(small) == {rid for _, rid in areas[:60]}


@needs_snapshots
def test_equal_share_when_capped_across_datasets():
    r = call(zoom="3", limit=30)
    by = {}
    for f in r["features"]:
        by[f["properties"]["dataset"]] = by.get(f["properties"]["dataset"], 0) + 1
    assert sum(by.values()) == 30 and max(by.values()) - min(by.values()) <= 1


@needs_snapshots
def test_the_visible_set_only_grows_with_zoom_for_the_same_view():
    previous: set = set()
    for z in ("3", "4", "5", "6", "7"):
        now = ids(call(bbox=CARIBBEAN, zoom=z, datasets="WDPA", limit=5000))
        assert previous <= now
        previous = now
    assert len(previous) > 300


@needs_snapshots
def test_antimeridian_view_equals_the_union_of_its_two_sides():
    both = call(bbox=FIJI, zoom="6", limit=5000)
    east = call(bbox="170,-25,180,-10", zoom="6", limit=5000)
    west = call(bbox="-180,-25,-170,-10", zoom="6", limit=5000)
    assert ids(both) == ids(east) | ids(west) and len(ids(east)) > 0 and len(ids(west)) > 0
    assert len(both["features"]) == len(ids(both))  # no duplicates


@needs_snapshots
def test_wrapped_world_copy_and_world_width_boxes():
    assert ids(call(bbox="190,-25,200,-10", zoom="6", limit=5000)) == ids(call(bbox="-170,-25,-160,-10", zoom="6", limit=5000))
    assert call(bbox="-540,-60,540,60", zoom="2")["in_view"] >= call(bbox="-180,-60,180,60", zoom="2")["in_view"] - 0


@needs_snapshots
def test_point_sites_appear_from_zoom_6():
    snap = gpd.read_parquet(ROOT / "data" / "processed" / "releases" / "week3.parquet")
    point = snap[snap.geometry.geom_type.isin(lod.POINT_TYPES)].iloc[0]
    x, y = point.geometry.centroid.x, point.geometry.centroid.y
    view = f"{x - 0.2},{y - 0.2},{x + 0.2},{y + 0.2}"
    assert point["region_id"] not in ids(call(bbox=view, zoom="5", limit=5000))
    assert point["region_id"] in ids(call(bbox=view, zoom="6", limit=5000))
    assert point["region_id"] in ids(call(bbox=view, limit=5000))  # no zoom: no threshold


@needs_snapshots
def test_filters_combine_with_the_view():
    r = call(bbox=EUROPE, zoom="5", datasets="IMMA")
    assert {f["properties"]["dataset"] for f in r["features"]} <= {"IMMA"}
    r = call(bbox=CARIBBEAN, zoom="6", iso3="CUB", limit=5000)
    assert r["returned"] >= 1 and all("CUB" in (f["properties"]["iso3"] or "") for f in r["features"])


@needs_snapshots
def test_an_empty_view_is_a_valid_answer():
    r = call(bbox="20,-5,21,-4", zoom="8", datasets="WDPA")  # inland, central Africa
    assert relation_holds(r) and r["returned"] == len(r["features"])


@needs_snapshots
def test_no_metadata_and_geometry_is_simplified_and_capped():
    r = call(zoom="3", limit=5000)
    assert r["returned"] <= 5000
    assert all("metadata" not in f["properties"] for f in r["features"])
    full = gpd.read_parquet(ROOT / "data" / "processed" / "releases" / "week3.parquet")
    raw = full[full["region_id"] == r["features"][0]["properties"]["region_id"]].geometry.iloc[0]
    got = r["features"][0]["geometry"]
    assert len(json.dumps(got)) < len(json.dumps(raw.__geo_interface__)) or raw.geom_type in lod.POINT_TYPES


@needs_snapshots
@settings(max_examples=25, deadline=None)
@given(st.floats(-170, 160), st.floats(-60, 50), st.floats(2, 60), st.floats(2, 40), st.integers(0, 9))
def test_relation_holds_for_random_views(west, south, width, height, zoom):
    r = call(bbox=f"{west},{south},{west + width},{min(south + height, 89)}", zoom=str(zoom))
    assert relation_holds(r) and r["returned"] <= lod.CAP


@pytest.mark.parametrize("bbox", ["1,2,3", "a,b,c,d", "0,20,5,10", "0,-91,5,10", "5,0,5,10", "-541,0,5,10", "nan,0,5,10"])
def test_bad_bbox_is_422_with_a_fixed_sentence(bbox):
    with pytest.raises(HTTPException) as err:
        call(bbox=bbox)
    assert err.value.status_code == 422 and "bbox" in err.value.detail
    assert "\\" not in err.value.detail and "Traceback" not in err.value.detail


@pytest.mark.parametrize("zoom", ["-1", "19", "2.5", "abc", "1e1", "０", "99", "007", "9" * 5000])
def test_bad_zoom_is_422_with_a_fixed_sentence(zoom):
    with pytest.raises(HTTPException) as err:
        call(zoom=zoom)
    assert err.value.status_code == 422 and err.value.detail == "zoom must be a whole number from 0 to 18"


@needs_snapshots
def test_blank_new_parameters_mean_legacy_behaviour():
    legacy = call(limit=300)
    blank = call(limit=300, bbox="  ", zoom=" ")
    assert [f["properties"]["region_id"] for f in blank["features"]] == [f["properties"]["region_id"] for f in legacy["features"]]
    assert blank["min_area_km2"] is None


@needs_snapshots
def test_validation_runs_before_the_snapshot_is_read(monkeypatch):
    def boom(week):
        raise AssertionError("snapshot read for an invalid request")
    monkeypatch.setattr(route, "_load_attributes", boom)
    with pytest.raises(HTTPException):
        call(bbox="bad")
    with pytest.raises(HTTPException):
        call(zoom="bad")


# ------------------------------------------------------------------ concurrency (pre-merge review)

@needs_snapshots
def test_only_one_request_at_a_time_does_the_heavy_geometry_work(monkeypatch):
    import threading
    import time

    real = route._load_geometries
    state = {"now": 0, "most": 0}
    lock = threading.Lock()

    def counted(week, ids):
        with lock:
            state["now"] += 1
            state["most"] = max(state["most"], state["now"])
        time.sleep(0.15)
        try:
            return real(week, ids)
        finally:
            with lock:
                state["now"] -= 1

    monkeypatch.setattr(route, "_load_geometries", counted)
    results, errors = [], []

    def one(box):
        try:
            results.append(endpoint(bbox=box, zoom="6", datasets="EBSA,IMMA"))
        except Exception as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=one, args=(b,)) for b in (CARIBBEAN, EUROPE, FIJI, "100,-45,155,-8")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors and len(results) == 4
    assert state["most"] == route.GEOMETRY_SLOTS == 1


@needs_snapshots
def test_a_request_that_waits_too_long_gets_a_fixed_busy_503(monkeypatch):
    monkeypatch.setattr(route, "GEOMETRY_WAIT_S", 0.05)
    assert route._GEOMETRY_GATE.acquire(timeout=5)
    try:
        with pytest.raises(HTTPException) as err:
            endpoint(bbox=CARIBBEAN, zoom="6")
        with pytest.raises(HTTPException) as bad:  # a bad parameter gets its 422 without waiting
            endpoint(bbox="nope", zoom="6")
    finally:
        route._GEOMETRY_GATE.release()
    assert err.value.status_code == 503 and err.value.detail == route.BUSY_DETAIL
    assert bad.value.status_code == 422
    assert endpoint(bbox=CARIBBEAN, zoom="6")["returned"] >= 0  # the gate is free again afterwards


@needs_snapshots
def test_the_endpoint_sends_the_same_bytes_fastapi_would_and_is_the_registered_route():
    from fastapi.responses import JSONResponse

    from backend.api.main import app

    for params in ({"limit": 300}, {"bbox": CARIBBEAN, "zoom": "6"}, {"datasets": "IMMA", "limit": 7}):
        names = inspect.signature(route.get_regions).parameters
        kwargs = {n: params.get(n) for n in names}
        kwargs["week"] = 3
        sent = route.regions_endpoint(**kwargs)
        assert sent.media_type == "application/json"
        assert sent.body == JSONResponse(route.get_regions(**kwargs)).body  # what FastAPI sent before
    found = [r for r in app.routes if getattr(r, "path", "") == "/regions"]
    assert len(found) == 1 and found[0].endpoint is route.regions_endpoint and found[0].methods == {"GET"}
    assert {p.name for p in found[0].dependant.query_params} == set(inspect.signature(route.get_regions).parameters)


def test_a_burst_of_cold_requests_builds_each_table_once(monkeypatch):
    import threading
    import time
    from functools import lru_cache

    builds = {"n": 0}

    @lru_cache(maxsize=6)
    def slow_bounds(week):
        builds["n"] += 1
        time.sleep(0.2)
        return f"bounds-{week}"

    monkeypatch.setattr(route, "_load_bounds", slow_bounds)
    out = []
    threads = [threading.Thread(target=lambda: out.append(route._bounds(4))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert out == ["bounds-4"] * 5 and builds["n"] == 1
