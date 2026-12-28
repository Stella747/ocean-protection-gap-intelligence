"""Tests for the Level_Of_Detail helpers (spec regions-coverage, task 1.2).

Validates: Requirements 1.3, 3.7, 4.1-4.4, 4.7, 4.8 of spec regions-coverage.
"""
from __future__ import annotations

import math

import geopandas as gpd
import pandas as pd
import pytest
from hypothesis import given, settings, strategies as st
from shapely.geometry import MultiPoint, Point, box

from backend.api.routes import regions as route
from backend.services import regions_lod as lod


# ------------------------------------------------------------------ zoom rules

@pytest.mark.parametrize("zoom,expected_area,expected_tol", [
    (2, 13784, 0.1758), (4, 862, 0.0439), (6, 54, 0.011), (8, 3.37, 0.005),
])
def test_design_table_values(zoom, expected_area, expected_tol):
    assert lod.min_area_km2(zoom) == pytest.approx(expected_area, rel=0.01)
    assert lod.tolerance_deg(zoom) == pytest.approx(expected_tol, rel=0.01)


def test_pixel_size_halves_with_each_zoom_and_shrinks_with_latitude():
    assert lod.pixel_km(3) == pytest.approx(lod.pixel_km(2) / 2)
    assert lod.pixel_km(2, 60) == pytest.approx(lod.pixel_km(2) * 0.5, rel=0.01)
    assert lod.pixel_km(2, 89.9) == lod.pixel_km(2, 70)  # latitude is limited, cos never nears 0
    assert lod.pixel_km(2, -45) == lod.pixel_km(2, 45)


def test_tolerance_is_clamped():
    assert lod.tolerance_deg(0) == lod.TOLERANCE_MAX == 0.35
    assert lod.tolerance_deg(18) == lod.TOLERANCE_MIN == 0.005


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 17), st.floats(-90, 90))
def test_threshold_and_tolerance_never_rise_with_zoom(zoom, lat):
    assert lod.min_area_km2(zoom + 1, lat) < lod.min_area_km2(zoom, lat)
    assert lod.tolerance_deg(zoom + 1) <= lod.tolerance_deg(zoom)
    assert lod.TOLERANCE_MIN <= lod.tolerance_deg(zoom) <= lod.TOLERANCE_MAX


def frame() -> gpd.GeoDataFrame:
    rows = [
        ("A:1", "WDPA", 20000.0, box(0, 0, 1, 1)),
        ("A:2", "WDPA", 100.0, box(2, 0, 3, 1)),
        ("A:3", "WDPA", None, box(4, 0, 5, 1)),
        ("A:4", "WDPA", 0.0, Point(6, 6)),
        ("A:5", "WDPA", 0.0, MultiPoint([(7, 7), (8, 8)])),
        ("B:1", "EBSA", 500000.0, box(10, 0, 20, 10)),
    ]
    return gpd.GeoDataFrame(
        {"region_id": [r[0] for r in rows], "dataset": [r[1] for r in rows], "area_km2": [r[2] for r in rows]},
        geometry=[r[3] for r in rows], crs="EPSG:4326")


def test_visibility_rules():
    g = frame()
    z2 = lod.visible_mask(g, 2)  # threshold about 13,800 km2
    assert list(g.loc[z2, "region_id"]) == ["A:1", "A:3", "B:1"]  # unknown area kept, points hidden
    z5 = lod.visible_mask(g, 5)  # threshold about 215 km2: the 100 km2 region is still too small
    assert set(g.loc[z5, "region_id"]) == {"A:1", "A:3", "B:1"}
    z6 = lod.visible_mask(g, 6)  # threshold about 54 km2; points appear at zoom 6
    assert set(g.loc[z6, "region_id"]) == {"A:1", "A:2", "A:3", "A:4", "A:5", "B:1"}


def test_visible_set_only_grows_with_zoom():
    g = frame()
    previous: set = set()
    for z in range(0, 19):
        now = set(g.loc[lod.visible_mask(g, z), "region_id"])
        assert previous <= now
        previous = now


# ------------------------------------------------------------------ bbox

