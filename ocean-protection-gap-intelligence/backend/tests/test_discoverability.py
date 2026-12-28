"""Discoverability (6 Dec): map tools (Draw area, Select several, Overlaps) and how-to answers in chat.

The grader could not find a draw tool (3 of 3 trials), found no multi-select (2 of 3) and never asked
the chat how to use the site. Frontend files are read as text; the chat is run without the model.
The map tools were also run in headless Edge (see the commit message).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from backend.services import chat, guardrails
from backend.services.chat import rules

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"


def js(name: str) -> str:
    return re.sub(r"//.*", "", (FRONTEND / "js" / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def rules_only(monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("CHAT_AGENT_ENABLED", "false")
    monkeypatch.setenv("OCEAN_LLM", "off")


HOW_TO = {
    "How do I filter by country?": "filter",
    "how can I draw an area": "draw",
    "How do I select several countries?": "select_several",
    "Where can I upload my own data": "upload",
    "how do I download a report": "export",
    "how do I share a link to this view": "share",
    "how do I turn on dark mode": "display",
    "How do I use this site?": "general",
    "how to zoom": "zoom",
}


@pytest.mark.parametrize("message,topic", list(HOW_TO.items()))
def test_how_to_questions_get_a_page_answer(message, topic):
    got = rules.interpret(message)
    assert got.intent == "how_to" and got.params["topic"] == topic
    reply = chat.answer(message, {})["reply"]
    assert "could not find a country" not in reply and "did not understand" not in reply


@pytest.mark.parametrize("message", ["How protected is Fiji?", "How can I see Fiji", "how do I bake bread", "Show only EBSA and IMMA"])
def test_other_questions_are_not_how_to(message):
    assert rules.interpret(message).intent != "how_to"


def test_how_to_is_on_topic_and_skips_the_model():
    assert guardrails.refusal_rule("How do I use this site?") is None
    assert guardrails.refusal_rule("how do I bake bread") == "off_topic"


def test_the_replies_name_real_controls():
    from backend.services.chat.responder import HOW_TO as texts

    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    overlays = js("mapOverlays.js")
    for control in ("Draw area", "Select several", "Overlaps"):
        assert f'"{control}"' in overlays, control
    assert "Upload your own dataset" in html and "Share this view" in js("shareLink.js")
    assert "Display settings" in js("display.js") and "Compare countries" in js("countryCompare.js")
    assert set(texts) >= {"filter", "draw", "upload", "select_several", "export", "share", "display", "general"}


def test_map_tools_are_wired():
    overlays = js("mapOverlays.js")
    assert 'L.control({ position: "topleft" })' in overlays and "mapTools().addTo(map)" in overlays
    assert '"drawareatoggle"' in overlays and '"drawareatoggle"' in js("drawArea.js")
    assert "selectMode.on = !selectMode.on" in overlays
    assert "selectMode.on ||" in js("boundaries.js")
    assert 'setFilters({ overlap: "types"' in overlays and 'setFilters({ overlap: "off" })' in overlays
    assert "innerHTML" not in overlays


def test_upload_country_filter_uses_each_outline_part():
    # 6 Dec: one box around Fiji's split EEZ covered the whole world, so with Fiji selected every
    # uploaded feature without iso3 was shown (checked in headless Edge before and after the fix).
    upload = js("upload.js")
    assert "export function partBounds(layer)" in upload
    assert "[...land, ...eez].flatMap(partBounds)" in upload
    assert "layer.getBounds ? layer.getBounds() : null" not in upload


def test_help_example_is_one_of_the_first_four_chips():
    agents = js("agentsPanel.js")
    examples = re.search(r"const EXAMPLES = \[(.*?)\n\];", agents, re.S).group(1)
    first_four = re.findall(r'\["([^"]+)", "', examples)[:4]
    assert "How do I filter by country?" in first_four
    assert "const FEATURED = 4" in agents


def test_the_agent_is_skipped_for_how_to(monkeypatch):
    from backend.services.chat import agent, agent_config

    cfg = dict(agent_config.load(), enabled=True)
    monkeypatch.setattr(agent_config, "load", lambda: cfg)
    called = []
    monkeypatch.setattr(agent, "run", lambda *a, **k: called.append(1) or {"reply": "model", "commands": []})
    out = chat.answer_with_engine("How do I draw an area?", {}, [], "t1")
    assert out["engine"] == "rules" and out["fallback_reason"] == "how_to" and not called
    assert os.environ.get("OCEAN_LLM") == "off"


def test_upload_is_found_on_the_map_as_well():
    # 6 Dec, grader trial 2: "no upload control found" after opening every tab (it sat at the bottom
    # of the Data tab). deploy now has a second control in the Filters panel and a Start here step; a map button
    # opens the same file chooser too and shows the result and filter counts next to the map.
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert html.count('id="dataset-upload"') == 1
    overlays = js("mapOverlays.js")
    assert '"Upload data"' in overlays and 'getElementById("dataset-upload")' in overlays
    assert '"uploadstatus"' in overlays and '"uploadstatus"' in js("upload.js") and '"uploadlayer"' in overlays
    reply = chat.answer("Where can I upload my own data", {})["reply"]
    assert "Upload data" in reply and "Data tab" in reply and "top of the Data tab" not in reply


def test_map_commands_skip_the_agent_but_questions_and_failures_do_not(monkeypatch):
    # 6 Dec, grader trial 2: "zoom to New Caledonia" got no reply in 15 s. Plain map commands are
    # answered by the rules (no model call, no limit counted); the agent still gets figure questions
    # and any command the rules could not carry out.
    from backend.services.chat import agent, agent_config

    cfg = dict(agent_config.load(), enabled=True)
    monkeypatch.setattr(agent_config, "load", lambda: cfg)
    called = []
    monkeypatch.setattr(agent, "run", lambda *a, **k: called.append(a[0]) or {"reply": "model", "commands": [], "intent": "agent"})

    for message, action in (("zoom to New Caledonia", "zoomTo"), ("Show only EBSA and IMMA", "setFilters"),
                            ("zoom out", "zoomBy"), ("move north", "panBy"), ("clear the filters", "setFilters")):
        out = chat.answer_with_engine(message, {}, [], "t2")
        assert out["engine"] == "rules" and out["fallback_reason"] == "rules_first", message
        assert action in [c["action"] for c in out["commands"]], message
    assert called == []

    chat.answer_with_engine("How protected is Fiji?", {}, [], "t2")  # a question about figures
    chat.answer_with_engine("zoom to Atlantisxyz", {}, [], "t2")  # the rules cannot do it: no commands
    assert called == ["How protected is Fiji?", "zoom to Atlantisxyz"]


# The Reports Download is now a real link (7 Dec); its checks moved to test_reports_frontend_contract.py,
# test_download_is_a_real_link_the_browser_follows.
