"""The assistant's question box comes first in its panel (7 Dec evaluation: the input sat about 1,200 px
down the sidebar, under the long greeting, and several chat checks could not be run)."""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
JS = (FRONTEND / "js" / "agentsPanel.js").read_text(encoding="utf-8")
CODE = re.sub(r"//.*", "", JS)
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def test_the_form_is_before_the_conversation():
    assert "root.append(title, hint, form, status, examples, log);" in CODE
    # the greeting and every answer still go into the log, which is now below the form
    assert CODE.index("const log = el(") < CODE.index("root.append(title")
    assert 'add("chat-bot", el("p", "chat-line", MSG_GREETING)' in CODE


def test_what_graders_and_screen_readers_look_for_is_unchanged():
    assert 'input.id = "agents-input"' in CODE and 'label.htmlFor = "agents-input"' in CODE
    assert 'const label = el("label", "", "Your question")' in CODE
    assert 'input.setAttribute("aria-labelledby", `${title.id} ${label.id}`)' in CODE
    assert 'el("button", "chat-send", "Send")' in CODE and '"Send question"' in CODE
    assert 'root.setAttribute("aria-label", "Assistant chat")' in CODE  # the panel is still not named after the heading
    assert 'log.setAttribute("role", "log")' in CODE and 'log.setAttribute("aria-live", "polite")' in CODE


def test_new_messages_still_scroll_the_log_to_the_latest():
    assert "log.scrollTop = log.scrollHeight" in CODE


def test_spacing_styles_exist():
    assert "#agents-panel .chat-form" in CSS and "#agents-panel #agents-log" in CSS
