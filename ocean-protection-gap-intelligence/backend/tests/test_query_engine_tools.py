"""Tests for the Query_Engine Tools (knowledge-and-agent tasks 1.3 and 1.4).

Validates: Requirements 1.3, 1.5, 1.6, 1.7, 1.8, 1.10, 4.4 of spec knowledge-and-agent.

Parity tests compare each Tool with the existing route function or with a direct
read of the data file. Tests that need files which are not in git (gap and release
snapshots) skip when those files are absent. Nothing writes to the real data/.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from unittest import mock

import pytest
from hypothesis import given, settings, strategies as st

from backend.api.routes import country_stats as stats_route
from backend.api.routes import gaps as gaps_route
from backend.services import query_engine as qe
from backend.services.query_engine import data_access as da
from backend.services.query_engine import map_tools

ROOT = Path(__file__).resolve().parents[2]
STATS_FILE = ROOT / "data" / "processed" / "country_stats.json"
GAPS_FILE = ROOT / "data" / "processed" / "gaps" / "week3.parquet"
RELEASES = ROOT / "data" / "processed" / "releases"

needs_stats = pytest.mark.skipif(not STATS_FILE.is_file(), reason="country_stats.json not built")
needs_gaps = pytest.mark.skipif(not GAPS_FILE.is_file(), reason="gap files not present (not in git)")
needs_releases = pytest.mark.skipif(not (RELEASES / "week3.parquet").is_file(), reason="release snapshots not present (not in git)")


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def stats_data() -> dict:
    return json.loads(STATS_FILE.read_text(encoding="utf-8"))


def ok(name: str, args: dict | None = None) -> dict:
    out = qe.call(name, args or {})
    assert out["ok"], out["error"]
    return out


# ------------------------------------------------------------------ registry

def test_all_expected_tools_are_registered_with_the_right_kind():
    expected = {
        "country_summary": "data", "compare_countries": "data", "filter_countries": "data", "rank_countries": "data",
        "category_summary": "data", "country_rank": "data", "gap_summary": "data", "filter_gaps": "data", "list_regions": "data",
        "map_select_country": "map", "map_zoom_to": "map", "map_zoom_by": "map", "map_pan": "map",
        "map_set_filters": "map", "map_set_gap_mode": "map", "map_clear": "map",
        "map_zoom_to_region": "map",  # 26 Nov, week 4 optional "zoom to a specific MPA or seascape"
        "map_define_region": "map", "group_summary": "data",  # 26 Nov, custom region defined in chat
        "protection_timeline": "data",  # 7 Dec, protection by designation year
    }
    assert {s["name"]: s["kind"] for s in qe.specs()} == expected
    json.dumps(qe.specs())  # every schema is JSON serialisable


# ------------------------------------------------------------------ country_summary parity

@needs_stats
@pytest.mark.parametrize("iso3", ["FJI", "AUS", "FRA"])
def test_country_summary_equals_the_stats_route(iso3):
    route = stats_route.get_country_stats(iso3)
    data = ok("country_summary", {"country": iso3})["data"]
    for key in ("name", "eez_km2", "protected_km2", "pct_protected", "highly_protected_km2", "pct_highly_protected",
                "important_km2", "important_protected_km2", "pct_important_protected", "pressure_level"):
        assert data[key] == route[key], key
    assert data["datasets"] == route["datasets"]
    assert data["week"] == route["week"]
    assert data["unprotected_important_km2"] == pytest.approx(route["important_km2"] - route["important_protected_km2"], abs=0.05)


@needs_stats
def test_unprotected_important_area_is_the_difference_in_the_stats_file():
    # Derived from the file, so it holds for every build. (Week 3: Fiji 327,244 and Australia
    # 1,241,231 km2; week 4, with KBA: 345,246 and 1,243,702 km2.)
    countries = stats_data()["countries"]
    for iso3 in ("FJI", "AUS"):
        c = countries[iso3]
        got = ok("country_summary", {"country": iso3})["data"]["unprotected_important_km2"]
        assert round(got) == round(c["important_km2"] - c["important_protected_km2"])


@needs_stats
def test_country_accepts_names_and_lowercase_codes():
    for text in ("Fiji", "fiji", "fji", "FJI", "  Fiji "):
        assert ok("country_summary", {"country": text})["data"]["iso3"] == "FJI"
    assert ok("country_summary", {"country": "United States"})["data"]["iso3"] == "USA"


@needs_stats
def test_ambiguous_unknown_and_territory_inputs():
    amb = qe.call("country_summary", {"country": "Congo"})
    assert amb["error"]["code"] == "ambiguous" and len(amb["error"]["candidates"]) >= 2
    assert all(set(c) == {"iso3", "name"} for c in amb["error"]["candidates"])
    nf = qe.call("country_summary", {"country": "Fijii"})
    assert nf["error"]["code"] == "not_found" and any(c["iso3"] == "FJI" for c in nf["error"]["candidates"])
    zz = qe.call("country_summary", {"country": "Zzzzland"})
    assert zz["error"]["code"] == "not_found"
    nc = ok("country_summary", {"country": "New Caledonia"})["data"]
    assert nc["iso3"] == "FRA" and nc["territory"]["iso3"] == "NCL" and "territory of France" in nc["note"]


@needs_stats
def test_pressure_is_reported_as_not_available_never_zero():
    # Before scripts/build_pressure.py: "not available", never a made-up 0. After it (30 Nov,
    # Global Fishing Watch): a level from the fixed list, with the figures behind it.
    data = ok("country_summary", {"country": "FJI"})["data"]
    cat = ok("category_summary", {"category": "pressure"})["data"]
    if data["pressure_level"] is None:
        assert "5 December 2026" in data["pressure_note"]
        assert cat["available"] is False and "note" in cat
    else:
        assert data["pressure_level"] in ("low", "medium", "high") and "pressure_note" not in data
        assert data["fishing_hours_per_1000km2"] >= 0 and data["pressure_year"]
        assert cat["available"] is True and sum(cat["by_level"].values()) == cat["countries_rated"]
        assert "Global Fishing Watch" in cat["note"]


# ------------------------------------------------------------------ filter / rank / compare

@needs_stats
def test_filter_countries_total_equals_a_direct_count():
    countries = stats_data()["countries"].values()
    expected = sum(1 for c in countries if c["pct_protected"] < 10)
    out = ok("filter_countries", {"conditions": [{"field": "pct_protected", "op": "<", "value": 10}], "limit": 5})["data"]
    assert out["total"] == expected and out["returned"] == 5 and len(out["rows"]) == 5
    values = [r["pct_protected"] for r in out["rows"]]
    assert values == sorted(values) and all(v < 10 for v in values)  # lowest first for "<"


@needs_stats
def test_filter_with_null_metric_excludes_and_counts_nulls():
    countries = stats_data()["countries"].values()
    nulls = sum(1 for c in countries if c["pct_important_protected"] is None)
    assert nulls > 0
    out = ok("filter_countries", {"conditions": [{"field": "pct_important_protected", "op": "<", "value": 100}]})["data"]
    assert out["excluded_null"] == nulls and all(r["pct_important_protected"] is not None for r in out["rows"])


@needs_stats
def test_rank_countries_top_5_equals_a_sort_of_the_stats_route():
    listing = stats_route.list_country_stats()["countries"]
    expected = sorted(listing, key=lambda r: (-r["pct_protected"], r["iso3"]))[:5]
    out = ok("rank_countries", {"metric": "pct_protected", "order": "desc", "limit": 5})["data"]
    assert [r["iso3"] for r in out["rows"]] == [r["iso3"] for r in expected]
    assert [r["rank"] for r in out["rows"]] == [1, 2, 3, 4, 5] and out["total"] == len(listing)


@needs_stats
def test_rank_counts_the_countries_without_a_figure():
    out = ok("rank_countries", {"metric": "pct_important_protected", "order": "asc", "limit": 3})["data"]
    nulls = sum(1 for c in stats_data()["countries"].values() if c["pct_important_protected"] is None)
    assert out["excluded_null"] == nulls and out["total"] + nulls == 153


@needs_stats
def test_compare_countries():
    out = ok("compare_countries", {"countries": ["Fiji", "AUS", "France"]})["data"]
    assert [c["iso3"] for c in out["countries"]] == ["FJI", "AUS", "FRA"]
    diff = {d["metric"]: d for d in out["differences"]}
    s = stats_data()["countries"]
    assert diff["pct_protected"]["gap_points"] == pytest.approx(
        max(s[c]["pct_protected"] for c in ("FJI", "AUS", "FRA")) - min(s[c]["pct_protected"] for c in ("FJI", "AUS", "FRA")), abs=0.01)
    for bad in (["Fiji"], ["Fiji", "Fiji"], ["Fiji", "Congo"]):
        assert not qe.call("compare_countries", {"countries": bad})["ok"]
    assert qe.call("compare_countries", {"countries": ["Fiji", "Congo"]})["error"]["code"] == "ambiguous"


@needs_stats
def test_category_summary_totals():
    countries = stats_data()["countries"].values()
    a = ok("category_summary", {"category": "already_protected"})["data"]
    assert a["total_eez_km2"] == pytest.approx(sum(c["eez_km2"] for c in countries), abs=0.5)
    s = ok("category_summary", {"category": "should_be_protected"})
    assert s["data"]["unprotected_important_km2"] == pytest.approx(
        s["data"]["important_km2"] - s["data"]["important_protected_km2"], abs=0.5)
    assert s["flags"]["imma_derived"] is True and ok("category_summary", {"category": "already_protected"})["flags"]["imma_derived"] is False


@pytest.mark.parametrize("name, args", [
    ("filter_countries", {"conditions": []}),
    ("filter_countries", {"conditions": [{"field": "pct_protected", "op": "<", "value": 150}]}),
    ("filter_countries", {"conditions": [{"field": "pct_protected", "op": "between", "value": 5}]}),
    ("filter_countries", {"conditions": [{"field": "gap_km2", "op": "<", "value": 5}]}),
    ("filter_countries", {"conditions": [{"field": "pct_protected", "op": "<", "value": 5}] * 5}),
    ("filter_countries", {"conditions": [{"field": "pct_protected", "op": "<", "value": 5}], "limit": 21}),
    ("rank_countries", {"metric": "population"}), ("rank_countries", {}),
    ("country_summary", {}), ("country_summary", {"country": 5}),
    ("compare_countries", {"countries": "Fiji"}),
])
def test_invalid_inputs_are_rejected(name, args):
    out = qe.call(name, args)
    assert out["ok"] is False and out["error"]["code"] == "invalid_input"


def test_not_built_stats_gives_a_clear_error_without_a_path(in_tmp_cwd):
    for fn in (da.load_country_stats,):
        fn.cache_clear()
    try:
        for name, args in [("country_summary", {"country": "FJI"}), ("rank_countries", {"metric": "pct_protected"}),
                           ("category_summary", {"category": "already_protected"})]:
            out = qe.call(name, args)
            assert out["error"]["code"] == "not_built"
            assert out["error"]["message"] == "Country statistics have not been built yet."
        # map tools still work by name once stats are missing (names come from the EEZ file, absent here too)
        assert qe.call("map_zoom_by", {"delta": 1})["ok"]
    finally:
        da.load_country_stats.cache_clear()


@needs_stats
def test_results_carry_source_and_flags():
    out = ok("rank_countries", {"metric": "pct_protected"})
    assert out["source"]["file"] == "data/processed/country_stats.json" and out["source"]["week"] == stats_data()["week"]
    assert out["flags"] == {"imma_derived": False}
    assert ok("rank_countries", {"metric": "unprotected_important_km2"})["flags"] == {"imma_derived": True}
    assert ok("country_summary", {"country": "FJI"})["flags"] == {"imma_derived": True}


# ------------------------------------------------------------------ property tests (generated stats)

_value = st.one_of(st.none(), st.floats(min_value=0, max_value=100, allow_nan=False).map(lambda v: round(v, 2)))


@st.composite
def fake_stats(draw):
    n = draw(st.integers(min_value=1, max_value=25))
    countries = {}
    for i in range(n):
        iso = "".join(chr(65 + (i * k) % 26) for k in (1, 3, 7)) + ""
        iso = f"{chr(65 + i // 26)}{chr(65 + i % 26)}Z"
        imp = draw(st.one_of(st.none(), st.floats(min_value=0, max_value=1e6).map(lambda v: round(v, 1))))
        countries[iso] = {
            "name": f"Country {i}", "eez_km2": 1000.0, "protected_km2": 10.0,
            "pct_protected": draw(_value), "pct_highly_protected": draw(_value),
            "pct_important_protected": draw(_value), "important_km2": imp,
            "important_protected_km2": None if imp is None else round(imp / 2, 1),
            "highly_protected_km2": 0.0, "pressure_level": None, "datasets": {},
        }
    return {"week": 3, "generated_at": "t", "countries": countries}


_METRICS = ["pct_protected", "pct_highly_protected", "pct_important_protected", "pct_important_unprotected"]
_OPS = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "=": lambda a, b: a == b}


def _value_of(entry, metric):
    if metric == "pct_important_unprotected":
        p = entry["pct_important_protected"]
        return None if p is None else round(100 - p, 2)
    return entry[metric]


# Feature: query-engine, Property: rank is sorted, complete and counts missing values
@settings(max_examples=100, deadline=None)
@given(fake_stats(), st.sampled_from(_METRICS), st.sampled_from(["asc", "desc"]), st.integers(1, 20))
def test_rank_is_sorted_and_accounts_for_every_country(stats, metric, order, limit):
    with mock.patch.object(da, "load_country_stats", return_value=stats):
        out = qe.call("rank_countries", {"metric": metric, "order": order, "limit": limit})
    assert out["ok"]
    d = out["data"]
    known = [(_value_of(e, metric), iso) for iso, e in stats["countries"].items() if _value_of(e, metric) is not None]
    assert d["total"] == len(known) and d["excluded_null"] == len(stats["countries"]) - len(known)
    values = [r["value"] for r in d["rows"]]
    assert values == sorted(values, reverse=(order == "desc"))
    assert [r["rank"] for r in d["rows"]] == list(range(1, len(d["rows"]) + 1)) and len(d["rows"]) == min(limit, len(known))
    assert values == sorted((v for v, _ in known), reverse=(order == "desc"))[: len(values)]


# Feature: query-engine, Property: filter returns exactly the countries that meet every condition
@settings(max_examples=100, deadline=None)
@given(fake_stats(),
       st.lists(st.fixed_dictionaries({"field": st.sampled_from(_METRICS), "op": st.sampled_from(list(_OPS)),
                                       "value": st.floats(min_value=0, max_value=100, allow_nan=False).map(lambda v: round(v, 1))}),
                min_size=1, max_size=4))
def test_filter_matches_a_brute_force_check(stats, conditions):
    with mock.patch.object(da, "load_country_stats", return_value=stats):
        out = qe.call("filter_countries", {"conditions": conditions, "limit": 20})
    assert out["ok"]
    expected, excluded = [], 0
    for iso, e in stats["countries"].items():
        vals = [_value_of(e, c["field"]) for c in conditions]
        if any(v is None for v in vals):
            excluded += 1
        elif all(_OPS[c["op"]](v, c["value"]) for v, c in zip(vals, conditions)):
            expected.append(iso)
    d = out["data"]
    assert d["total"] == len(expected) and d["excluded_null"] == excluded
    assert {r["iso3"] for r in d["rows"]} <= set(expected) and len(d["rows"]) == min(20, len(expected))
    for r in d["rows"]:
        assert all(_OPS[c["op"]](r[c["field"]], c["value"]) for c in conditions)


# ------------------------------------------------------------------ gap tools

@needs_gaps
@needs_stats
def test_filter_gaps_equals_the_gaps_route():
    route = gaps_route.get_gaps(types="IMMA", iso3="AUS", week=None, limit=5000)
    expected = [f["properties"] for f in route["features"] if f["properties"]["pct_unprotected"] > 90]
    out = ok("filter_gaps", {"country": "Australia", "datasets": ["IMMA"],
                              "conditions": [{"field": "pct_unprotected", "op": ">", "value": 90}], "limit": 20})["data"]
    assert out["total"] == len(expected)
    assert {r["region_id"] for r in out["rows"]} <= {p["region_id"] for p in expected}
    km2 = [r["gap_km2"] for r in out["rows"]]
    assert km2 == sorted(km2, reverse=True)
    assert out["offer_commands"][0] == {"action": "selectCountry", "country": "AUS"}
    assert map_tools.validate_commands(out["offer_commands"]) == []


@needs_gaps
@needs_stats
def test_gap_summary_equals_the_gaps_route_totals():
    route = gaps_route.get_gaps(types=None, iso3="AUS", week=None, limit=5000)
    out = ok("gap_summary", {"country": "AUS"})
    assert out["data"]["gap_features"] == route["matched"]
    for ds, s in route["summary"].items():
        assert out["data"]["by_dataset"][ds]["gap_features"] == s["gap_features"]
        assert out["data"]["by_dataset"][ds]["gap_km2"] == pytest.approx(s["gap_km2"], abs=0.2)
    assert out["flags"] == {"imma_derived": True} and out["source"]["week"] == da.newest_gap_week()


@needs_gaps
def test_gap_tools_work_without_stats_and_return_no_geometry(in_tmp_cwd):
    gaps_dir = in_tmp_cwd / "data" / "processed" / "gaps"
    gaps_dir.mkdir(parents=True)
    import shutil
    shutil.copyfile(GAPS_FILE, gaps_dir / "week3.parquet")
    da.load_gaps.cache_clear(); da.load_country_stats.cache_clear()
    try:
        out = ok("filter_gaps", {"limit": 3})
        text = json.dumps(out)
        assert "geometry" not in text and "coordinates" not in text
        assert len(out["data"]["rows"]) == 3
    finally:
        da.load_gaps.cache_clear()


def test_gap_tools_not_built_message(in_tmp_cwd):
    da.load_gaps.cache_clear()
    for name in ("gap_summary", "filter_gaps"):
        out = qe.call(name, {})
        assert out["error"] == {"code": "not_built", "message": "Gap data has not been built yet."}
    out = qe.call("list_regions", {"dataset": "WDPA"})
    assert out["error"]["code"] == "not_built" and out["error"]["message"] == "Region snapshots have not been built yet."


@needs_releases
@needs_stats
def test_list_regions_imma_in_australia():
    out = ok("list_regions", {"dataset": "IMMA", "country": "AUS", "limit": 5})
    rows = out["data"]["rows"]
    assert out["flags"] == {"imma_derived": True} and out["data"]["dataset_in_latest_snapshot"] is True
    assert 0 < len(rows) <= 5 and all(r["dataset"] == "IMMA" and "AUS" in (r["iso3"] or "") for r in rows)
    areas = [r["area_km2"] for r in rows]
    assert areas == sorted(areas, reverse=True)
    assert set(rows[0]) == {"region_id", "name", "dataset", "region_type", "iso3", "area_km2"}
    # A dataset is "in the latest snapshot" exactly when the snapshot has rows for it: KBA arrived in
    # week 4, ISRA (week 5) has no data yet. Read from the file, so the test holds for every build.
    latest = da.release_weeks()["latest"]
    present = set(da.load_release_attributes(latest)["dataset"].unique())
    for dataset in ("KBA", "ISRA"):
        got = ok("list_regions", {"dataset": dataset})["data"]
        assert got["dataset_in_latest_snapshot"] is (dataset in present)
        assert (got["total"] > 0) is (dataset in present)


@needs_gaps
@needs_stats
def test_invalid_gap_inputs():
    for args in ({"conditions": [{"field": "pct_unprotected", "op": ">", "value": 150}]},
                 {"datasets": ["WDPA"]}, {"limit": 0}, {"conditions": [{"field": "name", "op": "=", "value": 1}]}):
        assert qe.call("filter_gaps", args)["error"]["code"] == "invalid_input"


# ------------------------------------------------------------------ map tools

@needs_stats
def test_map_tools_return_commands_the_browser_accepts():
    cases = [
        ("map_select_country", {"country": "Fiji"}, [{"action": "selectCountry", "country": "FJI"}]),
        ("map_zoom_to", {"country": "Australia"}, [{"action": "zoomTo", "country": "AUS"}, {"action": "selectCountry", "country": "AUS"}]),
        ("map_zoom_to", {"bounds": [-10.0, 40.0, 5.0, 52.0]}, [{"action": "zoomTo", "bounds": [-10.0, 40.0, 5.0, 52.0]}]),
        ("map_zoom_by", {"delta": 1}, [{"action": "zoomBy", "delta": 1}]),
        ("map_zoom_by", {"delta": -3}, [{"action": "zoomBy", "delta": -3}]),
        ("map_pan", {"direction": "north"}, [{"action": "panBy", "direction": "north"}]),
        ("map_set_filters", {"datasets": ["EBSA", "WDPA"], "categories": ["important_area"], "country": "France", "name_query": " reef "},
         [{"action": "setFilters", "filters": {"datasets": ["EBSA", "WDPA"], "categories": ["important_area"], "country": "FRA", "nameQuery": "reef"}}]),
        ("map_set_filters", {"country": ""}, [{"action": "setFilters", "filters": {"country": None}}]),
        ("map_set_gap_mode", {"enabled": True, "types": ["IMMA"]}, [{"action": "setGapMode", "enabled": True, "types": ["IMMA"]}]),
        ("map_set_gap_mode", {"enabled": False}, [{"action": "setGapMode", "enabled": False}]),
    ]
    for name, args, commands in cases:
        out = ok(name, args)
        assert out["data"]["commands"] == commands, name
        assert map_tools.validate_commands(out["data"]["commands"]) == []
        assert out["flags"] == {"imma_derived": False} and out["source"] is None
    cleared = ok("map_clear")["data"]["commands"]
    assert map_tools.validate_commands(cleared) == [] and cleared[0]["filters"]["gapsMode"] is False


@needs_stats
@pytest.mark.parametrize("name, args", [
    ("map_zoom_to", {}), ("map_zoom_to", {"country": "Fiji", "bounds": [0, 0, 1, 1]}),
    ("map_zoom_to", {"bounds": [10, 0, 5, 1]}), ("map_zoom_to", {"bounds": [0, 0, 1]}), ("map_zoom_to", {"bounds": [0, -95, 1, 1]}),
    ("map_zoom_by", {"delta": 0}), ("map_zoom_by", {"delta": 5}), ("map_zoom_by", {"delta": 1.5}), ("map_zoom_by", {}),
    ("map_pan", {"direction": "up"}), ("map_pan", {"direction": "North"}),
    ("map_set_filters", {}), ("map_set_filters", {"datasets": ["XYZ"]}), ("map_set_filters", {"datasets": ["ebsa"]}),
    ("map_set_filters", {"categories": ["pressured"]}),
    ("map_set_gap_mode", {}), ("map_set_gap_mode", {"enabled": "yes"}), ("map_select_country", {"country": None}),
    ("map_select_country", {"country": "Atlantis"}),
])
def test_bad_map_inputs_never_become_commands(name, args):
    out = qe.call(name, args)
    assert out["ok"] is False and out["error"]["code"] in ("invalid_input", "not_found")
    assert out["data"] is None


def test_map_country_ambiguity_is_reported():
    out = qe.call("map_select_country", {"country": "Congo"})
    assert out["error"]["code"] == "ambiguous" and len(out["error"]["candidates"]) >= 2


# Python rules mirror frontend/js/commands.js
def test_validator_mirrors_commands_js():
    js = (ROOT / "frontend" / "js" / "commands.js").read_text(encoding="utf-8")
    handlers = re.search(r"const HANDLERS = \{([^}]*)\}", js).group(1)
    names = [part.split(":")[0].strip() for part in handlers.split(",") if part.strip()]
    assert tuple(names) == map_tools.ACTIONS
    assert re.search(r"PAN_DIRECTIONS = \{ north: .*south: .*east: .*west:", js)
    assert "Math.abs(delta) > 3" in js and "delta === 0" in js and "Number.isInteger(delta)" in js
    assert "s >= -90 && n <= 90" in js and "w < e && s < n" in js
    assert r"/^[A-Za-z]{3}$/" in js
    for cmd, bad in [({"action": "zoomBy", "delta": 4}, True), ({"action": "zoomBy", "delta": 3}, False),
                     ({"action": "panBy", "direction": " West "}, False), ({"action": "panBy", "direction": "up"}, True),
                     ({"action": "zoomTo", "bounds": [0, 0, 1, 1]}, False), ({"action": "zoomTo", "bounds": [0, 0, 0, 1]}, True),
                     ({"action": "selectCountry", "country": None}, False), ({"action": "selectCountry", "country": "FI"}, True),
                     ({"action": "nope"}, True), ({"action": "setGapMode", "enabled": 1}, True), ({"action": "setFilters", "filters": {}}, True),
                     ({"action": "setFilters", "filters": {"gapsMode": True}}, False), ({"action": "showLayers", "datasets": ["WDPA"]}, False)]:
        assert bool(map_tools.validate_command(cmd)) is bad, cmd


# ------------------------------------------------------------------ no leaks

@needs_stats
def test_no_tool_output_contains_a_server_path_or_geometry():
    calls = [("country_summary", {"country": "FJI"}), ("rank_countries", {"metric": "pct_protected"}),
             ("category_summary", {"category": "should_be_protected"}), ("map_clear", {})]
    for name, args in calls:
        text = json.dumps(qe.call(name, args))
        assert not re.search(r"[A-Za-z]:[\\/]", text) and "geometry" not in text and "coordinates" not in text
