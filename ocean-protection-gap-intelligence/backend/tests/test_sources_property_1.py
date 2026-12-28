"""Property 1 for build_catalogue (data-ingestion design.md, Correctness Properties)."""
from hypothesis import given, settings

from backend.services.sources import ScheduleRow, build_catalogue
from backend.tests.sources_strategies import catalogue_inputs


# Feature: data-ingestion, Property 1: One entry per scheduled source, in order
@settings(max_examples=200, deadline=None)
@given(catalogue_inputs())
def test_one_entry_per_scheduled_source_in_order(inputs):
    """**Validates: Requirements 1.3, 4.7, 5.4, 5.5, 8.3**"""
    manifest, rows, today = inputs
    schedule = [ScheduleRow(**row) for row in rows]

    sources = build_catalogue(manifest, schedule, today)["sources"]
    ids = [s["id"] for s in sources]

    # Exactly the schedule ids, none twice.
    assert len(ids) == len(set(ids))
    assert set(ids) == {row["id"] for row in rows}

    # Order: (release_week is None, release_week or 0, id).
    keys = [(s["release_week"] is None, s["release_week"] or 0, s["id"]) for s in sources]
    assert keys == sorted(keys)

    # No entry for a Manifest id that is not scheduled.
    scheduled = {row["id"] for row in rows}
    for manifest_id in manifest["datasets"]:
        if manifest_id not in scheduled:
            assert manifest_id not in ids
