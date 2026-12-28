"""Several countries selected at once (26 Nov; optional requirement "it is possible to select several
regions at once", decision B option a: countries, with their figures together).

Static checks of the JavaScript (node is not installed). Behaviour was checked in headless Edge on a
local server: a selection of Fiji, Tonga and Samoa listed all three, showed the report's totals
(2.3% protected, 1.6% highly, 2.49% of important areas) and one row per country, and the stats
panel showed the focused country. Ctrl-click itself was not checked (no mouse in headless mode).
"""
from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
JS = FRONTEND / "js"
BANNED = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function")


def code(name: str) -> str:
    return re.sub(r"//.*", "", (JS / name).read_text(encoding="utf-8"))


STATE, COMPARE, BOUNDS, NV, REPORT = (code(n) for n in ("state.js", "countryCompare.js", "boundaries.js",
                                                         "nationalView.js", "reportPanel.js"))


def test_state_has_a_country_list_and_the_selection_rules():
    assert "countries: []," in STATE and "MAX_SELECTED = 25" in STATE
    assert "export function setSelection" in STATE and "export function toggleCountry" in STATE
    # a plain single selection (click, search, chat, share link) ends a multi-country selection
    assert 'if (has("country") && !has("countries")) partial = { ...partial, countries: [] };' in STATE
    assert 'if (key === "countries") next = cleanCountries(next);' in STATE
    # two or more become `countries` with the last as the focused `country`; one is a plain selection
    assert "codes.length >= 2" in STATE and "country: codes[codes.length - 1]" in STATE


def test_ctrl_or_cmd_click_toggles_and_a_plain_click_selects_one():
    assert "dom.ctrlKey || dom.metaKey" in BOUNDS and "toggleCountry(clickCode(codes))" in BOUNDS
    assert "setFilters({ country: clickCode(codes) })" in BOUNDS


def test_compare_card_uses_the_report_totals_and_only_safe_dom():
    assert re.findall(r"fetch\((\w+\(\w+\))", COMPARE) == ["compareUrl(codes)"] and COMPARE.count("fetch(") == 1
    assert "format=json&gaps=false" in COMPARE and "/api/report?countries=" in COMPARE
    assert "report.totals" in COMPARE and "left_out" in COMPARE and "no_important_area" in COMPARE
    assert "notices" in COMPARE and "imma_note" in COMPARE and "banner" in COMPARE
    assert "token !== sequence" in COMPARE  # a newer selection wins
    assert not any(b in COMPARE for b in BANNED)
    # keyboard path: a labelled input and buttons, not only map clicks
    assert 'label.htmlFor = "compare-country-input"' in COMPARE and 'el("button"' in COMPARE
    assert 'setAttribute("aria-live", "polite")' in COMPARE


def test_wired_once_with_one_import_and_one_call_and_a_mount():
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert app.count('from "./js/countryCompare.js"') == 1 and app.count("initCountryCompare();") == 1
    assert html.count('id="compare-panel"') == 1


def test_national_view_highlights_every_selected_country_and_keeps_its_fit():
    assert "show(country, countries)" in NV and "filters.countries" in NV
    assert "map.fitBounds(view.bounds, FIT_OPTIONS)" in NV
    assert 'let lastCountry = "|";' in NV  # no reset to the world view on unrelated filter changes


def test_reports_panel_uses_the_whole_selection():
    assert "filters.countries.length ? filters.countries" in REPORT


# ------------------------------------------------------------------ fixes after the Tester run of 26 Nov

def test_click_through_keeps_the_modifier_keys():
    # Bug 1: the re-sent click reached the country without ctrlKey/metaKey, so ctrl-click never toggled.
    regions = code("regions.js")
    for key in ("ctrlKey: event.ctrlKey", "metaKey: event.metaKey", "shiftKey: event.shiftKey", "altKey: event.altKey"):
        assert key in regions


def test_share_link_applies_its_view_after_the_national_view_animation():
    # Bug 2: a link with c=ISO3 lost its v= position to the animated national-view fit.
    # The first fix (check map._animatingZoom) ran before Leaflet started the animation (next frame);
    # retest showed it, so the link now waits for the fit's moveend, with a timed fallback.
    share = code("shareLink.js")
    assert 'map.once("moveend", run)' in share and "setTimeout(run, FIT_WAIT_MS)" in share
    assert "const finish = view && filters.country ? finishAfterFit : apply;" in share
    assert "_animatingZoom" not in share


def test_glossary_closes_the_groups_its_search_opened():
    glossary = code("glossary.js")
    assert 'if (!searching) s.details.dataset.wasOpen' in glossary
    assert 's.details.open = s.details.dataset.wasOpen === "1";' in glossary
