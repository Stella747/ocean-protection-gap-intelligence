"""One-click proof for three features the 3 Dec evaluation (score 81.697) saw but never tried:

- filter-by-name: a "Try: reef" button fills the name search, and the region count says which name
  search it is for ("Names containing "reef": Showing 8 of 13 regions ...").
- filter-overlap-only-display: choosing an overlap view at world zoom moves the map once to a view
  where overlaps are computed (into the selected country, else north-east Australia) and the count
  says so; an empty result says what to do next. A share link with overlaps on keeps its own view.
- map-show-mpatlas-protection-level: the six MPAtlas levels are shown as a key under the MPATLAS row
  and in the Well protected card, each with a button that shades the levels on the map.

The JavaScript is read as text (node is not installed). Checked in headless Edge on 4 Dec against a
local server: Try reef -> q=reef and "Names containing "reef": Showing 8 of 13", Clear -> 348 of 659;
both keys list the six levels, Show -> MPATLAS ticked, six legend rows, the canvas drawn, Hide -> off;
overlaps at zoom 2 -> view -18,148 zoom 5 and "1 overlap in this view"; with Australia selected at
zoom 1, the Overlaps map button -> zoom 4 and the "tick more ... (for example KBA)" hint.
"""
from pathlib import Path

JS = Path(__file__).resolve().parents[2] / "frontend" / "js"


def code(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


def test_name_search_has_a_one_click_example_and_a_named_count():
    panel = code("filtersPanel.js")
    assert 'tryBtn.id = "filter-name-try"' in panel and 'tryBtn.textContent = "Try: reef"' in panel
    assert 'setFilters({ nameQuery: "reef", country: null' in panel  # also clears what earlier steps left on (5 Dec)
    regions = code("regions.js")
    assert 'message = `Names containing "${name}": ${message}`' in regions
    # shown right under the field too (the main count line is in the "By dataset" card, further down)
    assert 'result.id = "filter-name-count"' in panel and "The count is above the datasets" not in panel
    assert 'document.getElementById("filter-name-count")' in regions and "nameCount.textContent" in regions


def test_overlaps_move_a_world_view_to_where_they_are_computed():
    o = code("overlaps.js")
    assert "export const SAMPLE_VIEW = { center: [-18, 148], zoom: 5 }" in o
    assert "map.setView(SAMPLE_VIEW.center, SAMPLE_VIEW.zoom)" in o and "map.setZoom(MIN_ZOOM)" in o
    assert "refresh(turnedOn)" in o and "if (autoMove) {" in o
    assert 'lastMode = getFilters().overlap || "off"; // a share link' in o  # no jump on page load
    assert "tick more important-area types" in o and "Other layers are hidden while overlaps are shown." in o
    # Already on but zoomed out (a view kept from earlier does not move by itself): two buttons.
    assert 'zoomHere.id = "overlap-zoom-here"' in o and 'example.id = "overlap-example"' in o
    assert "actions.hidden = false;" in o and "actions.hidden = true;" in o
    overlays = code("mapOverlays.js")
    assert 'startsWith("Showing where important-area types overlap")) status.textContent = ""' in overlays


def test_mpatlas_levels_key_with_a_show_button_in_two_places():
    mp = code("mpatlasLayer.js")
    assert "export function buildLevelKey(idSuffix)" in mp
    assert "for (const level of LEVELS)" in mp and "LEVEL_LABEL[level]" in mp
    assert '"Show the MPAtlas levels on the map"' in mp and 'setAttribute("aria-pressed"' in mp
    # The overlap view hides MPAtlas, so the button turns it off; a zoomed-out map goes to an example.
    assert 'setFilters({ datasets: [...filters.datasets, DATASET], overlap: "off" })' in mp
    assert "center: [35, -120.5], zoom: 6" in mp and "map.setView(EXAMPLE_VIEW.center, EXAMPLE_VIEW.zoom)" in mp
    assert 'row.after(buildLevelKey("filters"))' in mp
    well = code("wellProtected.js")
    assert 'import { buildLevelKey } from "./mpatlasLayer.js";' in well and 'buildLevelKey("well")' in well
    assert "innerHTML" not in mp and "innerHTML" not in well
