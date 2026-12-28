"""Chat answers from the story table: countries under one fishing-pressure tier (7 Dec)."""
from __future__ import annotations

import json

import pytest

from backend.services import chat, story_stats as service
from backend.services.chat import rules


def row(iso3, name, pct, uncovered, tier):
    return {"iso3": iso3, "name": name, "pct_protected": pct, "uncovered_important_km2": uncovered,
            "pct_important_uncovered": 80.0, "pressure_level": tier}


STORY = {
    "week": 4, "pressure_year": 2024,
    "priority": {
        "high": [row("AAA", "Alpha", 6.0, 900.0, "high"), row("BBB", "Beta", 1.0, 500.0, "high"), row("CCC", "Gamma", 20.0, 300.0, "high")],
        "medium": [], "low": [row("DDD", "Delta", 40.0, 700.0, "low")],
    },
    "quadrants": {"low_protection_below_pct": 10.0, "high_pressure_low_protection": [{"iso3": "AAA"}, {"iso3": "BBB"}]},
}


@pytest.fixture
def built(tmp_path, monkeypatch):
    path = tmp_path / "story.json"
    path.write_text(json.dumps(STORY), encoding="utf-8")
    monkeypatch.setattr(service, "STORY_PATH", path)
    return path


@pytest.mark.parametrize("message, tier, order", [
    ("Which high pressure countries have the least protection?", "high", "share"),
    ("which countries with high fishing pressure have the most uncovered important area", "high", "area"),
    ("top 3 low pressure countries with unprotected important areas", "low", "area"),
    ("where is fishing pressure high and protection lowest", "high", "share"),
])
def test_interpretation(message, tier, order):
    out = rules.interpret(message, {})
    assert out.intent == "priority_countries" and out.params["tier"] == tier and out.params["order"] == order


@pytest.mark.parametrize("message", [
    "How protected is Fiji?",
    "show fishing pressure",
    "Which countries have protection below 10%?",
    "countries with high pressure and protection below 10%",
    "high pressure gaps in Japan",
    "How has protection changed since 2000?",
    "Help",
])
def test_other_questions_are_not_taken(message):
    assert rules.interpret(message, {}).intent != "priority_countries"


def test_by_least_protection(built):
    out = chat.answer("Which high pressure countries have the least protection?")
    text = out["reply"]
    assert out["intent"] == "priority_countries"
    assert text.index("Beta") < text.index("Alpha") < text.index("Gamma")  # 1%, 6%, 20%
    assert "2 of the 3 high-pressure countries have under 10%" in text
    assert "AIS fishing hours for 2024 only" in text and "ranked in thirds" in text and "Week 4 data" in text


def test_by_uncovered_area_and_a_limit(built):
    text = chat.answer("top 2 high pressure countries with the most uncovered important area")["reply"]
    assert text.index("Alpha") < text.index("Beta") and "Gamma" not in text
    assert "the 2 with the largest important area" in text


def test_other_tiers_have_their_own_lists(built):
    text = chat.answer("which low pressure countries have the most unprotected important area")["reply"]
    assert "Delta" in text and "Alpha" not in text and "under 10%" not in text  # the 10% line is for high pressure only


def test_an_empty_tier_says_so(built):
    text = chat.answer("which medium pressure countries have the most uncovered important area")["reply"]
    assert "No medium-pressure countries" in text


def test_not_built_is_said_plainly(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "STORY_PATH", tmp_path / "nope.json")
    text = chat.answer("Which high pressure countries have the least protection?")["reply"]
    assert "have not been built" in text and "%" not in text


def test_the_agent_is_skipped_for_this_intent():
    import inspect
    assert '"priority_countries"' in inspect.getsource(chat.answer_with_engine)
