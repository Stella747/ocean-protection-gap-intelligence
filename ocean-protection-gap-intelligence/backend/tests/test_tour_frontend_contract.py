"""Guided tour contract. JavaScript and HTML are read as text, like the other *_frontend_contract
tests; the walk-through was checked in headless Edge (see docs/status.md)."""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def read(*parts):
    return FRONTEND.joinpath(*parts).read_text(encoding="utf-8")


HTML = read("index.html")
JS = read("js", "tour.js")
CODE = re.sub(r"//.*", "", JS)


def test_it_starts_only_when_clicked():
    assert 'data-start="tour"' in HTML and "Take the 2-minute tour" in HTML and "starts only when you click" in HTML
    tabs = read("js", "tabs.js")
    assert 'step === "tour"' in tabs and '"starttour"' in tabs
    assert 'window.addEventListener("starttour"' in CODE
    app = read("app.js")
    assert app.count("initTour();") == 1 and "startTour()" not in app  # no automatic start
    assert 'new CustomEvent("starttour")' in read("js", "priorityPanel.js")  # the card's own button


def test_six_steps_and_every_figure_is_looked_up():
    assert "STEP_COUNT = 6" in CODE
    for fact in ("world_from_pct", "world_to_pct", "biggest_gap_country", "high_pressure_low_protection_count",
                 "top_pressure_gap_country", "world_undated_km2"):
        assert fact in CODE, fact
    for step in ("growth", "gap", "pressure", "spotlight", "care", "explore"):
        assert f'id: "{step}"' in CODE and f"async {step}(" in CODE, step
    # no hand-typed figures in the captions: no digit followed by % or km
    captions = "\n".join(re.findall(r"text: .*", CODE))
    assert not re.search(r"\d+(\.\d+)?%|\d[\d,]* km", captions)


def test_the_tour_drives_existing_controls_only():
    assert 'executeCommand({ action: "selectCountry"' in CODE
    assert "timelineControl" in CODE and "setFilters(" in CODE
    timeline = read("js", "timeline.js")
    assert "export const timelineControl" in timeline and "timelineControl.ready = true" in timeline


def test_a_dialog_with_keyboard_exit_focus_and_a_live_caption():
    assert 'setAttribute("role", "dialog")' in CODE and 'setAttribute("aria-label", "Guided tour")' in CODE
    assert 'event.key === "Escape"' in CODE and 'removeEventListener("keydown"' in CODE
    assert "title.focus()" in CODE and "opener.focus()" in CODE
    assert '"aria-live", "polite"' in CODE
    assert "prefers-reduced-motion" in CODE  # no animation for people who ask for none
    assert "innerHTML" not in JS and "insertAdjacentHTML" not in JS


def test_closing_takes_the_year_off_the_map_and_missing_data_is_said():
    close = CODE[CODE.index("export function closeTour"):CODE.index("export async function startTour")]
    assert "timelineControl.off()" in close and "bar.remove()" in close
    for text in ("have not been built yet", "could not load its figures"):
        assert text in CODE


def test_the_caveats_are_in_the_steps():
    for text in ("designation years", "AIS fishing hours", "not a recommendation", "ranked in thirds"):
        assert text in JS
    css = read("styles.css")
    for cls in (".tour-bar", ".tour-title", ".tour-segment", ".tour-buttons"):
        assert cls in css
