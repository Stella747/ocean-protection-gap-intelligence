"""Region badge on the map (8 Dec, evaluation map-user-defined-region): a custom region is named on the map.
JavaScript is read as text, like the other *_frontend_contract tests; the page was checked in headless Edge."""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
JS = (FRONTEND / "js" / "regionBadge.js").read_text(encoding="utf-8")
CODE = re.sub(r"//.*", "", JS)
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")


def test_the_badge_needs_a_name_and_two_or_more_countries():
    assert 'if (!name || codes.length < 2) return null;' in CODE
    assert "filters.regionName" in CODE and "filters.countries" in CODE


def test_it_lists_the_countries_and_how_many():
    assert "${name}: ${names.length} countries (${shown}${more})" in CODE
    assert "const MAX_NAMES = 6" in CODE and "and ${names.length - MAX_NAMES} more" in CODE


def test_it_changes_no_filter_and_draws_nothing():
    assert "setFilters" not in CODE and "L.geoJSON" not in CODE and "innerHTML" not in JS
    assert "subscribe(render)" in CODE and "render(getFilters())" in CODE


def test_the_button_opens_the_combined_figures():
    assert '"showtab"' in CODE and 'tab: "analyse"' in CODE and '"#compare-panel"' in CODE
    assert "Combined figures" in CODE
    assert 'badge.setAttribute("role", "status")' in CODE


def test_it_is_started_once_and_styled():
    assert APP.count("initRegionBadge();") == 1 and 'from "./js/regionBadge.js"' in APP
    for selector in (".region-badge {", ".region-badge[hidden]", ".region-badge-figures"):
        assert selector in CSS


def test_it_sits_below_the_timeline_badge():
    timeline = re.search(r"\.timeline-badge \{[^}]*top: (\d+)px", CSS, re.S)
    region = re.search(r"\.region-badge \{[^}]*top: (\d+)px", CSS, re.S)
    assert timeline and region and int(region.group(1)) > int(timeline.group(1)) + 24  # a row apart, no overlap
