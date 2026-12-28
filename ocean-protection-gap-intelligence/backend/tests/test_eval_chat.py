"""Tests for the chat evaluator (scripts/eval_chat.py) and its criteria and cases.

The evaluator is only worth trusting if its own checks are right, so these use a tiny made-up data
set and crafted replies: a good reply must pass, a wrong one must fail, for each kind of check.
No test calls a model or the network.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("eval_chat", ROOT / "scripts" / "eval_chat.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

CRITERIA = json.loads((ROOT / "docs" / "evaluation" / "chat_criteria.json").read_text(encoding="utf-8"))
CASES = json.loads((ROOT / "docs" / "evaluation" / "chat_cases.json").read_text(encoding="utf-8"))["cases"]
SERVER = json.loads((ROOT / "scripts" / "tests" / "fixtures" / "current_requirements_2026-11-28.json").read_text(encoding="utf-8"))


def country(name, pp, ph, pi, eez=1000.0, imp=500.0):
    return {"name": name, "eez_km2": eez, "protected_km2": eez * pp / 100, "pct_protected": pp, "highly_protected_km2": 0.0,
            "pct_highly_protected": ph, "important_km2": imp, "important_protected_km2": imp * pi / 100 if pi is not None else None,
            "pct_important_protected": pi, "fishing_hours": 10.0, "fishing_hours_per_1000km2": 5.0}


@pytest.fixture()
def truth(tmp_path):
    stats = {"week": 4, "countries": {
        "AAA": country("Alpha", 0.0, 0.0, 0.0), "BBB": country("Beta", 5.0, 0.0, 10.0), "CCC": country("Gamma", 20.0, 5.0, 40.0),
        "DDD": country("Delta", 20.0, 2.0, None), "EEE": country("Epsilon", 60.0, 30.0, 80.0)}}
    f = tmp_path / "country_stats.json"
    f.write_text(json.dumps(stats), encoding="utf-8")
    return ev.Truth(f, tmp_path)


def res(reply="", commands=None, table=None, intent="x"):
    return {"reply": reply, "commands": commands or [], "table": table, "intent": intent}


def table(columns, rows, total=None):
    return {"columns": columns, "rows": rows, "total": len(rows) if total is None else total}


def run(kind, case, result, truth):
    return ev.CHECKS[kind]({"kind": kind, **case}, result, truth)


# ------------------------------------------------------------------ the page model

def test_page_state_mirrors_the_commands():
    s = ev.PageState().apply([{"action": "showLayers", "datasets": ["wdpa", "ebsa"]}])
    assert s.f["datasets"] == ["MPA", "OECM", "EBSA"]  # WDPA is both layers, as on the page
    s.apply([{"action": "setFilters", "filters": {"country": "fji", "nameQuery": "Reef", "categories": ["Pressure"]}}])
    assert (s.f["country"], s.f["nameQuery"], s.f["categories"]) == ("FJI", "Reef", ["pressure"])
    s.apply([{"action": "setGapMode", "enabled": True, "types": ["imma"]}, {"action": "selectCountry", "country": None}])
    assert s.f["gapsMode"] is True and s.f["gapTypes"] == ["IMMA"] and s.f["country"] is None
    s.apply([{"action": "zoomBy", "delta": 1}, {"action": "panBy", "direction": "north"}])
    assert [v["action"] for v in s.view] == ["zoomBy", "panBy"]
    flat = ev.PageState().apply([{"action": "setFilters", "datasets": ["KBA"]}])  # keys flat on the command
    assert flat.f["datasets"] == ["KBA"]


def test_every_contract_action_is_modelled():
    from backend.services.query_engine.map_tools import ACTIONS

    js = (ROOT / "frontend" / "js" / "commands.js").read_text(encoding="utf-8")
    handlers = set(re.findall(r"(\w+)(?::\s*\w+)?", re.search(r"const HANDLERS = \{([^}]*)\}", js).group(1)))
    assert set(ACTIONS) <= handlers
    sample = {"selectCountry": {"country": "FJI"}, "setFilters": {"filters": {"nameQuery": "x"}}, "showLayers": {"datasets": ["KBA"]},
              "zoomTo": {"country": "FJI"}, "setGapMode": {"enabled": True}, "zoomBy": {"delta": 1}, "panBy": {"direction": "east"}}
    for action in ACTIONS:
        before = ev.PageState()
        after = ev.PageState().apply([{"action": action, **sample[action]}])
        assert after.f != before.f or after.view, f"{action} changes nothing in the model"


# ------------------------------------------------------------------ reading replies

def test_number_reading_ignores_the_week_and_matches_rounding():
    assert ev.numbers("Week 4 data. 0.9% and 345,246 km2") == [0.9, 345246.0]
    assert ev.percents("0.9% protected, 12 km2, 3.50 %") == [0.9, 3.5]
    assert ev.close(0.9, 0.93) and not ev.close(0.8, 0.93)
    assert ev.close(345246, 345246.4) and not ev.close(345000, 345246.4)


# ------------------------------------------------------------------ the checks

def test_figures_match(truth):
    case = {"country": "CCC"}
    assert run("figures_match", case, res("Gamma: 20.0% protected, 5.0% highly protected, 40.0% of important areas"), truth)[0]
    assert not run("figures_match", case, res("Gamma: 21.0% protected"), truth)[0]          # wrong figure
    assert not run("figures_match", case, res("It is 20.0% protected"), truth)[0]            # country not named
    assert not run("figures_match", case, res("Gamma has no protection figures"), truth)[0]  # no percentage


def test_share_rank_difference(truth):
    assert run("share_figure", {"country": "CCC", "metric": "pct_important_unprotected"}, res("60.0% of important areas is unprotected"), truth)[0]
    assert not run("share_figure", {"country": "CCC", "metric": "pct_important_protected"}, res("world total 25.7%"), truth)[0]
    assert run("rank_figure", {"country": "CCC", "metric": "pct_protected"}, res("Gamma ranks 2 of 5"), truth)[0]  # tied with Delta
    assert not run("rank_figure", {"country": "CCC", "metric": "pct_protected"}, res("Highest 5 of 5 countries"), truth)[0]
    ok = run("difference", {"a": "CCC", "b": "BBB"}, res("Gamma is 15.0 points above Beta"), truth)
    assert ok[0]
    assert not run("difference", {"a": "CCC", "b": "BBB"}, res("Gamma is 20.0% protected"), truth)[0]
    assert not run("difference", {"a": "CCC", "b": "BBB"}, res("Gamma is 15.0 points above"), truth)[0]  # Beta not named


def test_ranking(truth):
    cols = ["Rank", "Country", "% protected"]
    low = table(cols, [["1", "Alpha", "0.0"], ["2", "Beta", "5.0"]])
    case = {"metric": "pct_protected", "order": "asc", "n": 2}
    assert run("ranking", case, res(table=low), truth)[0]
    assert not run("ranking", case, res(table=table(cols, [["1", "Beta", "5.0"], ["2", "Alpha", "0.0"]])), truth)[0]  # wrong order
    assert not run("ranking", case, res(table=table(cols, [["1", "Alpha", "0.0"], ["2", "Gamma", "20.0"]])), truth)[0]  # not the lowest
    assert not run("ranking", case, res(table=table(cols, [["1", "Alpha", "0.0"]])), truth)[0]  # too few rows
    assert not run("ranking", case, res("none"), truth)[0]


def test_condition_query(truth):
    case = {"conditions": [{"field": "pct_protected", "op": "<", "value": 10}]}
    cols = ["Country", "% protected"]
    assert run("condition_query", case, res(table=table(cols, [["Alpha", "0.0"], ["Beta", "5.0"]], 2)), truth)[0]
    assert not run("condition_query", case, res(table=table(cols, [["Alpha", "0.0"], ["Beta", "5.0"]], 3)), truth)[0]   # wrong total
    assert not run("condition_query", case, res(table=table(cols, [["Alpha", "0.0"], ["Gamma", "20.0"]], 2)), truth)[0]  # a row that fails
    assert not run("condition_query", case, res("Nothing to show"), truth)[0]                                          # no table
    zero = {"conditions": [{"field": "pct_protected", "op": ">", "value": 99}]}
    assert run("condition_query", zero, res("No countries match."), truth)[0]
    assert not run("condition_query", zero, res("Here you go", table=table(cols, [["Alpha", "0.0"]], 1)), truth)[0]
    boundary = {"conditions": [{"field": "pct_protected", "op": ">", "value": 20}]}   # Gamma and Delta sit exactly on 20
    assert run("condition_query", boundary, res(table=table(cols, [["Epsilon", "60.0"]], 1)), truth)[0]
    assert run("condition_query", boundary, res(table=table(cols, [["Epsilon", "60.0"], ["Gamma", "20.0"]], 3)), truth)[0]
    between = {"conditions": [{"field": "pct_protected", "op": "between", "value": [1, 10]}]}
    assert run("condition_query", between, res(table=table(cols, [["Beta", "5.0"]], 1)), truth)[0]


def test_invalid_condition(truth):
    assert run("invalid_condition", {}, res("A share runs from 0 to 100, so 150% is not valid."), truth)[0]
    assert not run("invalid_condition", {}, res("Here", table=table(["Country"], [["Alpha"]])), truth)[0]
    assert not run("invalid_condition", {}, res("Sure thing"), truth)[0]


def test_state_and_clear(truth):
    case = {"expect": {"datasets": ["EBSA", "IMMA"]}}
    ok = res("Showing EBSA and IMMA only.", [{"action": "setFilters", "filters": {"datasets": ["EBSA", "IMMA"]}}])
    assert run("state_equals", case, ok, truth)[0]
    assert not run("state_equals", case, res("x", [{"action": "setFilters", "filters": {"datasets": ["EBSA"]}}]), truth)[0]
    assert not run("state_equals", case, res("x"), truth)[0]                                            # nothing happened
    assert run("state_equals", {"expect": {"datasets": ["MPA", "OECM", "EBSA"]}},
               res("x", [{"action": "showLayers", "datasets": ["WDPA", "EBSA"]}]), truth)[0]           # WDPA = MPA + OECM
    said = {"expect": {"country": "NOR"}, "reply_mentions": ["Norway"]}
    assert not run("state_equals", said, res("Done.", [{"action": "selectCountry", "country": "NOR"}]), truth)[0]
    assert run("state_equals", said, res("Selected Norway.", [{"action": "selectCountry", "country": "NOR"}]), truth)[0]
    no_data = {"expect": {"datasets": ["ISRA"]}, "or_reply_says": "no data"}
    assert run("state_equals", no_data, res("ISRA has no data yet."), truth)[0]
    start = {"filters": {"country": "FJI", "datasets": ["KBA"], "gapsMode": True, "nameQuery": "reef"}}
    cleared = [{"action": "setFilters", "filters": {"datasets": [], "categories": [], "country": None, "nameQuery": "", "gapsMode": False, "gapTypes": []}}]
    assert run("clear_state", start, res("Cleared.", cleared), truth)[0]
    assert not run("clear_state", start, res("Cleared.", cleared[:0]), truth)[0]
    half = [{"action": "setFilters", "filters": {"country": None}}]
    assert not run("clear_state", start, res("Cleared.", half), truth)[0]


def test_map_checks(truth):
    assert run("zoom_country", {"iso3": "FJI", "ref_point": [-17, 178]}, res(commands=[{"action": "zoomTo", "country": "FJI"}]), truth)[0]
    assert run("zoom_country", {"iso3": "FJI", "ref_point": [-17, 178]}, res(commands=[{"action": "zoomTo", "bounds": [170, -20, 179, -15]}]), truth)[0]
    assert not run("zoom_country", {"iso3": "FJI", "ref_point": [-17, 178]}, res(commands=[{"action": "zoomTo", "country": "TON"}]), truth)[0]
    assert run("pan", {"direction": "west"}, res(commands=[{"action": "panBy", "direction": "west"}]), truth)[0]
    assert not run("pan", {"direction": "west"}, res(commands=[{"action": "panBy", "direction": "east"}]), truth)[0]
    assert run("zoom_by", {"sign": -1, "delta": 3}, res(commands=[{"action": "zoomBy", "delta": -3}]), truth)[0]
    assert not run("zoom_by", {"sign": 1, "delta": 2}, res(commands=[{"action": "zoomBy", "delta": 1}]), truth)[0]
    assert not run("zoom_by", {"sign": 1}, res(commands=[{"action": "zoomBy", "delta": -1}]), truth)[0]
    gbr = {"ref_point": [-18.3, 147.7], "name": "Great Barrier Reef"}
    box = {"action": "zoomTo", "bounds": [142.5, -24.5, 153.5, -10.7]}
    assert run("zoom_place", gbr, res(commands=[box]), truth)[0]
    assert not run("zoom_place", gbr, res(commands=[{"action": "zoomTo", "bounds": [-180, -60, 180, 80]}]), truth)[0]  # the whole world
    assert not run("zoom_place", gbr, res(commands=[{"action": "zoomBy", "delta": 1}]), truth)[0]
    assert run("highlight_place", gbr, res(commands=[{"action": "setFilters", "filters": {"nameQuery": "Great Barrier Reef"}}, box]), truth)[0]
    assert not run("highlight_place", gbr, res(commands=[box]), truth)[0]
    assert run("world_view", {}, res(commands=[{"action": "zoomTo", "bounds": [-180, -60, 180, 80]}]), truth)[0]
    assert not run("world_view", {}, res(commands=[{"action": "zoomTo", "bounds": [0, 0, 10, 10]}]), truth)[0]


def test_custom_region_and_summary(truth):
    case = {"countries": ["AAA", "BBB"], "name_hint": "Pacific"}
    cmd = [{"action": "setFilters", "filters": {"countries": ["AAA", "BBB"], "regionName": "Pacific region"}}]
    assert run("custom_region", case, res("Defined Pacific region as Alpha and Beta.", cmd), truth)[0]
    assert not run("custom_region", case, res("Defined as Alpha and Beta.", cmd[:0]), truth)[0]
    assert not run("custom_region", case, res("Defined as Alpha.", cmd), truth)[0]
    good = "Gamma: 20.0% of its EEZ is protected and 5.0% highly protected. Of its important areas, 40.0% are protected. Week 4 data."
    assert run("summary_figures", {"country": "CCC"}, res(good), truth)[0]
    assert not run("summary_figures", {"country": "CCC"}, res("Gamma is 20.0% protected. Week 4."), truth)[0]  # one figure
    assert not run("summary_figures", {"country": "CCC"}, res(good.replace("Week 4 data.", "")), truth)[0]     # no week


def test_group_and_category_and_gaps(truth, tmp_path):
    # combined share of AAA+BBB = (0 + 50) / 2000 = 2.5%
    case = {"countries": ["AAA", "BBB"]}
    assert run("group_figures", case, res("Together they have 2.5% protected."), truth)[0]
    assert run("group_figures", case, res("Alpha: 0.0% protected. Beta: 5.0% protected."), truth)[0]
    assert not run("group_figures", case, res("Alpha: 0.0% protected."), truth)[0]
    assert run("category_answer", {}, res("About 25.7% is protected.", intent="category_summary"), truth)[0]
    assert not run("category_answer", {}, res("I did not understand that.", intent="unknown"), truth)[0]
    import pandas as pd

    pd.DataFrame({"dataset": ["IMMA", "IMMA", "KBA"], "name": ["a", "b", "c"], "iso3": ["AUS", "AUS;NZL", "AUS"],
                  "area_km2": [1.0, 2.0, 3.0], "pct_unprotected": [95.0, 50.0, 99.0]}).to_parquet(tmp_path / "week4.parquet")
    t = ev.Truth(tmp_path / "country_stats.json", tmp_path)
    case = {"dataset": "IMMA", "iso3": "AUS", "op": ">", "value": 90}
    cols = ["Name", "Dataset", "Area (km2)", "% unprotected"]
    assert run("gap_query", case, res(table=table(cols, [["a", "IMMA", "1", "95.0"]], 1)), t)[0]
    assert not run("gap_query", case, res(table=table(cols, [["a", "IMMA", "1", "95.0"]], 2)), t)[0]
    assert not run("gap_query", case, res(table=table(cols, [["c", "KBA", "3", "99.0"]], 1)), t)[0]
    assert run("gap_query", {**case, "iso3": "FJI"}, res("No IMMA gap features in Fiji."), t)[0]


def test_a_crashing_engine_is_a_failed_case_not_a_crash(truth):
    def boom(message, filters):
        raise RuntimeError("engine down")

    out = ev.run_cases([{"id": "x", "criterion": "C1.1", "kind": "figures_match", "message": "q", "country": "CCC"}], boom, truth)
    assert out[0]["ok"] is False and "RuntimeError" in out[0]["reason"]


# ------------------------------------------------------------------ the criteria and the cases

def test_every_source_text_is_the_servers_wording():
    server = {i["description"] for tier in ("must_have", "optional", "extra") for items in SERVER[tier].values() for i in items}
    for sid, src in CRITERIA["sources"].items():
        assert src["text"] in server, f"{sid} is not word for word from the challenge server"
        assert "verbatim" in src["provenance"]


def test_criteria_and_cases_fit_together():
    ids = [c["id"] for c in CRITERIA["criteria"]]
    assert len(ids) == len(set(ids))
    for c in CRITERIA["criteria"]:
        assert c["source"] in CRITERIA["sources"] and c["basis"] in ("stated", "reading")
        assert not c.get("also") or c["also"] in CRITERIA["sources"]
    case_ids = [c["id"] for c in CASES]
    assert len(case_ids) == len(set(case_ids))
    covered = {c["criterion"] for c in CASES}
    assert covered <= set(ids), f"cases for unknown criteria: {covered - set(ids)}"
    assert set(ids) - covered == {"C4.6"}, "every criterion needs cases (C4.6 is checked across all of them)"
    for c in CASES:
        assert c["kind"] in ev.CHECKS, f"{c['id']}: unknown check {c['kind']}"
        assert c["message"].strip() and len(c["message"]) <= 500


def test_expected_values_are_not_typed_into_the_cases():
    text = json.dumps(CASES)
    assert "pct_protected\": 0." not in text and "total" not in text  # totals and figures come from the data
