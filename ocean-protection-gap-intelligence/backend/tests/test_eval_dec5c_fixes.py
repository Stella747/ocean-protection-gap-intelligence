"""Fixes from the third 5 Dec evaluation (score 96.97).

- chat-manipulates-filters: "show EBSA gaps instead of KBA" answered "I could not find a country
  called 'instead'"; "instead of" / "rather than" now name the dataset to drop.
- "GFW has no data yet: the newest release is week 4" was said while the fishing layer was built;
  the warning is skipped for GFW when the fishing grid file exists.

No network, no AWS.
"""
import pytest

from backend.services import chat, fishing_grid
from backend.services.chat import rules


@pytest.mark.parametrize("question", ["show EBSA gaps instead of KBA", "show EBSA gaps rather than KBA",
                                      "Show EBSA gaps instead of KBAs"])
def test_instead_of_picks_the_first_dataset_for_gaps(question):
    out = chat.answer(question, None)
    assert out["intent"] == "show_gaps", question
    assert "instead" not in out["reply"] and "could not find" not in out["reply"]
    gap = next(c for c in out["commands"] if c["action"] == "setGapMode")
    assert gap["enabled"] is True and gap.get("types") == ["EBSA"]


def test_instead_of_swaps_dataset_filters():
    out = chat.answer("show EBSA instead of KBA", {"datasets": ["MPA", "KBA"]})
    assert out["intent"] == "filter_datasets"
    shown = next(c for c in out["commands"] if c["action"] == "setFilters")["filters"]["datasets"]
    assert "KBA" not in shown and "EBSA" in shown and "MPA" in shown
    assert out["reply"].startswith("Hiding KBA")


def test_replaced_datasets_helper():
    assert rules._replaced_datasets(["show", "ebsa", "instead", "of", "kba"]) == ["KBA"]
    assert rules._replaced_datasets(["show", "ebsa", "gaps"]) == []


def test_no_false_gfw_warning_when_the_grid_exists(monkeypatch, tmp_path):
    grid = tmp_path / "fishing_grid_2024.parquet"
    grid.write_bytes(b"")
    monkeypatch.setattr(fishing_grid, "grid_path", lambda: grid)
    out = chat.answer("show the fishing layer", None)
    assert "no data yet" not in out["reply"]


# --- session-filters-persist-reload (fail, trial 1; not reproduced here) -----------------
# A recent copy of the view in localStorage is read on a reload when the tab's copy is missing.
# Checked in headless Edge on 5 Dec: with sessionStorage cleared and the address reset before the
# reload, "Important" stayed off. JavaScript is read as text (node is not installed).

def test_reload_falls_back_to_a_recent_local_copy():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "shareLink.js").read_text(encoding="utf-8")
    assert "LOCAL_KEY" in src and "LOCAL_MAX_AGE_MS" in src
    assert "savedHash() || recentLocalHash()" in src