def test_parse_bbox_ok():
    assert lod.parse_bbox("-12.5, 34 ,35,60") == (-12.5, 34.0, 35.0, 60.0)
    assert lod.parse_bbox("170,-25,-170,-10") == (170.0, -25.0, -170.0, -10.0)  # crosses the date line
    assert lod.parse_bbox("-540,-90,540,90") == (-540.0, -90.0, 540.0, 90.0)


@pytest.mark.parametrize("text", [
    None, 5, "", "1,2,3", "1,2,3,4,5", "a,b,c,d", "1,2,3,nan", "1,2,3,inf", "0,10,5,10", "0,20,5,10",
    "0,-91,5,10", "0,0,5,91", "-541,0,5,10", "0,0,541,10", "5,0,5,10", "1,2,3,",
])
def test_parse_bbox_rejects(text):
    with pytest.raises(lod.BBoxError) as err:
        lod.parse_bbox(text)
    assert "bbox" in str(err.value) and "\\" not in str(err.value)


def test_split_bbox_cases():
    assert lod.split_bbox((-12, 34, 35, 60)) == [(-12.0, 34, 35.0, 60)]
    assert lod.split_bbox((170, -25, -170, -10)) == [(170.0, -25, 180.0, -10), (-180.0, -25, -170.0, -10)]
    assert lod.split_bbox((-180, -60, 360, 60)) == [(-180.0, -60, 180.0, 60)]  # 540 wide: the whole world
    assert lod.split_bbox((-200, 0, -100, 10)) == [(160.0, 0, 180.0, 10), (-180.0, 0, -100.0, 10)]  # wrapped past -180
    assert lod.split_bbox((100, 0, 180, 10)) == [(100.0, 0, 180.0, 10)]  # east on the date line stays one box
    assert lod.split_bbox((190, 0, 200, 10)) == [(-170.0, 0, -160.0, 10)]  # a wrapped copy of the world


@settings(max_examples=80, deadline=None)
@given(st.floats(-540, 539), st.floats(0.5, 359), st.floats(-89, 0), st.floats(0.5, 89))
def test_split_boxes_cover_the_original_and_stay_in_range(west, width, south, height):
    east = west + width
    if east > lod.LON_LIMIT:
        east = lod.LON_LIMIT
    if east <= west:
        return
    boxes = lod.split_bbox((west, south, east, south + height))
    assert 1 <= len(boxes) <= 2
    for w, s, e, n in boxes:
        assert -180.0 <= w <= e <= 180.0 and s == south and n == south + height
    # a longitude inside the original box (modulo 360) lies in some part
    for t in (0.0, 0.5, 1.0):
        lon = west + t * (east - west)
        wrapped = ((lon + 180.0) % 360.0) - 180.0
        assert any(w - 1e-9 <= wrapped <= e + 1e-9 or (wrapped == -180.0 and e == 180.0) for w, _, e, _ in boxes)


def test_center_lat():
    assert lod.center_lat((0, -10, 5, 30)) == 10.0


# ------------------------------------------------------------------ capping

def many(n_a: int, n_b: int) -> gpd.GeoDataFrame:
    rows = [(f"A:{i}", "A", float((i * 37) % 1000 + 1)) for i in range(n_a)]
    rows += [(f"B:{i}", "B", float((i * 91) % 500 + 1)) for i in range(n_b)]
    return gpd.GeoDataFrame({"region_id": [r[0] for r in rows], "dataset": [r[1] for r in rows],
                             "area_km2": [r[2] for r in rows]},
                            geometry=[Point(0, 0)] * len(rows), crs="EPSG:4326")


def test_cap_keeps_the_largest_per_dataset_with_equal_shares():
    g = many(50, 10)
    out = lod.cap_by_area(g, 20)
    assert len(out) == 20
    by = out.groupby("dataset").size().to_dict()
    assert by == {"A": 10, "B": 10}  # equal share, B has exactly 10
    kept_a = set(out[out.dataset == "A"]["region_id"])
    rest_a = g[(g.dataset == "A") & ~g.region_id.isin(kept_a)]
    assert out[out.dataset == "A"]["area_km2"].min() >= rest_a["area_km2"].max()


