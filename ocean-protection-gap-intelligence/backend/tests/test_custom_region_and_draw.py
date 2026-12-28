"""Custom region defined in chat and an area drawn on the map (26 Nov; the two "Map user-defined" optional
requirements of the 21 Nov list).

Covers: the chat rules and the map_define_region / group_summary tools, the filter-state keys
`countries` and `regionName` through sanitise_filters and the command validator, the drawn-area
geometry (backend/services/area_stats.py, synthetic shapes, property test), POST /area/stats on the
real data when built, and the frontend wiring (static; node is not installed).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import shapely
from fastapi import HTTPException
from hypothesis import given, settings, strategies as st
from shapely.geometry import box

from backend.services import area_stats, chat
from backend.services.chat import rules
from backend.services.query_engine import call
from backend.services.query_engine.map_tools import validate_command

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "frontend" / "js"
needs_stats = pytest.mark.skipif(not (ROOT / "data" / "processed" / "country_stats.json").is_file(), reason="stats not built")
needs_snapshot = pytest.mark.skipif(not (ROOT / "data" / "processed" / "releases" / "week4.parquet").is_file(), reason="snapshot not built")


@pytest.fixture(autouse=True)
def at_root(monkeypatch):
    monkeypatch.chdir(ROOT)


# ------------------------------------------------------------------ custom region in chat

@pytest.mark.parametrize("message,name", [
    ("The Pacific region covers the EEZs of Fiji, Papua New Guinea and the Solomon Islands", "Pacific region"),
    ("define a region called Coral Triangle with Indonesia, Philippines and Malaysia", "Coral Triangle"),
    ("My group includes Tonga and Samoa", "Group"),
    ("define Tonga and Samoa", "Custom region"),
])
def test_region_names(message, name):
    assert rules._region_name(message) == name


@needs_stats
def test_chat_defines_a_region_and_selects_its_countries():
    r = chat.answer("The Pacific region covers the EEZs of Fiji, Papua New Guinea and the Solomon Islands")
    assert r["intent"] == "define_region" and r["tools"] == ["map_define_region"]
    assert r["commands"] == [{"action": "setFilters", "filters": {"countries": ["FJI", "PNG", "SLB"], "country": "SLB",
                                                                  "regionName": "Pacific region"}}]
    assert "Defined Pacific region as Fiji, Papua New Guinea and Solomon Islands" in r["reply"]


@needs_stats
def test_follow_up_questions_use_the_region_sent_with_the_filters():
    f = {"countries": ["FJI", "PNG", "SLB"], "country": "SLB", "regionName": "Pacific region"}
    s = chat.answer("How protected is the Pacific region?", f)
    assert s["intent"] == "region_summary" and s["tools"] == ["group_summary"] and "3 countries" in s["reply"]
    assert "%" in s["reply"] and "Week" in s["reply"] and s["imma_derived"] is True
    z = chat.answer("zoom to the Pacific region", f)
    assert z["intent"] == "show_region" and z["commands"][0]["filters"]["countries"] == ["FJI", "PNG", "SLB"]
    # without the region in the filters, or with a named country, the old intents answer
    assert chat.answer("How protected is the Pacific region?")["intent"] != "region_summary"
    assert chat.answer("How protected is Fiji?", f)["intent"] == "country_summary"
    assert chat.answer("compare Fiji and Tonga")["intent"] == "compare"


@needs_stats
def test_group_summary_equals_the_report_totals():
    from backend.services.reports import builder
    out = call("group_summary", {"countries": ["FJI", "TON", "WSM"]})
    assert out["ok"] and out["data"]["totals"] == builder.build_report(["FJI", "TON", "WSM"], gaps=False)["totals"]
    assert call("group_summary", {"countries": ["FJI"]})["error"]["code"] == "invalid_input"


@needs_stats
def test_define_region_tool_errors():
    assert call("map_define_region", {"name": "X region", "countries": ["Fiji", "Fiji"]})["error"]["code"] == "invalid_input"
    assert call("map_define_region", {"name": "X region", "countries": ["Fiji", "Atlantisland"]})["error"]["code"] == "not_found"
    many = ["FJI", "TON", "WSM", "AUS", "NZL", "PNG", "SLB", "VUT", "KIR", "TUV", "NRU", "PLW", "FSM", "MHL",
            "COK", "NIU", "IDN", "PHL", "MYS", "JPN", "CHN", "KOR", "VNM", "THA", "KHM", "SGP"]
    assert call("map_define_region", {"name": "Too many", "countries": many})["ok"] is False


def test_command_and_filter_keys():
    ok = {"action": "setFilters", "filters": {"countries": ["FJI", "TON"], "regionName": "Pacific"}}
    assert validate_command(ok) == []
    assert validate_command({"action": "setFilters", "filters": {"countries": ["FJI", "nope"]}})
    assert validate_command({"action": "setFilters", "filters": {"regionName": "x" * 61}})
    clean = chat.sanitise_filters({"countries": ["fji", "TON", "bad!"], "regionName": "  Pacific  ", "junk": 1})
    assert clean == {"countries": ["FJI", "TON"], "regionName": "Pacific"}
    assert "regionName" not in chat.sanitise_filters({"regionName": "Pacific"})  # a name needs its countries


# ------------------------------------------------------------------ drawn area: geometry

def square(w, s, e, n):
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def test_parse_area_rules():
    g = area_stats.parse_area(square(0, 0, 1, 1))
    assert g.equals(box(0, 0, 1, 1))
    across = area_stats.parse_area(square(178, -18, 182, -16))  # moved back into -180..180, two parts
    assert across.geom_type == "MultiPolygon" and shapely.bounds(across).tolist() == [-180.0, -18.0, 180.0, -16.0]
    assert area_stats.km2(across) == pytest.approx(area_stats.km2(box(178, -18, 180, -16)) * 2, rel=1e-6)
    for bad in ({"type": "Point", "coordinates": [0, 0]}, square(0, 0, 0, 1), square(0, 95, 1, 96), "x",
                {"type": "Polygon", "coordinates": "nope"}, square(-60, -40, 60, 40)):
        with pytest.raises(area_stats.AreaError):
            area_stats.parse_area(bad)
    many = {"type": "Polygon", "coordinates": [[[i / 1000, (i % 2) / 1000] for i in range(600)] + [[0, 0]]]}
    with pytest.raises(area_stats.AreaError):
        area_stats.parse_area(many)


def test_measure_joins_each_kind_once():
    area = box(0, 0, 2, 2)
    regions = [("WDPA", "protected", box(0, 0, 1, 2), None), ("WDPA", "protected", box(0, 0, 1, 2), None),  # same twice
               ("MPATLAS", "protected", box(0.5, 0, 1.5, 2), "full"), ("EBSA", "important", box(0, 0, 2, 1), None),
               ("KBA", "important", box(5, 5, 6, 6), None)]  # outside: not counted
    r = area_stats.measure(area, regions)
    assert r["regions_by_dataset"] == {"EBSA": 1, "MPATLAS": 1, "WDPA": 2}
    # protected: WDPA 0..1 and MPAtlas 0.5..1.5 -> 0..1.5 of 2 = 75%; highly: the MPAtlas full zone = 50%
    assert r["pct_protected"] == pytest.approx(75, abs=0.1) and r["pct_highly_protected"] == pytest.approx(50, abs=0.1)
    assert r["pct_important"] == pytest.approx(50, abs=0.1) and r["pct_important_protected"] == pytest.approx(75, abs=0.1)
    empty = area_stats.measure(area, [])
    assert empty["pct_protected"] == 0 and empty["pct_important_protected"] is None


boxes = st.tuples(st.floats(-5, 5), st.floats(-5, 5), st.floats(0.1, 4), st.floats(0.1, 4)).map(
    lambda t: box(t[0], t[1], t[0] + t[2], t[1] + t[3]))


@settings(max_examples=150, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(["protected", "important", "other"]), boxes, st.sampled_from([None, "full", "light"])), max_size=8))
def test_measure_property_parts_never_exceed_their_wholes(items):
    area = box(-2, -2, 2, 2)
    r = area_stats.measure(area, [("X", kind, shape, level) for kind, shape, level in items])
    assert r["protected_km2"] <= r["area_km2"] + 0.1 and r["important_km2"] <= r["area_km2"] + 0.1
    assert r["highly_protected_km2"] <= r["protected_km2"] + 0.1
    assert r["important_protected_km2"] <= min(r["important_km2"], r["protected_km2"]) + 0.1
    for key in ("pct_protected", "pct_highly_protected", "pct_important", "pct_important_protected"):
        assert r[key] is None or 0 <= r[key] <= 100.01


@needs_snapshot
def test_route_on_real_data():
    from backend.api.routes import area as route
    hawaii = route.area_stats_for(square(-180, 18, -160, 30))
    assert hawaii["pct_highly_protected"] > 40 and hawaii["regions_by_dataset"].get("MPATLAS", 0) > 0
    assert hawaii["week"] >= 1 and hawaii["notes"] and set(hawaii) >= {"area_km2", "pct_protected", "pct_important_protected"}
    with pytest.raises(HTTPException) as e:
        route.area_stats_for(square(-60, -40, 60, 40))
    assert e.value.status_code == 422 and "too large" in e.value.detail
    assert route.area_stats_for(square(-40, 10, -30, 20))["regions_by_dataset"] == {}


# ------------------------------------------------------------------ frontend (static)

def code(name):
    return re.sub(r"//.*", "", (JS / name).read_text(encoding="utf-8"))


def test_frontend_wiring():
    state, cmds, draw, compare = (code(n) for n in ("state.js", "commands.js", "drawArea.js", "countryCompare.js"))
    assert 'regionName: "",' in state and "partial = { ...partial, regionName: \"\" }" in state
    assert 'key === "countries"' in cmds and 'key === "regionName"' in cmds
    assert "export function parseCorners" in draw and "export function toPolygon" in draw
    assert draw.count("fetch(") == 1 and "/area/stats" in draw and "innerHTML" not in draw
    assert 'label.htmlFor = "draw-corners"' in draw and 'setAttribute("aria-live", "polite")' in draw
    assert "map.doubleClickZoom.disable()" in draw and '"is-drawing"' in draw
    assert "filters.regionName" in compare
    css = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
    assert "#map.is-drawing .leaflet-interactive" in css
    app = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert app.count("initDrawArea();") == 1 and html.count('id="draw-panel"') == 1


# ------------------------------------------------------------------ fixes after the Tester run of 26 Nov

@needs_stats
def test_unknown_names_in_a_region_list_are_reported():
    r = chat.answer("The Pacific region covers Fiji, Narnia and Tonga")
    assert r["intent"] == "define_region" and "Narnia" in r["reply"]
    assert r["commands"][0]["filters"]["countries"] == ["FJI", "TON"]
    one = chat.answer("The Pacific region covers Fiji and Narnia")
    assert one["intent"] == "define_region" and one["commands"] == [] and "at least two countries" in one["reply"]
    for msg in ("The Caribbean group covers Trinidad and Tobago, Jamaica and Barbados",
                "The Caribbean group covers Saint Vincent and the Grenadines, Jamaica and Barbados"):
        tt = chat.answer(msg)
        assert "could not find" not in tt["reply"] and len(tt["commands"][0]["filters"]["countries"]) == 3, msg
    none = chat.answer("The fantasy region covers Narnia and Mordor")
    assert none["intent"] == "define_region" and none["commands"] == [] and "Narnia" in none["reply"]


def test_frontend_fixes():
    cmds, nv, draw = code("commands.js"), code("nationalView.js"), code("drawArea.js")
    assert 'new CustomEvent("refitselection")' in cmds and 'addEventListener("refitselection"' in nv
    assert "IMMA_CITATION" in draw and "body.imma_derived" in draw
