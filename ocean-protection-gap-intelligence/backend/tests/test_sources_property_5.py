"""Property 5 for build_catalogue (data-ingestion design.md, Correctness Properties)."""
import json

from hypothesis import given, settings, strategies as st

from backend.services.sources import ScheduleRow, build_catalogue
from backend.tests.sources_strategies import catalogue_inputs

ENTRY_KEYS = {
    "id", "label", "region_type", "release_week", "release_date",
    "state", "record_count", "licence", "citation",
}

# Long, distinctive, JSON-safe (no escaping) strings; longer than any generated label/citation.
_leak = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_/", min_size=40, max_size=80)
_paths = st.lists(_leak.map(lambda s: "LEAKPATH_" + s), min_size=1, max_size=3, unique=True)
_commit = _leak.map(lambda s: "LEAKCOMMIT_" + s)


# Feature: data-ingestion, Property 5: Manifest details are not leaked and built_at is unchanged
@settings(max_examples=200, deadline=None)
@given(catalogue_inputs(), _paths, _commit)
def test_manifest_details_not_leaked_and_built_at_unchanged(inputs, paths, commit):
    """**Validates: Requirements 2.4, 5.1, 5.4**"""
    manifest, rows, today = inputs
    manifest["inputs"] = list(paths)
    manifest["git_commit"] = commit
    # Also plant the paths inside every dataset entry that is a dict.
    for entry in manifest["datasets"].values():
        if isinstance(entry, dict):
            entry["inputs"] = list(paths)
            entry["git_commit"] = commit
    schedule = [ScheduleRow(**row) for row in rows]

    result = build_catalogue(manifest, schedule, today)
    text = json.dumps(result, default=str)

    for planted in [*paths, commit]:
        assert planted not in text

    assert set(result) == {"built_at", "sources"}
    for entry in result["sources"]:
        assert set(entry) == ENTRY_KEYS

    built_at = manifest["built_at"]
    assert result["built_at"] == (built_at if isinstance(built_at, str) else None)
