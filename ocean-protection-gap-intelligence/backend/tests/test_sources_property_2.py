"""Property 2 for data-ingestion: availability and record count.

Code under test: build_catalogue and state_for in backend/services/sources.py.
"""
from datetime import date

from hypothesis import given, settings, strategies as st

from backend.services.sources import ScheduleRow, build_catalogue, state_for
from backend.tests.sources_strategies import (
    arbitrary_json,
    catalogue_inputs,
    manifest_entries,
    today_dates,
)


def _expect_available(entry) -> bool:
    """Independent oracle: loaded, and rows is a real int (not bool) above zero."""
    return (
        isinstance(entry, dict)
        and entry.get("status") == "loaded"
        and isinstance(entry.get("rows"), int)
        and not isinstance(entry.get("rows"), bool)
        and entry["rows"] > 0
    )


# Feature: data-ingestion, Property 2: Available means loaded with rows above zero, and the count is the rows
# **Validates: Requirements 1.4, 2.1, 2.6, 4.5, 6.5**
@settings(max_examples=200, deadline=None)
@given(data=catalogue_inputs())
def test_available_iff_loaded_with_rows_and_count_is_rows(data):
    manifest, rows, today = data
    schedule = [ScheduleRow(**r) for r in rows]
    datasets = manifest["datasets"]

    result = build_catalogue(manifest, schedule, today)  # must not raise

    assert len(result["sources"]) == len(schedule)
    for entry in result["sources"]:
        raw = datasets.get(entry["id"])
        if _expect_available(raw):
            assert entry["state"] == "available"
            assert entry["record_count"] == raw["rows"]
        else:
            assert entry["state"] != "available"
            assert entry["record_count"] is None


# Feature: data-ingestion, Property 2: Available means loaded with rows above zero, and the count is the rows
# **Validates: Requirements 1.4, 2.1, 2.6, 4.5, 6.5**
@settings(max_examples=200, deadline=None)
@given(
    entry=manifest_entries,
    release_date=st.one_of(st.none(), today_dates),
    today=today_dates,
)
def test_state_for_never_raises_and_matches_availability(entry, release_date, today):
    state = state_for(entry, release_date, today)
    assert (state == "available") == _expect_available(entry)


# Feature: data-ingestion, Property 2: Available means loaded with rows above zero, and the count is the rows
# **Validates: Requirements 1.4, 2.1, 2.6, 4.5, 6.5**
@settings(max_examples=100, deadline=None)
@given(data=catalogue_inputs(), bad_datasets=arbitrary_json)
def test_malformed_datasets_section_never_raises(data, bad_datasets):
    manifest, rows, today = data
    manifest = dict(manifest, datasets=bad_datasets)
    schedule = [ScheduleRow(**r) for r in rows]

    result = build_catalogue(manifest, schedule, today)

    for entry in result["sources"]:
        raw = bad_datasets.get(entry["id"]) if isinstance(bad_datasets, dict) else None
        assert (entry["state"] == "available") == _expect_available(raw)
        if entry["state"] != "available":
            assert entry["record_count"] is None
