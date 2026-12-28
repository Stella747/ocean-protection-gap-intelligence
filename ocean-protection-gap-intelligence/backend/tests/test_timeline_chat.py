"""Chat answers about protection over time (rules + the protection_timeline tool), 7 Dec.

A small timeline file is written to a temp path; country names resolve against the real
country_stats.json (Fiji, Australia).
"""
from __future__ import annotations

import json

import pytest

from backend.services import chat, timeline_stats as service
from backend.services.chat import rules
from backend.services.query_engine import registry

YEARS = [1950, 1960, 1970, 1980] + list(range(1990, 2027))


def _series(start, end):
    n = len(YEARS)
    return [round(start + (end - start) * i / (n - 1), 2) for i in range(n)]


def _record(start, end, eez=1000.0, undated=0.0):
    pct = _series(start, end)
    return {
        "eez_km2": eez, "important_km2": 100.0,
        "protected_km2": [round(p * eez / 100, 1) for p in pct], "pct_protected": pct,
        "unprotected_important_km2": [50.0] * len(YEARS), "pct_important_protected": [50.0] * len(YEARS),
        "undated_km2": undated, "protected_all_km2": 0.0, "important_protected_all_km2": 0.0,
    }


FILE = {
    "generated_at": "2026-12-07T00:00:00+00:00", "week": 4, "snapshot": "week4.parquet", "years": YEARS,
    "world": {"name": "All national waters (EEZs)", **_record(0.0, 10.0, eez=10000.0)},
    "countries": {"FJI": {"name": "Fiji", **_record(0.0, 1.0, undated=48.9)}, "AUS": {"name": "Australia", **_record(1.0, 52.0)}},
    "notes": ["x"],
}


@pytest.fixture
def built(tmp_path, monkeypatch):
    path = tmp_path / "timeline.json"
    path.write_text(json.dumps(FILE), encoding="utf-8")
    monkeypatch.setattr(service, "TIMELINE_PATH", path)
    return path


# ------------------------------------------------------------------ rules

@pytest.mark.parametrize("message, country, year, mode", [
    ("How has protection changed in Fiji since 2000?", "FJI", 2000, "since"),
    ("how did marine protection grow in Australia since 1990", "AUS", 1990, "since"),
    ("What is the protection trend for Fiji?", "FJI", None, "since"),
    ("how much of Australia was protected in 2010", None, None, None),  # no trend word: a plain question, not this intent
    ("Protection over time in Australia", "AUS", None, "since"),
    ("How has protection changed over time worldwide?", None, None, "since"),
    ("Fiji protection progress in 2010", "FJI", 2010, "at"),
])
def test_interpretation(message, country, year, mode):
    out = rules.interpret(message, {})
    if mode is None:
        assert out.intent != "protection_trend"
        return
    assert out.intent == "protection_trend"
    assert out.params["year"] == year and out.params["mode"] == mode
    assert (out.params["countries"] or [None])[0] == country


@pytest.mark.parametrize("message", [
    "Show unprotected KBAs in Fiji",
    "How protected is Fiji?",
    "zoom to Fiji",
    "Summarize the current view",
    "Which countries changed the filters",
    "countries with protection over 30%",
    "Help",
])
def test_other_questions_are_not_taken(message):
    assert rules.interpret(message, {}).intent != "protection_trend"


def test_the_intent_is_in_the_documented_order():
    assert "protection_trend" in rules.INTENT_ORDER
    assert rules.INTENT_ORDER.index("view_summary") < rules.INTENT_ORDER.index("protection_trend") < rules.INTENT_ORDER.index("clear_filters")


# ------------------------------------------------------------------ answers

def test_a_country_since_a_year(built):
    out = chat.answer("How has protection changed in Fiji since 2000?")
    text = out["reply"]
    assert out["intent"] == "protection_trend" and "protection_timeline" in out["tools"]
    assert text.startswith("Fiji:") and "by 2000" in text and "by 2026" in text
    assert "percentage points" in text
    assert "48.9" in text or "49 km2" in text.replace("\u00b2", "2")  # the undated area is reported, not dropped
    assert "designation years, not enforcement years" in text and "today's boundaries" in text
    assert "Week 4 data" in text  # figures carry the data week


def test_a_point_in_time(built):
    text = chat.answer("Fiji protection progress in 2010")["reply"]
    assert "by 2010, against" in text and "percentage points" not in text


def test_the_world_when_no_country_is_named(built):
    text = chat.answer("How has protection changed over time?")["reply"]
    assert text.startswith("All national waters (the high seas are not included)")
    assert "Name a country" in text


def test_the_selected_country_when_asked_about_this_one(built):
    out = chat.answer("How has protection in this country changed since 2000", {"country": "AUS"})
    assert out["reply"].startswith("Australia (the selected country)")


def test_a_year_before_the_timeline_says_so(built):
    text = chat.answer("How has protection changed in Australia since 1900?")["reply"]
    assert "1950 and earlier" in text and "starts in 1950" in text


def test_not_built_is_said_plainly(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "TIMELINE_PATH", tmp_path / "nope.json")
    text = chat.answer("How has protection changed in Fiji since 2000?")["reply"]
    assert "has not been built" in text and "%" not in text


def test_the_agent_is_skipped_for_this_intent():
    import inspect
    assert '"protection_trend"' in inspect.getsource(chat.answer_with_engine)


# ------------------------------------------------------------------ the tool

def test_tool_returns_only_protected_share_figures(built):
    out = registry.call("protection_timeline", {"country": "Fiji", "since_year": 2000})
    assert out["ok"], out
    d = out["data"]
    assert d["iso3"] == "FJI" and d["from_year"] == 2000 and d["to_year"] == 2026
    assert d["change_points"] == pytest.approx(d["to_pct"] - d["from_pct"], abs=0.01)
    assert "important_km2" not in d and out["flags"]["imma_derived"] is False


def test_tool_rejects_a_bad_year_and_reports_unknown_countries(built):
    assert not registry.call("protection_timeline", {"since_year": 1700})["ok"]
    bad = registry.call("protection_timeline", {"country": "Atlantis"})
    assert not bad["ok"] and bad["error"]["code"] in ("not_found", "invalid_input")
