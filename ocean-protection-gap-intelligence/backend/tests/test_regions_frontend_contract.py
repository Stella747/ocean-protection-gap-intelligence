"""Static checks on the regions layer source (spec regions-coverage, task 2.1).

Validates: Requirements 2.4, 3.1, 3.3, 3.5, 6.1-6.4, 8.3 of spec regions-coverage. These read
the JavaScript as text; behaviour was checked in headless Edge against the real API
(see the task notes) and by hand (MANUAL_regions_coverage.md).
"""
from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
RAW = (FRONTEND / "js" / "regions.js").read_text(encoding="utf-8")
CODE = re.sub(r"(?m)^\s*//.*$", "", RAW)


def test_no_html_injection_apis():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in CODE


def test_requests_carry_the_view():
    assert "zoom=${zoom}" in CODE and "bbox=" in CODE
    # no fixed limit on the map request (the server default, 5000 with zoom, applies); the only
    # "limit=" is the week probe of an older backend, which asks for one feature
    assert re.findall(r"limit=\w+", CODE) == ["limit=1"]
    assert not re.search(r"\bLIMIT\b", CODE)


def test_canvas_renderer_and_circle_markers():
    assert "L.canvas(" in CODE and "renderer: canvas" in CODE
    assert "L.circleMarker(" in CODE and "pointToLayer" in CODE
    assert "L.svg(" not in CODE


def test_new_layer_is_drawn_before_the_old_one_is_removed():
    body = CODE[CODE.index("function drawLayer"):CODE.index("export function restyleRegions")]
    assert body.index(".addTo(map)") < body.index("map.removeLayer(old)")


def test_loads_by_view_with_a_debounce_and_does_not_fit_the_map():
    assert "MOVE_DEBOUNCE_MS = 300" in CODE
    assert 'map.on("moveend", scheduleRefresh)' in CODE
    assert "covers(loaded.box, view)" in CODE and "loaded.key === key" in CODE
    assert "fitBounds" not in CODE and "firstLoadDone" not in CODE  # the map no longer moves itself on first load
    assert "PAD = 0.25" in CODE


def test_stale_responses_are_dropped_and_a_failure_keeps_the_layer():
    assert CODE.count("id !== requestCounter") >= 2
    body = CODE[CODE.index("function showFailure"):CODE.index("export function describeCoverage")]
    assert "removeLayer" not in body


def test_exports_other_modules_rely_on_are_kept():
    assert "export async function loadRegions" in CODE and "export function restyleRegions" in CODE
    assert "window.__demoRegionsLayer = layer" in CODE and 'new CustomEvent("regionsdrawn"' in CODE
    assert 'getElementById("regions-status")' in CODE and 'setAttribute("role", "status")' in CODE
    for needed in ("showRegionDetails", "styleForFeature", "getFilters", "subscribe"):
        assert needed in CODE


def test_status_wording_covers_every_case():
    for text in ("No regions match these filters", "No regions in this area", "too small to see at this zoom",
                 "Zoom in to see them", "Showing the largest", "Zoom in or add a filter to see the rest",
                 "Showing all", "No data loaded for", "Could not reach the server.",
                 "Region shapes are unavailable in this deployment."):
        assert text in CODE


def test_importers_still_find_what_they_use():
    reveal = (FRONTEND / "js" / "reveal.js").read_text(encoding="utf-8")
    assert "restyleRegions" in reveal and 'from "./regions.js"' in reveal
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert "loadRegions" in app


def test_clicks_pass_through_the_canvas_to_countries_and_eez():
    # The regions canvas covers the whole map above the clickable country and EEZ SVG layers
    # (boundaries.js). Without the click-through a user sees the grab cursor over a country and the
    # click does nothing (found in the manual checklist, 24 Nov; a test that fired the click on the
    # layer in code could not see it).
    assert "export function installClickThrough" in CODE and "installClickThrough();" in CODE
    assert 'map.on("click"' in CODE and 'map.on("mousemove"' in CODE
    # 5 Dec: the loop also steps past the map's overlay controls (a legend click passed to the map)
    assert "document.elementFromPoint" in CODE and 'target.style.pointerEvents = "none"' in CODE
    assert 'new MouseEvent("click"' in CODE
    assert "regionClickedAt = e.originalEvent" in CODE  # a click on a region is not passed on
    body = CODE[CODE.index("function elementBelowCanvases"):CODE.index("function clickableBelow")]
    assert "hiddenEl.style.pointerEvents = value" in body  # restored


def test_a_newer_request_cancels_the_one_on_its_way_and_busy_answers_are_retried():
    from backend.api.routes import regions as route

    assert "new AbortController()" in CODE and "inflight.abort()" in CODE and "signal: controller.signal" in CODE
    assert 'err.name === "AbortError"' in CODE  # a cancelled request is not reported as a failure
    # the busy sentence is the server's, word for word, and retries are limited
    assert f'const BUSY_DETAIL = "{route.BUSY_DETAIL}"' in CODE
    assert "BUSY_RETRIES = 3" in CODE and "busyRetries < BUSY_RETRIES" in CODE