def test_cap_redistributes_and_is_repeatable_and_unchanged_when_it_fits():
    g = many(100, 3)
    out = lod.cap_by_area(g, 20)
    assert out.groupby("dataset").size().to_dict() == {"A": 17, "B": 3}
    assert list(lod.cap_by_area(g, 20)["region_id"]) == list(out["region_id"])
    assert lod.cap_by_area(g, 1000) is g


def test_unknown_area_ranks_last_when_capping():
    g = many(5, 0)
    g.loc[0, "area_km2"] = None
    out = lod.cap_by_area(g, 4)
    assert "A:0" not in set(out["region_id"])


@settings(max_examples=60, deadline=None)
@given(st.dictionaries(st.sampled_from(list("ABCDE")), st.integers(0, 3000), min_size=1), st.integers(1, 6000))
def test_equal_shares_matches_the_route_and_respects_limits(counts, limit):
    alloc = lod.equal_shares(counts, limit)
    assert alloc == route._shares(counts, limit)
    assert sum(alloc.values()) == min(limit, sum(counts.values()))
    assert all(0 <= alloc[d] <= counts[d] for d in counts)


# ------------------------------------------------------------------ geometry for the view

@pytest.mark.parametrize("tolerance,decimals", [(0.35, 2), (0.1758, 2), (0.0439, 3), (0.011, 3), (0.0055, 4), (0.005, 4), (1e-9, 5)])
def test_coordinate_decimals(tolerance, decimals):
    assert lod.coordinate_decimals(tolerance) == decimals


def wiggly() -> gpd.GeoDataFrame:
    import numpy as np
    from shapely.geometry import Polygon
    angles = np.linspace(0, 2 * math.pi, 400, endpoint=False)
    ring = [(10 + (3 + 0.01 * math.sin(40 * a)) * math.cos(a), 10 + (3 + 0.01 * math.sin(40 * a)) * math.sin(a)) for a in angles]
    sliver = Polygon([(0, 0), (30, 0.0000001), (30, 0.0000002), (0, 0.0000001)])  # thin: may collapse when simplified
    return gpd.GeoSeries([Polygon(ring), sliver, Point(5, 5), Polygon()], crs="EPSG:4326")


def test_simplify_for_view_reduces_vertices_and_keeps_every_geometry():
    import shapely
    g = wiggly()
    out = lod.simplify_for_view(g, 0.1)
    assert list(out.index) == list(g.index)
    assert shapely.get_num_coordinates(out.values)[0] < shapely.get_num_coordinates(g.values)[0] / 4
    assert out.is_valid.all()
    assert not out.iloc[1].is_empty  # the sliver is redone with the safe simplifier, not lost
    assert out.iloc[2].equals(g.iloc[2]) and out.iloc[3].is_empty  # a point stays; an empty geometry stays empty


def test_simplify_for_view_is_not_slower_than_the_safe_simplifier_on_a_large_polygon():
    import time
    import numpy as np
    from shapely.geometry import Polygon
    angles = np.linspace(0, 2 * math.pi, 20000, endpoint=False)
    big = gpd.GeoSeries([Polygon([(50 * math.cos(a) * (1 + 0.001 * math.sin(300 * a)), 50 * math.sin(a)) for a in angles])])
    t = time.perf_counter(); safe = big.simplify(0.1, preserve_topology=True); slow = time.perf_counter() - t
    t = time.perf_counter(); fast = lod.simplify_for_view(big, 0.1); quick = time.perf_counter() - t
    assert quick <= slow * 1.5 + 0.05
    assert fast.is_valid.all() and not fast.iloc[0].is_empty and safe.iloc[0].area > 0


def test_round_coordinates_keeps_type_index_and_crs():
    g = gpd.GeoSeries([Point(1.23456789, 2.98765432), box(0.123456, 0.654321, 1.111111, 1.999999)], index=[7, 9], crs="EPSG:4326")
    out = lod.round_coordinates(g, 3)
    assert list(out.index) == [7, 9] and out.crs == g.crs
    assert (out.iloc[0].x, out.iloc[0].y) == (1.235, 2.988)
    assert out.iloc[1].bounds == (0.123, 0.654, 1.111, 2.0)
    assert [t for t in out.geom_type] == ["Point", "Polygon"]
