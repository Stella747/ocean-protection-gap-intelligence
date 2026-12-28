"""Tests for the rule-based chat (spec chat, task 1.3).

Validates: Requirements 1.1-1.8, 2.1-2.5, 3.1-3.6, 4.1-4.6, 5.1-5.3, 6.3, 6.6, 8.1 of spec chat.

Phrases are checked at two levels: the Rule_Interpreter picks the intended Intent,
and the full answer holds the rules every reply must keep (data week and "indicative"
on every figure reply, only valid map Commands). Tests that need data files skip
when the files are not present.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from unittest import mock

import pytest

from backend.services import chat
from backend.services.chat import rules
from backend.services.query_engine import data_access as da
from backend.services.query_engine.map_tools import validate_commands

ROOT = Path(__file__).resolve().parents[2]
STATS = ROOT / "data" / "processed" / "country_stats.json"
GAPS = ROOT / "data" / "processed" / "gaps" / "week3.parquet"
needs_stats = pytest.mark.skipif(not STATS.is_file(), reason="country_stats.json not built")
needs_gaps = pytest.mark.skipif(not GAPS.is_file(), reason="gap files not present (not in git)")


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


# Two or more phrases per Intent (no data needed: only the interpreter runs).
PHRASES = {
    "help": ["help", "what can you do"],
    "how_to": ["how do I filter by country?", "how do I draw an area"],
    "view_summary": ["summarize the current view", "give me an overview of the map"],
    "protection_trend": ["how has protection changed in Fiji since 2000", "protection over time in Australia"],
    "priority_countries": ["which high pressure countries have the least protection", "top 3 countries with low fishing pressure and the most uncovered important area"],
    "clear_filters": ["clear the filters", "reset everything"],
    "zoom_world": ["show the whole world", "zoom to the world"],
    "zoom_by": ["zoom in", "zoom out"],
    "pan": ["move north", "pan left"],
    "show_gaps": ["show gaps", "hide gaps"],
    "query_gaps": ["IMMA gaps in Australia over 90% unprotected", "list the largest gaps in Fiji"],
    "gap_summary": ["how many gaps are there in Fiji", "how many IMMA gaps"],
    "query_countries": ["Which countries are below 10% protected?", "countries more than 30% highly protected and under 50% protected"],
    "rank_countries": ["Which 5 countries are least protected?", "top 3 countries by highly protected"],
    "country_rank": ["Where does Fiji rank for protection among countries?", "How does Norway rank?"],
    "compare": ["Compare Fiji and Tonga", "Fiji versus Australia"],
    "list_regions": ["largest IMMA regions in Fiji", "list the biggest EBSA areas"],
    "filter_datasets": ["Show only EBSA and IMMA", "turn on WDPA"],
    "filter_category": ["show only protected areas", "filter to pressure"],
    "filter_name": ["search reef", "find regions named shelf"],
    "select_country": ["select Fiji", "focus on Tonga"],
    "zoom_country": ["Zoom to Australia", "show me Fiji"],
    "country_summary": ["How protected is Fiji?", "tell me about Tonga"],
    "category_summary": ["how much of the world is protected", "pressure overview"],
    "unknown": ["blah blah blah", "what is the weather"],
    # custom regions (26 Nov); the follow-ups need the region in the filter state (PHRASE_FILTERS)
    "define_region": ["The Pacific region covers the EEZs of Fiji, Papua New Guinea and the Solomon Islands",
                      "define a region called Coral Triangle with Indonesia, Philippines and Malaysia"],
    "region_summary": ["How protected is the Pacific region?", "tell me about the pacific region"],
    "show_region": ["zoom to the Pacific region", "show me the Pacific region"],
}
REGION_FILTERS = {"countries": ["FJI", "PNG", "SLB"], "country": "SLB", "regionName": "Pacific region"}
PHRASE_FILTERS = {"region_summary": REGION_FILTERS, "show_region": REGION_FILTERS}


@pytest.mark.parametrize("intent,message", [(i, m) for i, ms in PHRASES.items() for m in ms])
def test_interpreter_picks_intent(intent, message):
    assert rules.interpret(message, PHRASE_FILTERS.get(intent, {})).intent == intent


def test_every_intent_has_two_phrases():
    assert set(PHRASES) == set(rules.INTENT_ORDER)
    assert all(len(v) >= 2 for v in PHRASES.values())


def test_interpreter_uses_selection_and_names_it():
    got = rules.interpret("how protected is it", {"country": "FJI"})
    assert got.intent == "country_summary" and got.params["selection"] == "FJI"


def test_unreadable_percentage_is_not_answered_with_something_else():
    got = chat.answer("countries below 150% protected", {"country": "FJI"})
    assert got["intent"] == "unknown" and "not a percentage" in got["reply"]


# --------------------------------------------------------------- full answers

FIGURE_MESSAGES = [
    "How protected is Fiji?", "Compare Fiji and Tonga", "Which 3 countries are least protected?",
    "Which countries are below 10% protected?", "how much of the world is protected",
]
OTHER_MESSAGES = [m for ms in PHRASES.values() for m in ms] + ["tell me about Congo", "How protected is Fijii"]


def check_response(r: dict):
    assert set(r) == {"reply", "intent", "commands", "offer", "table", "week", "tools", "imma_derived"}
    assert isinstance(r["reply"], str) and r["reply"]
    assert validate_commands(r["commands"]) == []
    if r["offer"]:
        assert r["offer"]["label"] and validate_commands(r["offer"]["commands"]) == []
    if r["table"]:
        t = r["table"]
        assert t["caption"] and t["columns"] and t["total"] >= len(t["rows"])
        assert all(len(row) == len(t["columns"]) and all(isinstance(c, str) for c in row) for row in t["rows"])
    if r["week"] is not None:  # a reply with figures
        assert f"Week {r['week']}" in r["reply"] and "indicative" in r["reply"]


@needs_stats
@pytest.mark.parametrize("message", FIGURE_MESSAGES)
def test_figure_replies_state_week_and_indicative(message):
    r = chat.answer(message)
    check_response(r)
    assert r["week"] is not None and r["tools"]


@needs_stats
@pytest.mark.parametrize("message", OTHER_MESSAGES)
def test_every_phrase_gives_a_valid_response(message):
    check_response(chat.answer(message, {"country": "FJI", "datasets": ["WDPA"]}))


@needs_stats
def test_country_summary_figures_match_the_tool():
    from backend.services.query_engine import call
    d = call("country_summary", {"country": "FJI"})["data"]
    reply = chat.answer("How protected is Fiji?")["reply"]
    assert f"{d['pct_protected']:.1f}%" in reply and f"{d['unprotected_important_km2']:,.0f} km2" in reply


@needs_stats
def test_ambiguous_and_unknown_countries_ask():
    amb = chat.answer("tell me about Congo")["reply"]
    assert "COD" in amb and "COG" in amb and "?" in amb
    assert "Fiji (FJI)" in chat.answer("How protected is Fijii")["reply"]


@needs_stats
def test_ranking_table_limits():
    r = chat.answer("Which 30 countries are least protected?")
    assert len(r["table"]["rows"]) == 20 and r["table"]["total"] > 20
    assert len(chat.answer("Which countries are least protected?")["table"]["rows"]) == 5


@needs_stats
def test_conditions_are_restated_when_nothing_matches():
    r = chat.answer("Which countries are above 99% highly protected?")
    assert r["intent"] == "query_countries" and "above 99%" in r["reply"]


@needs_gaps
@needs_stats
def test_gap_query_offers_show_on_map():
    r = chat.answer("IMMA gaps in Australia over 90% unprotected")
    assert r["imma_derived"] and r["table"] and r["offer"]["label"] == "Show on map"
    assert {"action": "selectCountry", "country": "AUS"} in r["offer"]["commands"]
    assert r["commands"] == []  # offered, not run


@needs_stats
def test_pressure_category_says_not_available():
    # "not available" until scripts/build_pressure.py has filled the stats (30 Nov); then the levels.
    r = chat.answer("pressure overview")
    rated = any(c.get("pressure_level") for c in json.loads(STATS.read_text(encoding="utf-8"))["countries"].values())
    if not rated:
        assert "not available" in r["reply"] and r["week"] is None
    else:
        assert "Fishing pressure in" in r["reply"] and "Global Fishing Watch" in r["reply"] and r["week"] is not None


# --------------------------------------------------------------- filters and map

def test_dataset_filter_modes_use_current_filters():
    only = chat.answer("Show only EBSA and IMMA", {"datasets": ["WDPA"]})
    assert only["commands"] == [{"action": "setFilters", "filters": {"datasets": ["EBSA", "IMMA"]}}]
    # Since 26 Nov the map shows WDPA as two layers, MPA and OECM; "WDPA" means both.
    add = chat.answer("turn on EBSA", {"datasets": ["WDPA"]})
    assert add["commands"][0]["filters"]["datasets"] == ["MPA", "OECM", "EBSA"]
    rem = chat.answer("remove WDPA", {"datasets": ["WDPA", "IMMA"]})
    assert rem["commands"][0]["filters"]["datasets"] == ["IMMA"] and "Hiding MPA and OECM" in rem["reply"]


def test_dataset_without_data_is_said():
    with mock.patch.object(da, "release_weeks", return_value={"weeks": [], "latest": 3}):
        r = chat.answer("turn on KBA")
    assert "no data yet" in r["reply"] and "week 3" in r["reply"]


def test_clear_filters_resets_everything():
    f = chat.answer("clear the filters")["commands"][0]["filters"]
    assert f["datasets"] == [] and f["country"] is None and f["nameQuery"] == "" and f["gapsMode"] is False


def test_map_commands():
    assert chat.answer("zoom out")["commands"] == [{"action": "zoomBy", "delta": -1}]
    assert chat.answer("move north")["commands"] == [{"action": "panBy", "direction": "north"}]
    assert chat.answer("show the whole world")["commands"] == [{"action": "zoomTo", "bounds": [-180, -60, 180, 80]}]


@needs_stats
def test_country_commands():
    assert chat.answer("Zoom to Australia")["commands"] == [{"action": "zoomTo", "country": "AUS"}, {"action": "selectCountry", "country": "AUS"}]
    assert chat.answer("select Fiji")["commands"] == [{"action": "selectCountry", "country": "FJI"}]


def test_name_search_command_only_carries_the_name():
    assert chat.answer("search reef")["commands"] == [{"action": "setFilters", "filters": {"nameQuery": "reef"}}]


# --------------------------------------------------------------- not built, limits, filters

def test_stats_not_built_still_filters_and_says_so():
    with mock.patch.object(da, "load_country_stats", side_effect=da.DataNotBuilt("missing")):
        figures = chat.answer("How protected is Fiji?")
        filt = chat.answer("Show only EBSA")
    assert "cannot give figures" in figures["reply"] and figures["week"] is None
    assert filt["commands"] and "Showing EBSA only" in filt["reply"]


def test_unknown_and_help_replies():
    unknown = chat.answer("blah blah blah")["reply"]
    assert "did not understand" in unknown and unknown.count("\n- ") == 4
    assert "Zoom to" in chat.answer("help")["reply"]


def test_sanitise_filters():
    clean = chat.sanitise_filters({"datasets": ["WDPA"], "country": "fji", "nameQuery": 5, "gapsMode": "yes",
                                   "categories": "x", "junk": 1})
    assert clean == {"datasets": ["WDPA"], "country": "FJI"}
    assert chat.sanitise_filters("nope") == {} and chat.sanitise_filters(None) == {}


def test_replies_contain_no_file_paths():
    for m in OTHER_MESSAGES:
        assert not re.search(r"[A-Za-z]:\\|data/processed|\.parquet|\.json", chat.answer(m)["reply"])
