"""Contract tests: registry, schedule file and committed Manifest agree.

Validates: Requirements 3.1, 8.1, 8.2
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.core.registry import REGISTRY
from backend.services.sources import SCHEDULE_PATH, load_schedule

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
COMMITTED_MANIFEST = SOLUTION_ROOT / "data" / "processed" / "manifest.json"
IMMA_CITATION = (
    "IUCN MMPATF (2025) Global Dataset of Important Marine Mammal Areas (IUCN-IMMA)."
)


def _schedule_by_id() -> dict:
    return {row.id: row for row in load_schedule(SCHEDULE_PATH)}


def test_real_sources_json_is_valid():
    rows = load_schedule(SCHEDULE_PATH)
    assert len(rows) > 0


def test_every_registry_id_in_schedule_with_same_week():
    schedule = _schedule_by_id()
    for spec in REGISTRY:
        assert spec.id in schedule, f"{spec.id} missing from sources.json"
        assert schedule[spec.id].release_week == spec.week, (
            f"{spec.id}: registry week {spec.week} != "
            f"sources.json release_week {schedule[spec.id].release_week}"
        )


def test_manifest_weeks_match_schedule():
    if not COMMITTED_MANIFEST.is_file():
        pytest.skip("committed manifest absent")
    with open(COMMITTED_MANIFEST, encoding="utf-8") as f:
        datasets = json.load(f).get("datasets", {})
    schedule = _schedule_by_id()
    for ds_id, entry in datasets.items():
        if ds_id not in schedule:
            continue
        assert entry.get("week") == schedule[ds_id].release_week, (
            f"{ds_id}: manifest week {entry.get('week')} != "
            f"schedule {schedule[ds_id].release_week}"
        )


def test_imma_citation_matches_decision_3():
    assert _schedule_by_id()["IMMA"].citation == IMMA_CITATION


# --- Licence and citation texts read from the WDPA and MPAtlas documents (20 Nov 2026) ---------

def test_wdpa_citation_and_licence_follow_the_required_template():
    row = _schedule_by_id()["WDPA"]
    cite = row.citation or ""
    for part in ("UNEP-WCMC and IUCN", "Protected Planet: The World Database on Protected Areas (WDPA)",
                 "[On-line]", "November 2026", "Cambridge, UK: UNEP-WCMC and IUCN", "protectedplanet.net"):
        assert part in cite, part
    licence = (row.licence or "").lower()
    assert "non-commercial" in licence and "no redistribution" in licence


def test_mpatlas_citation_and_licence_carry_the_required_elements():
    row = _schedule_by_id()["MPATLAS"]
    cite = row.citation or ""
    # MPAtlas terms: attribution, release month and year visible, link to mpatlas.org,
    # and the WDPA citation "[via MPAtlas, MM-YYYY]" because MPAtlas builds on WDPA.
    for part in ("Marine Conservation Institute", "MPAtlas [On-line]", "September 2026", "https://mpatlas.org",
                 "[via MPAtlas, 09-2026]", "UNEP-WCMC and IUCN"):
        assert part in cite, part
    assert "non-commercial" in (row.licence or "").lower()


def test_no_citation_text_is_invented_for_datasets_without_a_source_document():
    schedule = _schedule_by_id()
    # ISRA has its own source document since 7 Dec (the User Agreement PDF: required citation and terms)
    for ds_id in ("EBSA", "KBA", "GFW"):
        assert schedule[ds_id].licence is None and schedule[ds_id].citation is None, ds_id
