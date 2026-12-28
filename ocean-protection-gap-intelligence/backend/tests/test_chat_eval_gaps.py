"""Chat rules fixed after the first run of the chat evaluator (scripts/eval_chat.py, 2 Dec).

The evaluator found 14 failing questions. These tests use DIFFERENT wording from the evaluator's
own questions, so the fixes are checked as rules and not as answers to those exact sentences, and
they check that neighbouring phrases keep the behaviour they had. Routing tests need no data
beyond the committed EEZ file; the end-to-end ones skip when country_stats.json is missing.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.services import chat
from backend.services.chat import rules

STATS = Path(__file__).resolve().parents[2] / "data" / "processed" / "country_stats.json"
needs_stats = pytest.mark.skipif(not STATS.exists(), reason="country_stats.json is not built")


def intent(message, filters=None):
    return rules.interpret(message, filters or {}).intent


def params(message, filters=None):
    return rules.interpret(message, filters or {}).params


# ------------------------------------------------------------------ where one country stands

@pytest.mark.parametrize("message", ["What is Norway's rank for protection?", "How does Brazil rank among countries?",
                                     "Which rank is Fiji?", "Where does Kenya rank?"])
def test_a_country_rank_question_is_about_that_country(message):
    assert intent(message) == "country_rank"


@pytest.mark.parametrize("message", ["Rank the top 5 countries by protection", "Which countries rank highest for protection?",
                                     "Top 3 countries by highly protected", "Which countries are the least protected?"])
def test_ranking_questions_still_list_countries(message):
    assert intent(message) == "rank_countries"


@needs_stats
def test_country_rank_reply_matches_the_data():
    stats = json.loads(STATS.read_text(encoding="utf-8"))["countries"]
    values = [c["pct_protected"] for c in stats.values() if c.get("pct_protected") is not None]
    rank = 1 + sum(1 for v in values if v > stats["NOR"]["pct_protected"])
    out = chat.answer("What is Norway's rank for protection?")
    assert out["intent"] == "country_rank" and f"{rank} of {len(values)}" in out["reply"] and "Norway" in out["reply"]
    assert "indicative" in out["reply"] and out["tools"] == ["country_rank"]


# ------------------------------------------------------------------ comparing with "than"

@pytest.mark.parametrize("message", ["Is Norway better protected than Sweden?", "Is Brazil more protected than Indonesia?",
                                     "Does Fiji have less protection than Tonga?"])
def test_than_between_two_countries_is_a_comparison(message):
    assert intent(message) == "compare"


def test_than_with_a_number_or_one_country_is_not_a_comparison():
    assert intent("Which countries have more than 30% protected?") == "query_countries"
    assert intent("Which countries are protected more than 30%?") == "query_countries"
    assert intent("Is Fiji protected?") == "country_summary"


# ------------------------------------------------------------------ groups of countries

@pytest.mark.parametrize("message", ["Taken together, how protected are Norway, Sweden and Denmark?",
                                     "What is the total protection of Fiji, Tonga and Samoa?",
                                     "How protected are Kenya and Tanzania as a group?"])
def test_a_group_of_countries_gets_combined_figures(message):
    assert intent(message) == "region_summary"
    assert len(params(message)["countries"]) >= 2


def test_two_countries_without_a_group_word_are_still_a_comparison_or_summary():
    assert intent("Compare Norway and Sweden") == "compare"
    assert intent("How protected is Norway?") == "country_summary"


@needs_stats
def test_group_reply_gives_the_combined_share():
    stats = json.loads(STATS.read_text(encoding="utf-8"))["countries"]
    isos = ["NOR", "SWE", "DNK"]
    share = 100 * sum(stats[i]["protected_km2"] for i in isos) / sum(stats[i]["eez_km2"] for i in isos)
    out = chat.answer("Taken together, how protected are Norway, Sweden and Denmark?")
    assert f"{share:.1f}%" in out["reply"], out["reply"]


# ------------------------------------------------------------------ categories without the word "category"

@pytest.mark.parametrize("message,cat", [("What is already protected?", "protected_area"),
                                         ("What should be protected?", "important_area"),
                                         ("What is the pressure?", "pressure")])
def test_what_questions_about_a_category(message, cat):
    r = rules.interpret(message)
    assert r.intent == "category_summary" and r.params["category"] == cat


def test_a_country_with_a_category_word_is_a_country_question():
    assert intent("What is protected in Fiji?") == "country_summary"
    assert params("How much of Brazil's important areas is not protected?").get("focus") == "unprotected"
    assert intent("How much of Brazil's important areas is not protected?") == "country_summary"


@needs_stats
def test_not_protected_question_leads_with_the_unprotected_share():
    stats = json.loads(STATS.read_text(encoding="utf-8"))["countries"]["BRA"]
    want = round(100 - stats["pct_important_protected"], 1)
    out = chat.answer("How much of Brazil's important areas is not protected?")
    assert out["reply"].startswith("Brazil: ") and f"{want}% of its important areas are not protected" in out["reply"]


# ------------------------------------------------------------------ filters

@pytest.mark.parametrize("message,iso", [("Filter by Brazil", "BRA"), ("filter by country Norway", "NOR")])
def test_filter_by_a_country_selects_it(message, iso):
    assert intent(message) == "select_country"
    out = chat.answer(message)
    assert {"action": "selectCountry", "country": iso} in out["commands"]


@pytest.mark.parametrize("message,text", [("Filter by name Coral", "coral"), ("search by name reef", "reef"),
                                          ("filter by name Great Barrier", "great barrier")])
def test_filter_by_name(message, text):
    r = rules.interpret(message)
    assert r.intent == "filter_name" and r.params["text"].lower() == text


@pytest.mark.parametrize("message,datasets,iso", [("Show only KBA in Fiji", ["KBA"], "FJI"),
                                                  ("Display EBSA and IMMA for Norway", ["EBSA", "IMMA"], "NOR"),
                                                  ("Turn on IMMA for Australia", ["IMMA"], "AUS")])
def test_a_dataset_and_a_country_in_one_message_set_both(message, datasets, iso):
    out = chat.answer(message)
    assert out["intent"] == "filter_datasets"
    set_datasets = next(c["filters"]["datasets"] for c in out["commands"] if c["action"] == "setFilters")
    assert set(set_datasets) == set(datasets)
    assert {"action": "selectCountry", "country": iso} in out["commands"]
    assert " for " in out["reply"]


def test_dataset_filters_without_a_country_and_zooming_to_a_country_are_unchanged():
    out = chat.answer("Show only EBSA")
    assert [c["action"] for c in out["commands"]] == ["setFilters"] and out["intent"] == "filter_datasets"
    assert intent("Zoom to Fiji") == "zoom_country"
    assert intent("Take me to Norway and show EBSA") != "filter_datasets"


# ------------------------------------------------------------------ zoom amounts and named places

@pytest.mark.parametrize("message,delta", [("Zoom out three levels", -3), ("zoom in one level", 1), ("Zoom in 2 levels", 2),
                                           ("zoom out twice", -2), ("Zoom in", 1), ("zoom out", -1)])
def test_zoom_amount_in_words_or_digits(message, delta):
    r = rules.interpret(message)
    assert r.intent == "zoom_by" and r.params["delta"] == delta


@pytest.mark.parametrize("message", ["Zoom in on the Sargasso Sea", "Highlight the Great Barrier Reef",
                                     "Zoom in on the Phoenix Islands Protected Area and highlight it"])
def test_zoom_in_on_or_highlight_a_named_place_goes_to_the_place(message):
    r = rules.interpret(message)
    assert r.intent == "zoom_country" and r.params.get("place")
    assert not r.params["place"].endswith(("it", "highlight", "and"))


def test_zoom_in_on_the_map_is_still_a_level_change_and_it_still_means_the_selection():
    assert intent("Zoom in on the map") in ("zoom_by", "unknown")
    assert intent("How protected is it?", {"country": "FJI"}) == "country_summary"
    assert params("How protected is it?", {"country": "FJI"}).get("selection") == "FJI"
    assert intent("Zoom in") == "zoom_by"


# ------------------------------------------------------------------ the intent list is documented

def test_new_intent_is_registered_everywhere():
    from backend.services.chat import responder

    assert "country_rank" in rules.INTENT_ORDER and "country_rank" in responder.HANDLERS
    missing = [i for i in rules.INTENT_ORDER if i not in responder.HANDLERS]
    assert missing == [], f"intents the rules can return but the responder cannot answer: {missing}"
