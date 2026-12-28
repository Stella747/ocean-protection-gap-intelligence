"""Tests for the Report notices (spec reports, task 1.2).

Validates: Requirements 4.2, 4.3, 4.4, 4.5, 4.6 of spec reports.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from backend.services.reports import notices

ROOT = Path(__file__).resolve().parents[2]
STATS_FILE = ROOT / "data" / "processed" / "country_stats.json"
needs_stats = pytest.mark.skipif(not STATS_FILE.is_file(), reason="country_stats.json not built")


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def stats() -> dict:
    return json.loads(STATS_FILE.read_text(encoding="utf-8"))


def test_banner_equals_the_page_and_the_contract():
    html = squash(re.sub(r"<[^>]+>", " ", (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")))
    contracts = squash((ROOT / "docs" / "contracts.md").read_text(encoding="utf-8"))
    assert notices.BANNER in html
    assert notices.BANNER.rstrip(".") in contracts.replace('"', "")


def test_eez_citation_and_licence_equal_the_frontend_constants():
    js = (ROOT / "frontend" / "js" / "citations.js").read_text(encoding="utf-8")
    assert re.search(r'EEZ_CITATION = "([^"]+)"', js).group(1) == notices.EEZ["citation"]
    assert re.search(r'EEZ_LICENCE = "([^"]+)"', js).group(1) == notices.EEZ["licence"]


@needs_stats
def test_sources_listed_are_the_ones_behind_the_figures():
    from backend.services import sources as sources_service

    s = stats()
    n = notices.build_notices(s)
    ids = [x["id"] for x in n["sources"]]
    schedule = {r.id: r for r in sources_service.load_schedule()}
    released = [d for d in s["config"]["important"]["datasets"]
                if schedule[d].release_week is not None and schedule[d].release_week <= s["week"]]
    # week 3: EBSA and IMMA; week 4 adds KBA; ISRA and GFW have no data yet
    assert ids == ["EEZ", "WDPA", "MPATLAS"] + released and "IMMA" in ids and "EBSA" in ids
    by = {x["id"]: x for x in n["sources"]}
    assert "Protected Planet" in by["WDPA"]["citation"] and "mpatlas.org" in by["MPATLAS"]["citation"]
    assert "IUCN-IMMA" in by["IMMA"]["citation"] and "non-commercial" in by["IMMA"]["licence"]
    # not_recorded names exactly the listed sources whose licence or citation is null in sources.json
    for sid in ids:
        if sid != "EEZ":
            recorded = bool(schedule[sid].licence and schedule[sid].citation)
            assert (sid in n["not_recorded"]) == (not recorded), sid
    assert "EBSA" in n["not_recorded"] and "WDPA" not in n["not_recorded"]
    assert n["imma_derived"] is True and "IUCN-IMMA" in n["imma_note"]


@needs_stats
def test_method_and_definitions_come_from_the_statistics_file():
    s = stats()
    n = notices.build_notices(s)
    assert n["method"] == s["notes"] and any("Proposed WDPA" in m for m in n["method"])
    assert "full, high" in n["highly_protected_definition"] and "proposed definition" in n["highly_protected_definition"]
    assert n["banner"] == notices.BANNER and "Derived statistics only" in n["contains"]
    # pressure: "not available" until scripts/build_pressure.py fills the stats (30 Nov), then the method
    if any(c.get("pressure_level") for c in s["countries"].values()):
        assert "Global Fishing Watch" in n["pressure"] and "per 1,000 km2" in n["pressure"]
    else:
        assert "5 December 2026" in n["pressure"]


@needs_stats
def test_week_one_statistics_have_no_important_sources():
    s = stats()
    s["week"] = 1
    n = notices.build_notices(s)
    assert [x["id"] for x in n["sources"]] == ["EEZ", "WDPA", "MPATLAS"] and n["imma_derived"] is False


@needs_stats
def test_gap_note_only_when_gaps_are_included():
    assert notices.build_notices(stats(), gaps=False)["gap_note"] is None
    assert "twice" in notices.build_notices(stats(), gaps=True)["gap_note"]


def test_missing_config_falls_back_without_error():
    n = notices.build_notices({"week": 3, "notes": []})
    assert n["highly_protected_definition"] == notices.HIGHLY_PROTECTED_FALLBACK
    assert [s["id"] for s in n["sources"]][:3] == ["EEZ", "WDPA", "MPATLAS"]
