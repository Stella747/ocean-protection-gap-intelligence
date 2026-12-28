"""Protection timeline page contract: the card, the slider, the map layers and the caveats.

The JavaScript and HTML are read as text, like the other *_frontend_contract tests; behaviour was
checked in headless Edge (see docs/status.md).
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def read(*parts):
    return (FRONTEND.joinpath(*parts)).read_text(encoding="utf-8")


def code(name):
    return re.sub(r"//.*", "", read("js", name))  # comments removed


HTML = read("index.html")
TIMELINE = code("timeline.js")
YEAR = code("timelineYear.js")
WDPA = code("wdpaFull.js")
MPATLAS = code("mpatlasLayer.js")


def test_the_card_is_on_the_explore_tab_once_and_started():
    assert HTML.count('id="timeline-panel"') == 1
    assert HTML.index('id="tabpanel-explore"') < HTML.index('id="timeline-panel"') < HTML.index('id="tabpanel-data"')
    app = read("app.js")
    assert app.count("initTimeline();") == 1 and 'from "./js/timeline.js"' in app


def test_the_slider_is_a_labelled_keyboard_range_with_a_spoken_year():
    assert 'slider.type = "range"' in TIMELINE and 'sliderLabel.htmlFor = "timeline-year"' in TIMELINE
    assert '"aria-valuetext"' in TIMELINE  # a screen reader hears the year, not the step number
    assert 'play.setAttribute("aria-pressed"' in TIMELINE
    assert 'setAttribute("role", "status")' in TIMELINE
    assert "mapRow" in TIMELINE and 'mapBox.type = "checkbox"' in TIMELINE


def test_all_text_is_set_without_markup_strings():
    for js in (TIMELINE, YEAR):
        assert "innerHTML" not in js and "insertAdjacentHTML" not in js
    assert "createElementNS" in TIMELINE and ".textContent" in TIMELINE


def test_the_caveats_are_always_on_screen():
    full = read("js", "timeline.js")
    assert "not on the timeline" in full.lower() or "Not on the timeline" in full  # sites with no recorded year
    assert "not a historical map" in full.lower()
    assert "Today's boundaries" in full
    assert "high seas are not included" in full  # world scope
    # the build writes the same cautions into the notes the panel lists
    build = (Path(__file__).resolve().parents[2] / "scripts" / "build_timeline.py").read_text(encoding="utf-8")
    assert "not when protection began to be enforced" in build and "not a historical map" in build


def test_the_year_is_shared_not_stored():
    assert "export function setTimelineYear" in YEAR and "export function visibleInYear" in YEAR
    assert "localStorage" not in YEAR + TIMELINE and "setFilters({ year" not in TIMELINE  # not saved, not in links
    assert "Number.isInteger(siteYear) && siteYear <= filterYear" in YEAR  # no year = not placed on the timeline


def test_both_map_layers_follow_the_year_and_keep_old_layer_files_whole():
    for js in (WDPA, MPATLAS):
        assert "YEAR_EVENT" in js and "applyYear(" in js and "reportMapLayer(" in js
        assert "hasYears ? getTimelineYear() : null" in js  # a layer file without years is never hidden
        assert "showYear();" in js  # a layer built after the slider moved starts at its year
    assert "layer.eachLayer" in YEAR and "shape._timelineShown" in YEAR  # only changed shapes are restyled


def test_play_stops_at_the_end_and_restarts_from_the_beginning():
    assert "nextIndex(index, data.years.length)" in TIMELINE
    assert "if (index >= data.years.length - 1) setIndex(0, true)" in TIMELINE
    assert "clearInterval(timer)" in TIMELINE


def test_it_asks_only_the_timeline_endpoint_and_handles_the_failures():
    assert "/stats/timeline" in TIMELINE
    for text in ("has not been built yet", "no timeline figures for this country", "could not be loaded"):
        assert text in TIMELINE


def test_the_styles_exist():
    css = read("styles.css")
    for cls in (".timeline-slider", ".timeline-line", ".timeline-marker", ".timeline-svg"):
        assert cls in css


def test_the_notes_shown_to_visitors_use_no_internal_names():
    root = Path(__file__).resolve().parents[2]
    build = (root / "scripts" / "build_timeline.py").read_text(encoding="utf-8")
    notes = build[build.index('"notes": ['):build.index("last = len(checkpoints)")]
    built = (root / "data" / "processed" / "timeline.json").read_text(encoding="utf-8")
    for text in (notes, built[built.index('"notes"'):]):
        for internal in ("undated_km2", "protected_all_km2", "country_stats.json", "_km2"):
            assert internal not in text, internal


def test_the_change_is_visible_from_far_out():
    """7 Dec: at world zoom one site is about a pixel wide, so the slider looked dead."""
    assert "export function boosted" in YEAR and "shape._timelineActive" in YEAR  # bolder sites while a year applies
    assert "boosted(base(feature), true)" in MPATLAS  # MPAtlas keeps its fill: the level is shown by the fill
    assert "(active ? boosted(base(feature)) : base(feature))" in WDPA
    assert 'badge.setAttribute("aria-hidden", "true")' in TIMELINE and "map.getContainer().append(badge)" in TIMELINE
    assert "showExampleOnce()" in TIMELINE and "EXAMPLE_VIEW" in TIMELINE and "zoomedForExample" in TIMELINE
    # a person's first slider move or Play goes to the example; the tour's own calls do not
    assert TIMELINE.count("showExampleOnce();") == 2
    assert "timelineControl.setYear = (year) => {" in TIMELINE
    css = read("styles.css")
    assert ".timeline-badge" in css
