"""Static checks on the shareable link (frontend/js/shareLink.js, week 4 extra).

These read the JavaScript and HTML as text, like the other *_frontend_contract tests.
Behaviour (links applied on load, malformed links ignored, the address following the page)
was checked on the real page in headless Edge over the DevTools protocol on 24 Nov.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
JS = (FRONTEND / "js" / "shareLink.js").read_text(encoding="utf-8")
CODE = re.sub(r"//.*", "", JS)  # comments removed
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
STYLES = (FRONTEND / "js" / "layerStyles.js").read_text(encoding="utf-8")


def _js_list(name: str) -> list[str]:
    m = re.search(rf"export const {name} = (\[[^\]]*\]);", CODE)
    assert m, name
    return json.loads(m.group(1))


def test_no_html_injection_apis():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in CODE


def test_allowed_values_match_the_rest_of_the_page():
    styled = re.findall(r"^\s+([A-Z]+): \{ label:", STYLES, re.M)
    assert sorted(_js_list("KNOWN_DATASETS")) == sorted(styled)
    assert _js_list("KNOWN_CATEGORIES") == ["protected_area", "important_area", "pressure"]
    assert _js_list("GAP_TYPES") == ["EBSA", "IMMA", "KBA", "ISRA"]
    assert "MAX_QUERY = 100" in CODE
    assert re.search(r"\^\[A-Za-z\]\{3\}\$", CODE)  # country must be three letters


def test_address_is_replaced_not_pushed():
    assert "history.replaceState" in CODE and "pushState" not in CODE


def test_state_changes_only_through_set_filters():
    imports = re.findall(r'^import .* from "(.*)";', CODE, re.M)
    assert imports == ["./map.js", "./state.js"]
    assert "setFilters(filters)" in CODE and "__filterState" not in CODE


def test_link_is_applied_before_the_panels_start():
    calls = [re.match(r"^(\w+)\(\);", line.strip()).group(1)
             for line in APP.splitlines() if re.match(r"^\w+\(\);", line.strip())]
    assert calls[0] == "applyLinkState"
    assert "loadRegions" in calls[1:] and "initShareLink" in calls


def test_card_is_labelled_and_announced():
    assert 'id="share-panel"' in (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert 'label.htmlFor = "share-link"' in CODE and "input.readOnly = true" in CODE
    assert 'setAttribute("role", "status")' in CODE and 'setAttribute("aria-live", "polite")' in CODE
    assert "Link copied." in CODE and "Could not copy." in CODE


def test_view_survives_a_reload_without_the_hash():
    # 6 Dec: the grader dragged the map, reloaded and found the view gone (writes were debounced
    # and only the address bar kept the view). Now the last view is also kept for the tab and
    # flushed when the page is hidden or unloaded.
    assert 'SAVED_KEY = "lastViewHash"' in CODE and "window.sessionStorage" in CODE
    assert "saveHash(hash)" in CODE and "savedHash()" in CODE
    assert '"pagehide"' in CODE and '"visibilitychange"' in CODE
    # a reload reopens the old address, so the saved (newer) view wins on a reload (found in headless Edge)
    assert 'entry.type === "reload"' in CODE and "if (isReload())" in CODE
    # a link that carries its own view or filters wins over the saved one
    assert "if (saved.view && !Object.keys(incoming.filters).length)" in CODE
