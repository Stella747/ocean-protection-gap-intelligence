"""Map controls from the 3 Dec evaluation (score 81.697):

- map-zoom: "click by text" on "-" timed out because Leaflet's zoom-out label is a Unicode minus.
  The zoom control now uses a plain "-" with titles "Zoom in" / "Zoom out".
- map-draw-own-area: three corners were drawn but Finish lived only in the Explore tab. The map's
  tool box now shows Finish, Undo and Cancel while drawing, Enter finishes, and the area's headline
  figures are shown on the map.
- map-continental-regions: the Regions button was checked, not changed.

The JavaScript is read as text (node is not installed). Checked in headless Edge on 4 Dec with real
mouse events against a local server: "-" zoomed 4 -> 3; Draw area showed the three buttons, Finish
stayed disabled until 3 corners, Undo went back to 2, Finish measured the area (figures on the map
and in the Explore tab) and the outline stayed in the draw pane; Enter finished a second area; Esc
cancelled; Regions drew the continental outlines with 6 legend rows.
"""
from pathlib import Path

JS = Path(__file__).resolve().parents[2] / "frontend" / "js"


def code(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


def test_zoom_buttons_use_a_plain_minus_and_titles():
    m = code("map.js")
    assert 'L.map("map", { zoomControl: false })' in m
    assert 'zoomOutText: "-"' in m and 'zoomOutTitle: "Zoom out"' in m and 'zoomInTitle: "Zoom in"' in m


def test_map_tool_box_has_finish_undo_and_cancel_while_drawing():
    o = code("mapOverlays.js")
    for text in ('"map-draw-finish", "Finish"', '"map-draw-undo", "Undo"', '"map-draw-cancel", "Cancel"',
                 '"drawareafinish"', '"drawareaundo"', "drawRow.hidden = !on", "finishBtn.disabled = !d.canFinish"):
        assert text in o, text
    assert "press Finish in the Explore tab" not in o  # the old hint sent people away from the map
    assert "Area drawn: ${d.area}" in o


def test_draw_area_takes_the_map_buttons_and_enter():
    d = code("drawArea.js")
    assert 'window.addEventListener("drawareafinish", () => finish.click())' in d
    assert 'window.addEventListener("drawareaundo"' in d
    assert "canFinish: drawing && corners.length >= MIN_CORNERS" in d
    assert 'event.key === "Enter"' in d and "/^(INPUT|TEXTAREA|SELECT)$/" in d  # not while typing corners
    assert 'new CustomEvent("areameasured", {' in d and "protected: fmt(body.pct_protected" in d
