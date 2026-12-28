"""Static checks on the report panel and print view source (spec reports, tasks 3.1 and 3.2).

Validates: Requirements 6.3, 7.1-7.6 of spec reports. These read the JavaScript and HTML
as text; behaviour was checked in headless Edge and by hand (MANUAL_reports.md).
"""
from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def code(name: str) -> str:
    text = (FRONTEND / "js" / name).read_text(encoding="utf-8")
    return re.sub(r"(?m)^\s*//.*$", "", text)


PANEL = code("reportPanel.js")
VIEW = code("reportView.js")
BANNED = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function")


def test_no_html_injection_apis():
    for source in (PANEL, VIEW):
        for banned in BANNED:
            assert banned not in source


def test_panel_never_changes_filters_or_the_map():
    assert "setFilters" not in PANEL and "executeMapCommand" not in PANEL and "__filterState" not in PANEL
    assert '/map.js"' not in PANEL and not re.search(r"\bL\.\w+\(", PANEL)  # no Leaflet use
    assert re.findall(r'^import .* from "(.*)";', PANEL, re.M) == [
        "./config.js", "./countries.js", "./state.js", "./reportView.js"]
    assert "getFilters" in PANEL  # reads the selected country only


def test_print_view_makes_no_requests_and_is_built_from_text_nodes():
    assert "fetch(" not in VIEW and "XMLHttpRequest" not in VIEW and "import " not in VIEW
    assert "textContent" in VIEW and "createTextNode" in VIEW


def test_panel_accessibility_and_states():
    assert "label.htmlFor" in PANEL and 'legend' in PANEL and 'setAttribute("role", "status")' in PANEL
    assert 'setAttribute("aria-live", "polite")' in PANEL
    assert 'setAttribute("aria-label", `Remove ${c.name}`)' in PANEL
    assert "Preparing report..." in PANEL and "Report downloaded:" in PANEL
    assert "Could not reach the server." in PANEL and "pop-up was blocked" in PANEL
    assert 'download.setAttribute("aria-disabled", "true")' in PANEL and "print.disabled" in PANEL


def test_download_is_a_real_link_the_browser_follows():
    # 4 Dec: the button used to fetch the whole report and then save a blob. 6 Dec: it clicked a hidden
    # link inside its handler, but the 7 Dec (week 6) run still saw "nothing happened" twice, with the
    # page unchanged, while the country card's plain link "Download report (CSV)" worked every time.
    # Now the control itself is a link with the report address as its href; the browser downloads.
    assert 'const download = el("a", "report-btn report-link", "Download")' in PANEL
    assert 'download.setAttribute("download", "")' in PANEL and "download.href = reportUrl(" in PANEL
    assert 'download.removeAttribute("href")' in PANEL  # no address while nothing is chosen
    body = PANEL[PANEL.index('download.addEventListener("click"'):PANEL.index('print.addEventListener("click"')]
    assert "createObjectURL" not in PANEL and "link.click()" not in PANEL
    # the click handler must not change the link before the browser acts on the click
    assert "setBusy(" not in body and "refresh(" not in body and "event.preventDefault()" in body
    assert "setTimeout(async" in body  # the file name or the error is reported after the click
    # the 1 to 25 rule decides whether the link is live
    assert "chosen.length >= 1 && chosen.length <= MAX_COUNTRIES" in PANEL
    assert 'fieldset.addEventListener("change", refresh)' in PANEL  # a new format changes the address


def test_the_word_download_is_only_on_the_download_control():
    # a click by text ("Download") must land on the link, not on a sentence above it
    visible = re.findall(r'(?:el\("\w+", "[^"]*", |say\()[`"]([^`"]*)[`"]', PANEL)
    offenders = [s for s in visible if re.search(r"download", s, re.I) and not s.startswith(("Report downloaded", "The report could not", "The pop-up was blocked"))]
    assert offenders == ["Download"], offenders


def test_limits_and_download_rules():
    assert "MAX_COUNTRIES = 25" in PANEL
    assert "response.ok" in PANEL  # nothing is saved for an error response
    assert re.search(r"filename=\"\(\[A-Za-z0-9\._-\]\+\)\"", PANEL)  # only plain file names are accepted
    assert "encodeURIComponent" in PANEL


def test_print_view_has_print_button_and_print_styles():
    assert "@media print" in VIEW and "no-print" in VIEW and "Print or save as PDF" in VIEW
    assert 'setAttribute("role", "note")' in VIEW and "not recorded" in VIEW


def test_wired_into_the_page():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert 'id="report-panel"' in html
    assert 'from "./js/reportPanel.js"' in app and "initReportPanel();" in app
    # the assistant panel took the chat panel's place (30 Nov)
    assert html.index('id="agents-panel"') < html.index('id="report-panel"') < html.index('id="filters-panel"')
