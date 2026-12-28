"""Zoom to and highlight one named region from chat (week 4 optional requirement: "the map can zoom
in on/highlight a specific MPA or seascape (sub-national view), e.g. based on instructions given in
chat"). Tool `map_zoom_to_region` (backend/services/query_engine/region_tools.py), the rules'
zoom intent with a place, and data_access.geometry_bounds / region_bounds.

Synthetic snapshots are written to a temporary folder as week 6, and the caches keyed by week
are cleared around each test, so no real data is touched or confused with the fixture.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import geopandas as gpd
import pytest
from hypothesis import given, settings, strategies as st
from shapely.geometry import MultiPolygon, Point, Polygon, box

from backend.services import chat
from backend.services.query_engine import call, data_access as da
from backend.services.query_engine.map_tools import validate_commands
from backend.services.query_engine.region_tools import match_names

ROOT = Path(__file__).resolve().parents[2]


def _clear():
    """Caches that read relative paths: the fixture runs in a temporary folder, so they must not leak."""
    from backend.services.chat import entities
    for fn in (da.load_release_attributes, da._site_types, da.load_country_stats, da.territories_by_sovereign,
               entities.country_index):
        fn.cache_clear()


@pytest.fixture
def snapshot(in_tmp_cwd):
    _clear()
    rows = [
        ("WDPA:1", "Great Barrier Reef", "WDPA", "protected_area", "AUS", 344000.0, box(142, -24, 153, -10), {"SITE_TYPE": "PA"}),
        ("WDPA:2", "Great Barrier Reef Coast", "WDPA", "protected_area", "AUS", 63000.0, box(145, -20, 147, -18), {"SITE_TYPE": "PA"}),
        ("WDPA:3", "Glass Sponge Reef Closure", "WDPA", "protected_area", "CAN", 10.0, box(-124, 49, -123.5, 49.5), {"SITE_TYPE": "OECM"}),
        # crosses the 180th meridian: two parts at 178..180 and -180..-178
        ("EBSA:1", "Fiji Dateline Waters", "EBSA", "important_area", "FJI", 50000.0,
         MultiPolygon([box(178, -18, 180, -16), box(-180, -18, -178, -16)]), {}),
        ("KBA:1", "Tiny Islet", "KBA", "important_area", "FJI", 0.0, Point(178.5, -17.3), {}),
    ]
    gdf = gpd.GeoDataFrame({
        "region_id": [r[0] for r in rows], "source_id": [r[0] for r in rows], "name": [r[1] for r in rows],
        "dataset": [r[2] for r in rows], "region_type": [r[3] for r in rows], "iso3": [r[4] for r in rows],
        "area_km2": [r[5] for r in rows], "metadata": [json.dumps(r[7]) for r in rows],
    }, geometry=[r[6] for r in rows], crs="EPSG:4326")
    rel = in_tmp_cwd / "data" / "processed" / "releases"
    rel.mkdir(parents=True)
    gdf.to_parquet(rel / "week6.parquet")
    yield in_tmp_cwd
    _clear()


def ok(name, args):
    out = call(name, args)
    assert out["ok"], out["error"]
    assert validate_commands(out["data"]["commands"]) == []
    return out["data"]


# ------------------------------------------------------------------ the tool

def test_exact_name_wins_and_largest_breaks_ties(snapshot):
    d = ok("map_zoom_to_region", {"name": "great barrier reef"})
    assert d["region"]["region_id"] == "WDPA:1" and d["matches"] == 1
    assert d["commands"] == [
        {"action": "setFilters", "filters": {"datasets": ["MPA"], "nameQuery": "Great Barrier Reef", "categories": []}},
        {"action": "zoomTo", "bounds": [142.0, -24.0, 153.0, -10.0]},
    ]
    part = ok("map_zoom_to_region", {"name": "barrier"})  # contained in two names: the larger one
    assert part["region"]["region_id"] == "WDPA:1" and part["other_matches"] == ["Great Barrier Reef Coast"]


def test_oecm_and_mpa_narrow_the_search_by_site_type(snapshot):
    d = ok("map_zoom_to_region", {"name": "reef", "dataset": "OECM"})
    assert d["region"]["region_id"] == "WDPA:3" and d["commands"][0]["filters"]["datasets"] == ["OECM"]
    assert ok("map_zoom_to_region", {"name": "reef", "dataset": "MPA"})["region"]["region_id"] == "WDPA:1"
    assert ok("map_zoom_to_region", {"name": "sponge"})["commands"][0]["filters"]["datasets"] == ["OECM"]


def test_dateline_region_gets_a_tight_box_and_points_a_small_one(snapshot):
    d = ok("map_zoom_to_region", {"name": "fiji dateline"})  # no country stats in the fixture: no country filter
    west, south, east, north = d["bounds"]
    assert (west, east) == (178.0, 182.0) and (south, north) == (-18.0, -16.0)
    p = ok("map_zoom_to_region", {"name": "tiny islet"})["bounds"]
    assert p[0] < 178.5 < p[2] and p[1] < -17.3 < p[3] and p[2] - p[0] < 1


def test_word_order_rule_and_not_found(snapshot):
    assert ok("map_zoom_to_region", {"name": "reef great"})["region"]["region_id"] == "WDPA:1"
    out = call("map_zoom_to_region", {"name": "nothing like this"})
    assert out["ok"] is False and out["error"]["code"] == "not_found"
    assert call("map_zoom_to_region", {"name": "reef", "dataset": "EBSA"})["error"]["code"] == "not_found"
    assert call("map_zoom_to_region", {"name": "x"})["error"]["code"] == "invalid_input"  # minLength 2


def test_not_built_without_a_snapshot(in_tmp_cwd):
    _clear()
    assert call("map_zoom_to_region", {"name": "reef"})["error"]["code"] == "not_built"


def test_region_bounds_reads_only_the_wanted_row(snapshot):
    assert da.region_bounds(6, "WDPA:2") == [145.0, -20.0, 147.0, -18.0]
    assert da.region_bounds(6, "NOPE:1") is None


# ------------------------------------------------------------------ chat rules

@pytest.mark.parametrize("message,region_id", [
    ("Zoom to the Great Barrier Reef", "WDPA:1"),
    ("show me the Glass Sponge Reef Closure", "WDPA:3"),
    ("go to Fiji Dateline Waters", "EBSA:1"),
])
def test_chat_zooms_to_a_named_region(snapshot, message, region_id):
    r = chat.answer(message)
    assert r["intent"] == "zoom_country" and r["tools"] == ["map_zoom_to_region"], r["reply"]
    assert r["commands"][-1]["action"] == "zoomTo" and "bounds" in r["commands"][-1]
    assert "showing only that region" in r["reply"]


def test_chat_country_zoom_is_unchanged_and_category_filter_still_works(snapshot):
    assert chat.answer("show me only protected areas")["intent"] == "filter_category"
    r = chat.answer("zoom to blorp")
    assert r["commands"] == [] and "could not find a country or a region" in r["reply"]


@pytest.mark.skipif(not (ROOT / "data" / "processed" / "releases").is_dir(), reason="no snapshots built")
def test_real_data_examples(monkeypatch):
    monkeypatch.chdir(ROOT)
    _clear()
    if da.release_weeks()["latest"] is None:
        pytest.skip("no snapshots built")
    try:
        assert chat.answer("zoom to Fiji")["commands"] == [{"action": "zoomTo", "country": "FJI"}, {"action": "selectCountry", "country": "FJI"}]
        gbr = chat.answer("Zoom to the Great Barrier Reef")
        assert gbr["tools"] == ["map_zoom_to_region"] and gbr["commands"][0]["filters"]["datasets"] == ["MPA"]
        phoenix = call("map_zoom_to_region", {"name": "Phoenix Islands"})["data"]["bounds"]
        assert phoenix[2] - phoenix[0] < 20  # a tight box, not the world
    finally:
        _clear()


# ------------------------------------------------------------------ properties

@settings(max_examples=150, deadline=None)
@given(st.floats(-179, 179), st.floats(-80, 79), st.floats(0.01, 30), st.floats(0.01, 10))
def test_bounds_contain_the_shape_and_are_valid(x, y, w, h):
    shape = Polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
    if x + w > 180:  # wrap the part beyond 180 to the west, as real data stores it
        shape = MultiPolygon([box(x, y, 180, y + h), box(-180, y, x + w - 360, y + h)])
    west, south, east, north = da.geometry_bounds(shape)
    assert west < east and south < north and -90 <= south and north <= 90
    assert east - west <= w + 1e-3 + 0.1  # never the whole world for a small shape
    assert validate_commands([{"action": "zoomTo", "bounds": [west, south, east, north]}]) == []


@settings(max_examples=150, deadline=None)
@given(st.lists(st.text(alphabet="abc reef-", max_size=12), min_size=1, max_size=8), st.text(alphabet="abc reef", max_size=8))
def test_match_names_is_the_first_rule_that_matches(names, query):
    import pandas as pd
    mask = match_names(pd.Series(names), query)
    assert len(mask) == len(names)
    if not any(ch.isalnum() for ch in query):
        assert not mask.any()


def test_designation_words_are_dropped_when_nothing_matches():
    # 6 Dec, grader trial 2: "zoom to Great Barrier Reef Marine Park" found nothing, the data says
    # "Great Barrier Reef". The full query still wins when it matches.
    import pandas as pd

    from backend.services.query_engine.region_tools import match_names

    names = pd.Series(["Great Barrier Reef", "Great Barrier Reef Coast", "Galapagos", "Tubbataha Reefs National Marine Park"])
    assert list(names[match_names(names, "Great Barrier Reef Marine Park")]) == ["Great Barrier Reef"]  # exact after dropping
    assert list(names[match_names(names, "Galapagos Marine Reserve")]) == ["Galapagos"]
    assert list(names[match_names(names, "national marine park")]) == ["Tubbataha Reefs National Marine Park"]
    assert not match_names(names, "Coral Triangle seascape").any()
