"""Static checks on the chat panel source (spec chat, task 2.2).

Validates: Requirements 3.3, 6.1, 6.4, 7.1, 7.2, 7.3, 7.4 of spec chat. These read the
JavaScript and HTML as text; behaviour was checked in headless Edge and by hand
(MANUAL checklist in task 3.1).
"""
from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
JS = (FRONTEND / "js" / "chatPanel.js").read_text(encoding="utf-8")
CODE = re.sub(r"//.*", "", JS)  # comments removed


def test_no_html_injection_apis():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in CODE


def test_map_is_changed_only_through_execute_map_command():
    assert "window.executeMapCommand" in CODE
    assert "setFilters" not in CODE and "__filterState" not in CODE and "import { map" not in CODE
    assert re.findall(r'^import .* from "(.*)";', CODE, re.M) == ["./config.js", "./state.js"]


def test_input_limit_and_accessibility():
    assert 'MAX_LENGTH = 500' in CODE and "input.maxLength = MAX_LENGTH" in CODE
    assert 'setAttribute("role", "log")' in CODE and 'setAttribute("aria-live", "polite")' in CODE
    assert "label.htmlFor" in CODE and "caption" in CODE and 'th.scope = "col"' in CODE
    assert "Thinking..." in CODE and "send.disabled" in CODE and "input.focus()" in CODE


def test_stale_replies_are_dropped_and_errors_reported():
    assert "mine !== seq" in CODE
    assert "Could not reach the server." in CODE and "Could not ${" in CODE


def test_not_shown_the_assistant_is_the_one_chat():
    # Decision 30 Nov: the multi-agent assistant (#agents-panel) replaces the "Ask the map"
    # panel on the page. chatPanel.js stays: the assistant reuses its runCommands().
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    app = re.sub(r"//.*", "", (FRONTEND / "app.js").read_text(encoding="utf-8"))
    assert 'id="chat-panel"' not in html and "initChatPanel();" not in app
    assert 'id="agents-panel"' in html and "initAgentsPanel();" in app
    agents = (FRONTEND / "js" / "agentsPanel.js").read_text(encoding="utf-8")
    assert re.search(r'import \{[^}]*\brunCommands\b[^}]*\} from "\./chatPanel\.js"', agents)
    # map/filter requests come back as intent "map_chat" with the team chat reply in `chat`
    assert 'body.intent === "map_chat"' in agents and "runCommands(body.chat.commands)" in agents
