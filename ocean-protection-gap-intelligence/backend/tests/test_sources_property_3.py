"""Property 3 for build_catalogue (data-ingestion design.md, Correctness Properties)."""
from hypothesis import given, settings

from backend.services.sources import ScheduleRow, build_catalogue
from backend.tests.sources_strategies import catalogue_inputs


def _is_available(entry) -> bool:
    """Independent restatement of availability: loaded with a positive integer row count."""
    return (
        isinstance(entry, dict)
        and entry.get("status") == "loaded"
        and isinstance(entry.get("rows"), int)
        and not isinstance(entry.get("rows"), bool)
        and entry["rows"] > 0
    )


# Feature: data-ingestion, Property 3: Every source has exactly one state, determined by availability and the date
@settings(max_examples=200, deadline=None)
@given(catalogue_inputs())
def test_every_source_has_exactly_one_state(inputs):
    """**Validates: Requirements 4.1, 4.2, 4.9, 5.6**"""
    manifest, rows, today = inputs
    schedule = [ScheduleRow(**row) for row in rows]
    release_dates = {row["id"]: row["release_date"] for row in rows}

    sources = build_catalogue(manifest, schedule, today)["sources"]

    for source in sources:
        state = source["state"]
        assert state in ("available", "awaiting", "announced")

        entry = manifest["datasets"].get(source["id"])
        release_date = release_dates[source["id"]]
        if _is_available(entry):
            assert state == "available"
        elif release_date is None or release_date <= today:
            assert state == "awaiting"
        else:
            assert state == "announced"
