"""Property 6 for build_catalogue (data-ingestion design.md, Correctness Properties)."""
from hypothesis import given, settings

from backend.core.schema import Dataset
from backend.services.sources import ScheduleRow, build_catalogue
from backend.tests.sources_strategies import catalogue_inputs


# Feature: data-ingestion, Property 6: Schedule fields pass through
@settings(max_examples=200, deadline=None)
@given(catalogue_inputs())
def test_schedule_fields_pass_through(inputs):
    """**Validates: Requirements 3.5, 8.2**"""
    manifest, rows, today = inputs
    schedule = [ScheduleRow(**row) for row in rows]

    sources = build_catalogue(manifest, schedule, today)["sources"]
    by_id = {s["id"]: s for s in sources}
    assert set(by_id) == {row["id"] for row in rows}

    for row in rows:
        entry = by_id[row["id"]]
        assert entry["label"] == row["label"]
        assert entry["release_week"] == row["release_week"]
        expected_date = row["release_date"].isoformat() if row["release_date"] else None
        assert entry["release_date"] == expected_date
        assert entry["licence"] == row["licence"]
        assert entry["citation"] == row["citation"]
        assert entry["region_type"] == Dataset.REGION_TYPE[row["id"]]
