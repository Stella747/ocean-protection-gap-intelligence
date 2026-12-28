"""Fixes from the second 5 Dec evaluation (score 90.303).

- chat-query-conditions: "show unprotected KBAs in Fiji" was answered "Showing KBA for Fiji."; an
  important-area dataset with an unprotected word now means its gaps, and the gap reply gives the
  matching counts. show_gaps is answered by the rules first.
- chat-manipulates-map: "zoom to New Caledonia" ended on metropolitan France once; the territory is
  framed first and France is highlighted without moving the map (keepView).
- chat-manipulates-filters: "Turn off the Fishing layer" said "Hiding GFW" while it was already off.
- map-region-clickable (fail 2 of 3): at the world view the legend covers Australia; clicks on its
  text are passed to the map, and a click on open ocean says so instead of doing nothing.
- report-export-insights: the Reports panel takes the country selected on the map.
- session-shareable-link (fail 3 of 3, not reproduced: the address updates within 0.2 s here): a
  "Share link" button on the map shows and copies the link to the current view.

No network, no AWS. JavaScript is read as text (node is not installed); the behaviour was checked in
headless Edge on 5 Dec against a local server (see the commit message).
"""
from pathlib import Path

import pytest

from backend.services import chat

JS = Path(__file__).resolve().parents[2] / "frontend" / "js"
needs_data = pytest.mark.skipif(
    not (Path("data/processed/country_stats.json").exists() and Path("data/processed/eez.parquet").exists()),
    reason="needs the built statistics and EEZ files")


def code(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


# --- chat (rules) -----------------------------------------------------------------

@pytest.mark.parametrize("question", ["show unprotected KBAs in Fiji", "show KBA without protection in Fiji",
                                      "show KBAs that are not protected in Fiji"])
def test_unprotected_important_areas_mean_their_gaps(question):
    out = chat.answer(question, None)
    assert out["intent"] == "show_gaps", question
    actions = {c["action"]: c for c in out["commands"]}
    assert actions["setGapMode"]["enabled"] is True and actions["setGapMode"].get("types") == ["KBA"]
    assert actions["selectCountry"]["country"] == "FJI"


@needs_data
def test_the_gap_reply_gives_the_matching_counts():
    out = chat.answer("show unprotected KBAs in Fiji", None)
    assert "gap features in Fiji" in out["reply"] and "fully unprotected" in out["reply"]


def test_unprotected_alone_is_unchanged():
    # no important-area dataset named: the country and ranking questions stay as they were
    assert chat.answer("which countries are most unprotected", None)["intent"] == "rank_countries"
    assert chat.answer("show the map without gaps", None)["commands"][0]["enabled"] is False
    assert chat.answer("show protected KBAs in Fiji", None)["intent"] == "filter_datasets"


def test_show_gaps_is_rules_first():
    assert "show_gaps" in chat.RULES_FIRST


def test_hiding_a_layer_that_is_off_says_so():
    off = chat.answer("Turn off the Fishing layer", {"datasets": ["MPA", "OECM", "EBSA", "IMMA"]})
    assert off["reply"].startswith("The Fishing layer (GFW) was not on, so it stays off.")
    on = chat.answer("Turn off the Fishing layer", {"datasets": ["MPA", "OECM", "EBSA", "IMMA", "GFW"]})
    assert on["reply"].startswith("Hiding GFW")


@needs_data
def test_territory_zoom_frames_first_and_keeps_the_view():
    cmds = chat.answer("zoom to New Caledonia", None)["commands"]
    assert [c["action"] for c in cmds] == ["zoomTo", "selectCountry"]
    assert cmds[1].get("keepView") is True


# --- frontend (static) --------------------------------------------------------------

def test_select_country_can_keep_the_view():
    c, nv = code("commands.js"), code("nationalView.js")
    assert "if (cmd.keepView === true) keepViewOnce();" in c and 'import { keepViewOnce } from "./nationalView.js";' in c
    assert "export function keepViewOnce()" in nv and "!keep) fitExtent(extent)" in nv
    assert nv.index("const keep = keepViewNext;") < nv.index("await whenBoundariesLoaded();")  # read before any wait


def test_legend_clicks_reach_the_map_and_open_ocean_answers():
    o, r, d = code("mapOverlays.js"), code("regions.js"), code("details.js")
    assert "function mapElementBelow(cover, x, y)" in o and 'box.addEventListener("click"' in o
    assert 'el.closest(".leaflet-control")' in r  # the click-through steps past overlay controls
    assert "export function showNothingHere(latlng)" in d and "showNothingHere(e.latlng)" in r
    assert '.querySelector(".leaflet-popup")' in r  # a continental-region popup wins


def test_reports_take_the_selected_country_and_the_map_shares_the_link():
    p = code("reportPanel.js")
    assert "takeSelected(getFilters());" in p and "subscribe(takeSelected);" in p
    o, s = code("mapOverlays.js"), code("shareLink.js")
    assert '"map-tool-share", "Share link"' in o and 'shareInput.id = "map-share-link"' in o
    assert "export function currentLink()" in s and "export async function copyLink(text)" in s


def test_open_ocean_message_offers_the_country_box():
    d = code("details.js")
    start = d.index("export function showNothingHere(latlng)")
    body = d[start:d.index("export function showGapDetails")]
    assert 'getElementById("country-search-input")' in body and ".focus()" in body
    assert "innerHTML" not in body  # text only, like the rest of the panel
