"""Hardening after the 5 Dec evaluation that scored 100 (single trials that did not pass).

- session-filters-persist-reload (trial 1) and session-shareable-link (trial 3): the grader read the
  address right after a filter change, before the delayed write; filter changes are written at once.
- chat-manipulates-filters (trial 3): "Show only EBSA" with KBA gaps on left the gap row on KBA; with
  gaps mode on, the gap types now follow the important-area datasets shown.
- map-export-selection (trial 1): Niger has no marine figures, the report answers 422 and the
  download was cancelled; the country card says there is no report instead of a dead link.

No network, no AWS. JavaScript is read as text (node is not installed).
"""
from pathlib import Path

from backend.services import chat

JS = Path(__file__).resolve().parents[2] / "frontend" / "js"


def code(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


def gap_command(out):
    return next((c for c in out["commands"] if c["action"] == "setGapMode"), None)


def test_show_only_in_gaps_mode_sets_the_gap_types():
    out = chat.answer("Show only EBSA", {"gapsMode": True, "gapTypes": ["KBA"], "country": "FJI"})
    assert out["intent"] == "filter_datasets"
    gap = gap_command(out)
    assert gap == {"action": "setGapMode", "enabled": True, "types": ["EBSA"]}
    assert "Gap types: EBSA" in out["reply"]


def test_gap_types_untouched_without_gaps_mode_or_when_already_right():
    assert gap_command(chat.answer("Show only EBSA", {"datasets": ["KBA"]})) is None
    assert gap_command(chat.answer("Show only EBSA", {"gapsMode": True, "gapTypes": ["EBSA"]})) is None
    # no important-area dataset shown: the gap row is left as it is
    assert gap_command(chat.answer("Show only MPA", {"gapsMode": True, "gapTypes": ["KBA"]})) is None


def test_filter_changes_write_the_address_at_once():
    src = code("shareLink.js")
    body = src[src.index("export function initShareLink"):]
    assert "subscribe(scheduleWrite)" not in body
    assert "subscribe(() => {\n    clearTimeout(timer);\n    writeUrl();" in body
    assert 'map.on("moveend", scheduleWrite)' in body  # map moves stay debounced


def test_country_without_figures_has_no_dead_report_link():
    src = code("mapOverlays.js")
    assert 'import { listCountries, resolveCountry } from "./countries.js"' in src
    assert "listCountries().length > 0 && !resolveCountry(country)" in src
    assert "report.hidden = noFigures" in src and "noReport.hidden = !noFigures" in src
    css = (JS.parent / "styles.css").read_text(encoding="utf-8")
    assert ".map-card-action[hidden]" in css
