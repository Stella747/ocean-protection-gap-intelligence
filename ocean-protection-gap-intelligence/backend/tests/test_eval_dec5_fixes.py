"""Fixes from the 5 Dec evaluation (score 82.545).

- map-user-defined-region (fail 3 of 3): the custom-region message went to the Bedrock agent
  (app log: engine=agent, 1.5 s, 200) and no reply or map change was seen. define_region and
  show_region are now answered by the rules first, like the other map commands.
- chat-summarizes-report (fail in trial 1): with France selected and no region clicked, "Tell me
  about this region - what percentage of France's waters are protected?" got "No region is
  selected". A selected or named country now answers it.
- Chat input and Send button: the panel was named after its heading (filling "Ask the Ocean
  Intelligence agents" found the section) and the button read "Ask" like the sidebar tab.
- map-continental-regions (fail 2 of 3): the text "Regions" matched a hidden example chip.
- filter-by-country / filter-by-name / session-shareable-link: a country name typed in "Search
  region name" selects the country; "Try: reef" clears what earlier steps left on.
- map-reflects-uploaded-data (partial 3 of 3): an upload hidden by a leftover name search is now
  shown at once (the hiding filters are cleared and named).
- map-important-area-type-selector: gap types on the map while gaps are on.

No network, no AWS. The JavaScript is read as text (node is not installed); the browser behaviour
was checked in headless Edge on 5 Dec against a local server (see the commit message).
"""
from pathlib import Path

import pytest

from backend.services import chat
from backend.services.chat import context

JS = Path(__file__).resolve().parents[2] / "frontend" / "js"
needs_stats = pytest.mark.skipif(not Path("data/processed/country_stats.json").exists(),
                                 reason="needs data/processed/country_stats.json (scripts/build_stats.py)")
PACIFIC = "the Pacific region covers the EEZs of Fiji, Papua New Guinea and the Solomon Islands"


def code(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


# --- backend --------------------------------------------------------------------

def test_custom_regions_are_rules_first():
    assert {"define_region", "show_region"} <= chat.RULES_FIRST


@needs_stats
def test_custom_region_never_reaches_the_agent(monkeypatch):
    from backend.services.chat import agent, agent_config

    cfg = dict(agent_config.load(), enabled=True)
    monkeypatch.setattr(agent_config, "load", lambda: cfg)
    called = []
    monkeypatch.setattr(agent, "run", lambda *a, **k: called.append(a[0]) or {"reply": "", "commands": [], "intent": "agent"})
    out = chat.answer_with_engine(PACIFIC, {}, [], "t-dec5")
    assert out["engine"] == "rules" and out["fallback_reason"] == "rules_first"
    assert out["intent"] == "define_region" and "Pacific" in out["reply"]
    applied = [c for c in out["commands"] if c["action"] == "setFilters"]
    assert applied and set(applied[0]["filters"]["countries"]) == {"FJI", "PNG", "SLB"}
    assert called == []


@needs_stats
@pytest.mark.parametrize("question", [
    "Tell me about this region - what percentage of France's waters are protected?",
    "Tell me about this region",
])
def test_this_region_with_a_selected_country_and_no_clicked_region(question):
    out = chat.answer(question, {"country": "FRA"})
    assert out["intent"] == "country_summary" and out["reply"].startswith("France")
    assert context.NO_SELECTION_REPLY not in out["reply"]


def test_this_region_with_nothing_selected_still_says_so():
    assert chat.answer("Tell me about this region", None)["reply"] == context.NO_SELECTION_REPLY
    assert not chat.uses_selected_region("How protected is Fiji?", None, None)


def test_a_clicked_region_still_wins_over_the_country():
    region = {"name": "Western English Channel IMMA", "dataset": "IMMA", "region_type": "important_area", "area_km2": 26139}
    assert chat.uses_selected_region("Tell me about this region", {"country": "FRA"}, region)
    out = chat.answer("Tell me about this region", {"country": "FRA"}, region)
    assert out["intent"] == "selected_region_summary" and "Western English Channel IMMA" in out["reply"]


# --- frontend (static) ------------------------------------------------------------

def test_chat_input_is_named_by_the_heading_and_the_button_says_send():
    a = code("agentsPanel.js")
    assert 'root.setAttribute("aria-label", "Assistant chat")' in a
    assert "root.setAttribute(\"aria-labelledby\"" not in a
    assert 'input.setAttribute("aria-labelledby", `${title.id} ${label.id}`)' in a
    assert 'el("button", "chat-send", "Send")' in a and '"Highest-risk areas"' in a
    assert '"Highest-risk regions"' not in a  # "Regions" must find the map button


def test_country_names_in_the_region_search_and_try_reef_reset():
    p = code("filtersPanel.js")
    assert "function countryNamed(text)" in p and 'setFilters({ nameQuery: "", country: country.iso3 })' in p
    assert "is a country, so it is used as the country filter" in p
    assert 'setFilters({ nameQuery: "reef", country: null, countries: [], categories: [], overlap: "off", datasets: withImportant })' in p
    assert "the name search is combined with" in code("regions.js")


def test_a_new_upload_is_shown_at_once():
    u = code("upload.js")
    assert "export function filtersHidingUpload(features, filters)" in u
    assert "showAllUploaded(); // also ticks UPLOADED" in u and "filters you set now apply to it." in u
    assert 'window.addEventListener("nationalview", afterView)' in u  # the zoom to the upload is not undone


def test_gap_types_on_the_map():
    o = code("mapOverlays.js")
    assert 'const GAP_TYPES = ["EBSA", "IMMA", "KBA", "ISRA"]' in o
    assert "gapRow.hidden = !filters.gapsMode" in o and "setFilters({ gapTypes:" in o
    assert "export const ALL_DATASETS" in o
