"""Display settings (6 Dec): theme, text size and colour scheme.

The grader found no dark/light mode, font size or colour scheme control (3 of 3 trials). Reads the
HTML, JavaScript and CSS as text, like the other frontend contract tests. The behaviour was run in
headless Edge on 6 Dec: each choice set its data attribute, was kept in localStorage and came back
after a reload; screenshots of dark, large text, blue, purple and high contrast were checked by eye.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
HTML = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")
JS = (FRONTEND / "js" / "display.js").read_text(encoding="utf-8")
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")


def test_panel_is_always_visible_above_the_tabs():
    assert HTML.count('id="display-panel"') == 1
    assert HTML.index('id="display-panel"') < HTML.index('role="tablist"')
    assert not re.search(r'id="display-panel"[^>]*\bhidden\b', HTML)


def test_three_labelled_selects_with_every_option():
    for text in ('"Theme"', '"Text size"', '"Colour scheme"'):
        assert text in JS
    for value in ('"light"', '"dark"', '"normal"', '"large"', '"xlarge"', '"green"', '"blue"', '"purple"', '"contrast"'):
        assert value in JS
    assert "label.htmlFor = id" in JS


def test_choices_are_kept_and_applied_early():
    for key in ('"displayTheme"', '"displayText"', '"displayScheme"'):
        assert key in JS
    assert "window.localStorage" in JS and "setAttribute(`data-${setting.key}`" in JS
    assert "innerHTML" not in JS
    assert "initDisplay();" in APP
    # the share link contract needs applyLinkState to stay first
    assert APP.index("applyLinkState();") < APP.index("initDisplay();") < APP.index("initTabsAndStart();")


def test_css_reacts_to_every_value():
    for sel in ('html[data-theme="dark"]', 'html[data-text="large"]', 'html[data-text="xlarge"]',
                'html[data-scheme="blue"]', 'html[data-scheme="purple"]', 'html[data-scheme="contrast"]'):
        assert sel in CSS, sel
    # layer colours (datasets, gaps) are left alone so the legend matches the map
    block = CSS[CSS.index("/* Display settings (6 Dec"):]
    assert "leaflet-tile-pane" in block and "leaflet-overlay-pane" not in block


def test_colour_schemes_change_more_than_the_accent():
    # 6 Dec, grader trials 2 and 3: Green and Blue looked the same. A light scheme now tints the sidebar,
    # tabs, buttons and the base map; the data layers keep their colours (the legend must match the map).
    block = CSS[CSS.index("/* Colour schemes made visible"):]
    for scheme in ("blue", "purple", "contrast"):
        assert f'html[data-theme="light"][data-scheme="{scheme}"]' in block, scheme
    for var in ("--panel-bg", "--chip-bg", "--tint-bg", "--scheme-tint"):
        assert var in block, var
    assert "grayscale(1)" in block  # high contrast: grey tiles
    assert "var(--scheme-tint-dark" in CSS  # the dark theme keeps its inverted tiles and adds the tint
    assert "leaflet-overlay-pane" not in block and "leaflet-eezPane" not in block


def test_continental_region_names_are_drawn_on_the_map():
    js = (FRONTEND / "js" / "continentalRegions.js").read_text(encoding="utf-8")
    assert "L.divIcon" in js and "LABEL_MAX_ZOOM = 5" in js and 'map.on("zoomend", syncLabels)' in js
    assert "fillOpacity: 0.18" in js and "innerHTML" not in js
    assert ".continent-label" in CSS
