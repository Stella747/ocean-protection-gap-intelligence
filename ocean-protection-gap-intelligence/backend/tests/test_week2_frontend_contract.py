"""Static checks for the week 2 fixes of 24 Nov (national view of very large countries, and the
full WDPA layer following the country and name filters).

These read the JavaScript as text (node is not installed). Behaviour was checked in headless Edge
against the real API: every one of the 153 countries' national views before and after (only Canada
and Russia changed, from zoom 2 to zoom 3), and the full WDPA layer's drawn counts against counts
computed from the same file with the same rules.
"""
from __future__ import annotations

import re
from pathlib import Path

JS = Path(__file__).resolve().parents[2] / "frontend" / "js"


def code(name: str) -> str:
    return re.sub(r"(?m)^\s*//.*$", "", (JS / name).read_text(encoding="utf-8"))


NV = code("nationalView.js")
WD = code("wdpaFull.js")


def test_national_view_limits_latitude_and_fits_edge_to_edge_only_near_a_world_view():
    assert "MAX_VIEW_LAT = 82" in NV and "NEAR_WORLD_ZOOM = 2" in NV
    assert "export function viewForExtent" in NV and "fitExtent(extent)" in NV
    assert "padded <= NEAR_WORLD_ZOOM" in NV and "tight > padded" in NV
    assert "map.getBoundsZoom(bounds, false, pad)" in NV and "map.getBoundsZoom(bounds, false, L.point(0, 0))" in NV
    assert "map.fitBounds(view.bounds, FIT_OPTIONS)" in NV  # every other country keeps its padded fit


def test_full_wdpa_layer_follows_country_and_name_filters_in_the_browser():
    assert "export function countryCodes" in WD and "export function featureMatches" in WD
    assert "ISO_TER1" in WD and "getCountryLayers" in WD and "whenBoundariesLoaded" in WD
    assert 'split(";")' in WD and "toLowerCase().includes(query)" in WD  # same rules as GET /regions
    assert "filters.nameQuery" in WD and "filters.country" in WD


def test_full_wdpa_layer_reuses_one_canvas_and_makes_no_new_request():
    assert WD.count("L.canvas(") == 1 and "renderer," in WD
    # Three requests, once each: the layer, (26 Nov) the OECM ids that split it into MPA and OECM, and (7 Dec) the
    # designation years, used only when the layer file has none of its own.
    assert sorted(re.findall(r"fetch\(`([^`]*)`", WD)) == [
        "${API_BASE}/layers/wdpa", "${API_BASE}/layers/wdpa/site-types", "${API_BASE}/layers/wdpa/years",
    ]
    assert "token !== updates" in WD  # a newer filter change wins
    assert "innerHTML" not in WD and "interactive: false" in WD
