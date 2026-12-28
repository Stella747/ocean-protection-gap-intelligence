"""'Where it matters most' card contract. JavaScript and HTML are read as text, like the other
*_frontend_contract tests; behaviour was checked in headless Edge (see docs/status.md)."""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def read(*parts):
    return FRONTEND.joinpath(*parts).read_text(encoding="utf-8")


HTML = read("index.html")
JS = read("js", "priorityPanel.js")
CODE = re.sub(r"//.*", "", JS)


def test_the_card_is_on_the_explore_tab_once_and_started():
    assert HTML.count('id="priority-panel"') == 1
    assert HTML.index('id="timeline-panel"') < HTML.index('id="priority-panel"') < HTML.index('id="tabpanel-data"')
    app = read("app.js")
    assert app.count("initPriorityPanel();") == 1 and 'from "./js/priorityPanel.js"' in app


def test_three_views_and_three_pressure_tiers():
    for label in ('["priority", "Priority"]', '["movers", "Movers"]', '["quadrant", "Quadrant"]'):
        assert label in CODE
    assert 'radio.name = "priority-tier"' in CODE and '["high", "medium", "low"]' in CODE
    assert "aria-pressed" in CODE and 'setAttribute("role", "group")' in CODE


def test_a_row_selects_the_country_with_the_chat_command_and_says_so():
    assert 'executeCommand({ action: "selectCountry", country: r.iso3 })' in CODE
    assert "on the map" in CODE and "aria-label" in CODE
    assert 'th.scope = "col"' in CODE and 'grid.setAttribute("aria-labelledby", caption.id)' in CODE


def test_long_lists_can_be_expanded_and_say_so():
    assert "const SHOWN = 10" in CODE and '"aria-expanded"' in CODE and "Show all" in CODE


def test_nothing_is_computed_or_stored_and_text_is_not_markup():
    assert "innerHTML" not in JS and "insertAdjacentHTML" not in JS
    assert "localStorage" not in JS and "setFilters(" not in CODE  # only the selection command changes state
    assert "/stats/story" in CODE


def test_failures_are_said_and_the_caveats_always_come_with_the_tables():
    for text in ("have not been built yet", "could not be loaded", "How to read this", "story.notes"):
        assert text in CODE


def test_single_designations_are_flagged_not_hidden():
    assert "mostly one designation in" in CODE and "biggest_jump_points >= 0.6 * row.change_points" in CODE


def test_the_styles_exist():
    css = read("styles.css")
    for cls in (".priority-view", ".priority-table", ".priority-caveat", ".priority-caption"):
        assert cls in css
