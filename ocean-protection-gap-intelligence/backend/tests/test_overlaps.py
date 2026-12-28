"""Overlaps (26 Nov): backend/services/overlaps.py, GET /overlaps (backend/api/routes/overlaps.py) and
the frontend overlap view (frontend/js/overlaps.js, static checks; node is not installed).

Optional requirements of the 21 Nov list: "compare/see where several types of important areas
converge/overlap" and "display only the overlap between filtered categories". The route tests use a
synthetic week 6 snapshot in a temporary folder; caches keyed by week are cleared around them.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import geopandas as gpd
import pytest
import shapely
from fastapi import HTTPException
from hypothesis import given, settings, strategies as st
from shapely.geometry import MultiPolygon, Point, box

from backend.api.routes import overlaps as route
from backend.api.routes import regions as rg
from backend.services import overlaps as ov
from backend.services.query_engine import data_access as da

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "frontend" / "js"


# ------------------------------------------------------------------ the service

def test_pairs_and_triples_with_areas():
    groups = {"A": [box(0, 0, 2, 2)], "B": [box(1, 0, 3, 2)], "C": [box(1, 1, 4, 4)]}
    out = ov.overlap_features(groups, min_groups=2)
    combos = {tuple(f["groups"]): f for f in out}
    assert list(combos) == [("A", "B", "C"), ("A", "B"), ("A", "C"), ("B", "C")]  # largest combination first
    assert combos[("A", "B", "C")]["geometry"].equals(box(1, 1, 2, 2))
    assert combos[("A", "B")]["count"] == 2 and combos[("A", "B")]["geometry"].area == pytest.approx(2.0)
    # 1 x 1 degree at the equator is about 12,300 km2 in EPSG:6933
    assert 12000 < combos[("A", "B", "C")]["area_km2"] < 12500


def test_overlaps_inside_one_group_do_not_count_and_min_all():
    groups = {"A": [box(0, 0, 2, 2), box(1, 1, 3, 3)], "B": [box(5, 5, 6, 6)]}
    assert ov.overlap_features(groups) == []
    all_three = ov.overlap_features({"A": [box(0, 0, 2, 2)], "B": [box(1, 0, 3, 2)], "C": [box(1, 1, 4, 4)]}, min_groups=3)
    assert [f["groups"] for f in all_three] == [["A", "B", "C"]]


def test_clip_points_and_invalid_shapes():
    bowtie = shapely.Polygon([(0, 0), (2, 2), (2, 0), (0, 2), (0, 0)])  # self-intersecting
    groups = {"A": [bowtie, Point(1, 1)], "B": [box(0, 0, 2, 2)]}
    out = ov.overlap_features(groups, clip=box(0, 0, 1, 2))
    assert len(out) == 1 and out[0]["geometry"].bounds[2] <= 1 + 1e-9 and out[0]["geometry"].is_valid
    with pytest.raises(ValueError):
        ov.overlap_features({"A": [box(0, 0, 1, 1)]})
    with pytest.raises(ValueError):
        ov.overlap_features({"A": [], "B": []}, min_groups=3)


boxes = st.tuples(st.floats(-50, 50), st.floats(-50, 50), st.floats(0.5, 20), st.floats(0.5, 20)).map(
    lambda t: box(t[0], t[1], t[0] + t[2], t[1] + t[3]))


@settings(max_examples=150, deadline=None)
@given(st.lists(boxes, min_size=1, max_size=4), st.lists(boxes, min_size=1, max_size=4), st.lists(boxes, max_size=3))
def test_property_overlaps_lie_inside_every_group_and_pairs_cover_triples(a, b, c):
    groups = {"A": a, "B": b} | ({"C": c} if c else {})
    joined = {k: shapely.union_all(v) for k, v in groups.items()}
    out = ov.overlap_features(groups, min_groups=2)
    assert len({tuple(f["groups"]) for f in out}) == len(out)
    for f in out:
        g = f["geometry"]
        assert g.is_valid and g.area > 0 and f["count"] == len(f["groups"]) >= 2 and f["area_km2"] >= 0
        for label in f["groups"]:
            assert g.difference(joined[label].buffer(1e-9)).area < 1e-6
    by = {tuple(f["groups"]): f["geometry"] for f in out}
    if ("A", "B", "C") in by:  # a triple overlap is inside each of its pairs
        for pair in (("A", "B"), ("A", "C"), ("B", "C")):
            assert by[("A", "B", "C")].difference(by[pair].buffer(1e-9)).area < 1e-6


# ------------------------------------------------------------------ GET /overlaps on a synthetic snapshot

def _clear():
    for fn in (rg._load_attributes, rg._load_bounds, da._site_types, da.territories_by_sovereign, da.load_release_attributes):
        fn.cache_clear()


@pytest.fixture
def snapshot(in_tmp_cwd):
    _clear()
    rows = [
        ("EBSA:1", "EBSA", "important_area", box(140, -30, 150, -20), {}),
        ("IMMA:1", "IMMA", "important_area", box(145, -25, 155, -15), {}),
        ("KBA:1", "KBA", "important_area", box(146, -24, 148, -22), {}),
        ("WDPA:1", "WDPA", "protected_area", box(144, -28, 147, -21), {"SITE_TYPE": "PA"}),
        ("WDPA:2", "WDPA", "protected_area", box(149, -22, 151, -18), {"SITE_TYPE": "OECM"}),
        ("WDPA:3", "WDPA", "protected_area", Point(146, -23), {"SITE_TYPE": "PA"}),
    ]
    gdf = gpd.GeoDataFrame({
        "region_id": [r[0] for r in rows], "source_id": [r[0] for r in rows], "name": [r[0] for r in rows],
        "dataset": [r[1] for r in rows], "region_type": [r[2] for r in rows], "iso3": ["AUS"] * len(rows),
        "area_km2": [shapely.area(r[3]) * 12300 for r in rows], "metadata": [json.dumps(r[4]) for r in rows],
    }, geometry=[r[3] for r in rows], crs="EPSG:4326")
    rel = in_tmp_cwd / "data" / "processed" / "releases"
    rel.mkdir(parents=True)
    gdf.to_parquet(rel / "week6.parquet")  # rg.RELEASES_DIR is relative, so this folder is read
    yield in_tmp_cwd
    _clear()


def call(groups, mn=None, bbox="130,-40,170,-5", zoom="5", iso3=None):
    return route.get_overlaps(groups, mn, bbox, zoom, iso3, 6)


def test_types_overlap_in_view(snapshot):
    r = call("EBSA;IMMA;KBA", 2)
    props = [f["properties"] for f in r["features"]]
    assert props[0]["groups"] == ["EBSA", "IMMA", "KBA"] and props[0]["count"] == 3
    assert {tuple(p["groups"]) for p in props} == {("EBSA", "IMMA", "KBA"), ("EBSA", "IMMA"), ("EBSA", "KBA"), ("IMMA", "KBA")}
    assert r["groups"] == ["EBSA", "IMMA", "KBA"] and r["min"] == 2 and r["week"] == 6 and r["capped"] is False
    assert r["considered"] == {"EBSA": 1, "IMMA": 1, "KBA": 1}
    json.dumps(r)


def test_categories_with_mpa_and_oecm_and_points_left_out(snapshot):
    both = call("MPA,OECM;EBSA,IMMA")
    assert [f["properties"]["groups"] for f in both["features"]] == [["MPA+OECM", "EBSA+IMMA"]]
    assert both["considered"] == {"MPA+OECM": 2, "EBSA+IMMA": 2}  # the point site is not used
    oecm = call("OECM;EBSA")  # only the OECM site counts: its box meets EBSA in 149..150 x -22..-20
    assert len(oecm["features"]) == 1 and oecm["considered"] == {"OECM": 1, "EBSA": 1}
    ring = oecm["features"][0]["geometry"]["coordinates"][0]
    assert {x for x, _ in ring} == {149.0, 150.0} and {y for _, y in ring} == {-22.0, -20.0}
    assert call("MPA;KBA")["features"][0]["properties"]["groups"] == ["MPA", "KBA"]
    assert call("OECM;IMMA")["considered"] == {"OECM": 1, "IMMA": 1}


def test_view_and_country_limit_the_regions(snapshot):
    far = call("EBSA;IMMA", bbox="-10,40,10,50")
    assert far["features"] == [] and far["considered"] == {"EBSA": 0, "IMMA": 0}
    assert call("EBSA;IMMA", iso3="FJI")["considered"] == {"EBSA": 0, "IMMA": 0}


@pytest.mark.parametrize("groups,mn,bbox,zoom,needle", [
    ("EBSA", None, "130,-40,170,-5", "5", "groups"),
    ("EBSA;IMMA;KBA;ISRA;WDPA", None, "130,-40,170,-5", "5", "groups"),
    ("EBSA;NOPE", None, "130,-40,170,-5", "5", "dataset ids"),
    ("EBSA;IMMA", 3, "130,-40,170,-5", "5", "min"),
    ("EBSA;IMMA", None, "130,-40,170,-5", "3", "Zoom in"),
    ("EBSA;IMMA", None, "bad", "5", "bbox"),
])
def test_bad_requests_are_422(snapshot, groups, mn, bbox, zoom, needle):
    with pytest.raises(HTTPException) as e:
        call(groups, mn, bbox, zoom)
    assert e.value.status_code == 422 and needle.lower() in e.value.detail.lower()


def test_route_is_registered():
    from backend.api.main import app
    assert any(getattr(r, "path", None) == "/overlaps" for r in route.router.routes)
    assert "overlaps_route.router" in (ROOT / "backend" / "api" / "main.py").read_text(encoding="utf-8")
    assert app is not None


# ------------------------------------------------------------------ frontend (static)

def code(name):
    return re.sub(r"//.*", "", (JS / name).read_text(encoding="utf-8"))


def test_frontend_overlap_view_is_wired_and_safe():
    ovjs, state, regions, wdpa, legend = (code(n) for n in ("overlaps.js", "state.js", "regions.js", "wdpaFull.js", "legend.js"))
    assert 'OVERLAP_MODES = ["off", "types", "categories"]' in state and 'overlap: "off"' in state
    assert "MIN_ZOOM = 4" in ovjs and "/overlaps?groups=" in ovjs and ovjs.count("fetch(") == 1
    assert "id !== counter" in ovjs and "innerHTML" not in ovjs and "bindTooltip(tip" in ovjs
    assert 'filters.overlap !== "off"' in regions and 'filters.overlap !== "off"' in wdpa
    assert "overlapsresult" in legend and "overlap.datasets.includes(id)" in legend  # IMMA/KBA citations follow
    app = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert app.count("initOverlaps();") == 1 and html.count('id="overlap-panel"') == 1
