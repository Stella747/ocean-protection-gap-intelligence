"""Property 4 for build_catalogue (data-ingestion design.md, Correctness Properties)."""
import copy

from hypothesis import given, settings
from hypothesis import strategies as st

from backend.services.sources import ScheduleRow, build_catalogue
from backend.tests.sources_strategies import catalogue_inputs


# Feature: data-ingestion, Property 4: Loaded data makes a source available on any date
@settings(max_examples=200, deadline=None)
@given(catalogue_inputs(), st.data(), st.integers(min_value=1, max_value=100000))
def test_loaded_data_makes_source_available(inputs, data, rows_count):
    """**Validates: Requirements 4.6, 8.1**"""
    manifest, rows, today = inputs
    schedule = [ScheduleRow(**row) for row in rows]
    target = data.draw(st.sampled_from([row["id"] for row in rows]))

    before = build_catalogue(manifest, schedule, today)["sources"]

    changed = copy.deepcopy(manifest)
    changed["datasets"][target] = {"status": "loaded", "rows": rows_count}
    after = build_catalogue(changed, schedule, today)["sources"]

    assert [s["id"] for s in after] == [s["id"] for s in before]
    for old, new in zip(before, after):
        if new["id"] == target:
            assert new["state"] == "available"
        else:
            assert new == old
