"""Fixes from the 3 Dec evaluation (score 81.697):

1. "zoom to New Caledonia" zoomed to France and replied "Zoomed to France", so the evaluator
   waiting for "New Caledonia" timed out (chat-manipulates-map). A named territory now frames
   its own EEZ and the reply names it.
2. The assistant ignored Ask while an answer was pending (map-user-defined-region got no reply).
   A new question now cancels the pending one.
3. Help was only behind an example button nobody clicked (chat-help-agent). The first chat
   message now holds a short how-to, and the help answers name the real "Find a country" box.

No network, no AWS; synthetic geometry in memory. Tests that need the built EEZ and stats
files skip when they are missing.
"""
from pathlib import Path

import geopandas as gpd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from shapely.geometry import box

from backend.services.query_engine import map_tools

ROOT = Path(__file__).resolve().parents[2]
AGENTS_JS = (ROOT / "frontend" / "js" / "agentsPanel.js").read_text(encoding="utf-8")
COMMANDS_JS = (ROOT / "frontend" / "js" / "commands.js").read_text(encoding="utf-8")
needs_data = pytest.mark.skipif(
    not (Path("data/processed/eez.parquet").exists() and Path("data/processed/country_stats.json").exists()),
    reason="needs data/processed/eez.parquet and country_stats.json (scripts/build_eez_layers.py, build_stats.py)",
)


def _frame(rows):
    return gpd.GeoDataFrame(rows, columns=["ISO_SOV1", "ISO_TER1", "geometry"], geometry="geometry", crs="EPSG:4326")


# --- territory boxes (pure) -------------------------------------------------------

def test_territory_box_skips_sovereign_pieces_and_joins_parts():
    boxes = map_tools.territory_boxes_from(_frame([
        ("FRA", "FRA", box(-5, 41, 9, 51)),           # metropolitan France: not a territory
        ("FRA", "NCL", box(156, -26, 165, -15)),
        ("FRA", "NCL", box(165, -24, 170.5, -18)),    # two pieces of one territory
        ("FRA", None, box(0, 0, 1, 1)),
    ]))
    assert set(boxes) == {"NCL"}
    assert boxes["NCL"] == [156.0, -26.0, 170.5, -15.0]


def test_territory_box_across_the_date_line_hugs_the_shape():
    # A territory split at 180 degrees: the plain box would span the world.
    boxes = map_tools.territory_boxes_from(_frame([
        ("NZL", "TKL", box(175, -12, 180, -8)),
        ("NZL", "TKL", box(-180, -12, -170, -8)),
    ]))
    west, south, east, north = boxes["TKL"]
    assert (west, east) == (175.0, 190.0) and (south, north) == (-12.0, -8.0)


@settings(max_examples=150, deadline=None)
@given(
    west=st.floats(-179.0, 179.0),
    width=st.floats(0.5, 60.0),
    south=st.floats(-80.0, 70.0),
    height=st.floats(0.5, 10.0),
)
def test_territory_box_property(west, width, south, height):
    """Any rectangle, split at 180 degrees when it crosses: the box keeps its latitudes, is never
    wider than the shape and accepts the map's rule west < east, south < north."""
    east, north = west + width, south + height
    parts = [box(west, south, min(east, 180.0), north)]
    if east > 180.0:
        parts.append(box(-180.0, south, east - 360.0, north))
    got = map_tools.territory_boxes_from(_frame([("AAA", "BBB", p) for p in parts]))["BBB"]
    w, s, e, n = got
    assert w < e and s < n
    assert s == pytest.approx(south, abs=1e-3) and n == pytest.approx(north, abs=1e-3)
    assert e - w == pytest.approx(width, abs=2e-3)


def test_territory_bounds_without_the_eez_file(monkeypatch, tmp_path):
    monkeypatch.setattr(map_tools, "EEZ_PATH", tmp_path / "missing.parquet")
    assert map_tools.territory_bounds("NCL") is None


# --- the zoom reply (real built data) -------------------------------------------

@needs_data
def test_zoom_to_new_caledonia_frames_it_and_names_it():
    from backend.services.chat import answer

    r = answer("zoom to New Caledonia", None)
    assert "New Caledonia" in r["reply"] and "France" in r["reply"]
    actions = [c["action"] for c in r["commands"]]
    # 5 Dec: frame first, then highlight France without moving the map (keepView)
    assert actions == ["zoomTo", "selectCountry"]
    assert r["commands"][1] == {"action": "selectCountry", "country": "FRA", "keepView": True}
    west, south, east, north = r["commands"][0]["bounds"]
    assert 150 < west < east < 175 and -30 < south < north < -10  # the Coral Sea, not Europe


@needs_data
def test_zoom_to_a_sovereign_is_unchanged():
    from backend.services.chat import answer

    r = answer("zoom to Fiji", None)
    assert r["reply"].startswith("Zoomed to Fiji")
    assert [c["action"] for c in r["commands"]] == ["zoomTo", "selectCountry"]
    assert r["commands"][0] == {"action": "zoomTo", "country": "FJI"}


@needs_data
def test_help_names_the_real_country_box():
    from backend.services.chat import answer

    r = answer("How do I filter by country?", None)
    assert '"Find a country" box' in r["reply"] and "Country box" not in r["reply"].replace('"Find a country" box', "")


# --- frontend wiring (static) ---------------------------------------------------

def test_new_question_replaces_a_pending_one():
    assert "pending.controller.abort()" in AGENTS_JS
    assert "Stopped: you asked a new question." in AGENTS_JS
    assert "if (send.disabled) return" not in AGENTS_JS
    assert "question.length < 2 || send.disabled" not in AGENTS_JS


def test_greeting_shows_how_to_help():
    for text in ('\\"Find a country\\"', "Upload dataset (GeoJSON only)", "Zoom to Fiji", "How do I ...?"):
        assert text in AGENTS_JS, text
    assert "list(GREETING_HOW_TO)" in AGENTS_JS


def test_bounds_zoom_waits_for_the_country_fit():
    assert "async function zoomTo(cmd)" in COMMANDS_JS
    assert "await pending" in COMMANDS_JS and "nationalViewSettled = waitForNationalView()" in COMMANDS_JS
    assert 'addEventListener("nationalview"' in COMMANDS_JS
