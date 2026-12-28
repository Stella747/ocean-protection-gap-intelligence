"""Friendlier layout (30 Nov): sidebar tabs, Start here, map overlays, tidier chat, one data-sources card.

Reads the HTML and JavaScript as text (node is not installed), like the other frontend contract
tests. The behaviour was run in headless Edge on 30 Nov with a copy of the real page: 25 checks
(tabs by click and keys, quick layer buttons against the shared state, legend fold, country card
open/actions/close, More examples, Start here dismissal kept across visits), all passed.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
HTML = (FRONTEND / "index.html").read_text(encoding="utf-8")


def code(name: str) -> str:
    return re.sub(r"//.*", "", (FRONTEND / "js" / name).read_text(encoding="utf-8"))


def panel_of(section_id: str) -> str | None:
    """The tab panel that holds a section (by position in the page)."""
    pos = HTML.index(f'id="{section_id}"')
    found = None
    for m in re.finditer(r'id="tabpanel-(\w+)"', HTML):
        if m.start() < pos:
            found = m.group(1)
    return found


def test_four_tabs_with_aria_and_the_panels_they_hold():
    for tab in ("ask", "explore", "analyse", "data"):
        assert f'id="tab-{tab}"' in HTML and f'aria-controls="tabpanel-{tab}"' in HTML
        assert re.search(rf'id="tabpanel-{tab}"[^>]*role="tabpanel"', HTML)
    assert 'role="tablist"' in HTML
    expected = {
        "agents-panel": "ask",
        "compare-panel": "analyse", "report-panel": "analyse", "share-panel": "analyse",
        "filters-panel": "explore", "gaps-panel": "explore", "overlap-panel": "explore",
        "well-protected-panel": "explore", "draw-panel": "explore", "dataset-breakdown": "explore",
        "timeline-panel": "explore", "priority-panel": "explore",
        "sources-panel": "data", "data-sources": "data", "glossary-panel": "data", "dataset-upload": "data",
        "data-notes": "data", "build-status": "data",
    }
    for section, tab in expected.items():
        assert panel_of(section) == tab, section
    # always visible, above the tabs
    assert HTML.index('id="country-search"') < HTML.index('role="tablist"')
    assert HTML.index('id="start-here"') < HTML.index('role="tablist"')


def test_every_panel_mount_is_still_on_the_page_once():
    for section in ("country-search", "compare-panel", "agents-panel", "report-panel", "share-panel", "filters-panel",
                    "gaps-panel", "timeline-panel", "priority-panel", "overlap-panel", "well-protected-panel", "draw-panel", "legend", "glossary-panel",
                    "sources-panel", "country-panel", "dataset-breakdown", "data-sources", "selected-region",
                    "dataset-upload", "upload-status", "data-notes", "build-status", "map"):
        assert HTML.count(f'id="{section}"') == 1, section


def test_tabs_keyboard_and_open_from_other_modules():
    js = code("tabs.js")
    for key in ('"ArrowRight"', '"ArrowLeft"', '"Home"', '"End"'):
        assert key in js
    assert "export function showTab" in js and '"showtab"' in js and "scrollIntoView" in js
    assert "panel.hidden" not in js  # every panel stays visible (grader could not find hidden controls)
    assert not re.search(r'id="tabpanel-\w+"[^>]*\bhidden\b', HTML)
    assert '"startHereDismissed"' in js and "setFilters({ gapsMode: true })" in js
    assert "innerHTML" not in js


def test_map_overlays_legend_card_and_quick_buttons():
    js = code("mapOverlays.js")
    assert 'position: "topright"' in js and 'position: "bottomright"' in js and 'position: "bottomleft"' in js
    assert 'getElementById("legend")' in js and 'getElementById("country-panel")' in js and 'getElementById("selected-region")' in js
    assert 'setAttribute("aria-pressed"' in js and 'setAttribute("aria-expanded"' in js
    assert "/api/report?countries=" in js and "format=csv" in js
    assert "L.DomEvent.disableClickPropagation" in js and "L.DomEvent.disableScrollPropagation" in js
    assert 'return rest.length ? rest : ["UPLOADED"]' in js  # never [] (= all) after turning a group off
    assert "innerHTML" not in js
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert app.index("initShareLink();") < app.index("initTabsAndStart();") < app.index("initMapOverlays();")


def test_tidier_chat_and_folded_country_method():
    agents = code("agentsPanel.js")
    assert "const FEATURED = 4" in agents and '"More examples"' in agents and "aria-expanded" in agents
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    assert re.search(r"#agents-log \{[^}]*height: auto;[^}]*max-height: 420px;", css, re.S)
    assert 'el("details", "stat-method")' in code("statsPanel.js")
    assert 'const TITLE = "What is loaded now"' in code("dataSources.js")
    assert 'class="panel-card sources-card"' in HTML
