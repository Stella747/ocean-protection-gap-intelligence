"""Week 6 run: "Summarize the current view" got "I don't have access to what's displayed on your screen"
(trial 2) and the off-topic refusal (trial 3). The rules now answer from the filters the page sends and the
selected country. The model is never asked (it cannot see the screen)."""
from __future__ import annotations

import pytest

from backend.services import chat, guardrails
from backend.services.chat import rules

FILTERS = {"datasets": ["MPA", "OECM", "EBSA", "IMMA"], "country": "FRA", "gapsMode": True, "gapTypes": ["KBA"],
           "categories": [], "nameQuery": ""}

QUESTIONS = [
    "Summarize the current view and insights shown on screen",
    "Please summarize the current view and provide key insights about ocean protection in this map",
    "summarize the current view and the key insights from the report shown on screen",
    "give me an overview of the map",
    "describe what is displayed on the page",
]


@pytest.fixture(autouse=True)
def rules_only(monkeypatch):
    monkeypatch.setenv("CHAT_AGENT_ENABLED", "false")
    monkeypatch.setenv("OCEAN_LLM", "off")


@pytest.mark.parametrize("message", QUESTIONS)
def test_summary_of_the_view_is_understood_and_not_refused(message):
    assert rules.interpret(message, FILTERS).intent == "view_summary"
    assert guardrails.refusal_rule(message, FILTERS) is None


def test_the_summary_reflects_the_filters_and_the_selected_country():
    out = chat.answer("Summarize the current view", FILTERS)["reply"]
    assert "The map shows MPA, OECM, EBSA and IMMA." in out
    assert "Gaps mode is on for KBA" in out
    assert "France" in out and "of its EEZ is protected" in out  # the same figures as "How protected is France?"
    assert "indicative only" in out  # figures carry the week caveat


def test_without_a_country_it_says_what_to_do():
    out = chat.answer("give me an overview of the map", {"datasets": ["EBSA"], "nameQuery": "reef"})["reply"]
    assert "The map shows EBSA." in out and 'name search is "reef"' in out and "No country is selected" in out


@pytest.mark.parametrize("message,intent", [
    ("summary for Fiji", "country_summary"),
    ("How protected is Fiji?", "country_summary"),
    ("show only EBSA", "filter_datasets"),
    ("zoom to Fiji", "zoom_country"),
])
def test_other_questions_are_not_taken_over(message, intent):
    assert rules.interpret(message, FILTERS).intent == intent


def test_the_agent_is_skipped_for_the_summary(monkeypatch):
    from backend.services.chat import agent, agent_config

    cfg = dict(agent_config.load(), enabled=True)
    monkeypatch.setattr(agent_config, "load", lambda: cfg)
    monkeypatch.setattr(agent, "run", lambda *a, **k: pytest.fail("the model was asked to summarise a screen it cannot see"))
    out = chat.answer_with_engine("Summarize the current view", FILTERS, [], "t-view")
    assert out["engine"] == "rules" and out["fallback_reason"] == "view_summary"
