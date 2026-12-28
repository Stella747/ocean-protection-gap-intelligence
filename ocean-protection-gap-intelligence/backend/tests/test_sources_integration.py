"""Integration tests for GET /sources against the real committed Manifest.

Requirements 7.1, 7.2, 7.3, 8.3. Nothing writes the real `data/`.

How the real code is exercised:
- `get_sources` is called directly with a fixed `today` against a COPY of the
  real data/processed/manifest.json in a temporary working directory.
- `get_releases` (regions.py) only checks `releases/week{N}.parquet` with
  `is_file()` and reads `datasets` from the Manifest, so empty stand-in files
  with the real file names are enough; the large parquet files are not copied.
- The stats panel's "By dataset" list is built in the browser from the
  `dataset` property of the features returned by `/regions`, which come from
  the weekly snapshot parquet. The test reads only the `dataset` column of the
  real latest snapshot, read-only (no geometry), and skips when it is absent.
"""
from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from backend.api.routes import regions
from backend.api.routes.sources import get_sources
from backend.services import sources as svc

REAL_DATA = Path(__file__).resolve().parents[2] / "data" / "processed"
REAL_MANIFEST = REAL_DATA / "manifest.json"
TODAY = date(2026, 11, 20)

needs_manifest = pytest.mark.skipif(
    not REAL_MANIFEST.is_file(), reason="data/processed/manifest.json is not committed here"
)


def _setup_cwd(cwd: Path) -> Path:
    """Copy the real Manifest into cwd/data/processed and add stand-in snapshots."""
    processed = cwd / "data" / "processed"
    (processed / "releases").mkdir(parents=True)
    shutil.copyfile(REAL_MANIFEST, processed / "manifest.json")
    weeks = json.loads(REAL_MANIFEST.read_text(encoding="utf-8")).get("weeks", {})
    for n in weeks:
        # get_releases only checks existence of the file
        (processed / "releases" / f"week{n}.parquet").write_bytes(b"")
    return processed


@pytest.fixture
def real_manifest_cwd(in_tmp_cwd):
    _setup_cwd(in_tmp_cwd)
    return in_tmp_cwd


@needs_manifest
def test_catalogue_from_real_manifest_shape(real_manifest_cwd):
    body = get_sources(today=TODAY)
    manifest = json.loads(REAL_MANIFEST.read_text(encoding="utf-8"))
    assert body["built_at"] == manifest["built_at"]
    assert [s["id"] for s in body["sources"]] == ["WDPA", "EBSA", "IMMA", "KBA", "ISRA", "GFW", "MPATLAS"]
    for s in body["sources"]:
        if s["state"] == "available":
            assert s["record_count"] == manifest["datasets"][s["id"]]["rows"]
        else:
            assert s["record_count"] is None


@needs_manifest
def test_weekly_available_ids_equal_latest_release_datasets(real_manifest_cwd):
    """Requirement 7.1."""
    releases = regions.get_releases()
    assert releases["latest"] is not None
    latest = next(w for w in releases["weeks"] if w["week"] == releases["latest"])
    assert latest["datasets"], "latest week has no datasets in the Manifest"

    body = get_sources(today=TODAY)
    weekly_available = {
        s["id"] for s in body["sources"] if s["state"] == "available" and s["release_week"] is not None
    }
    assert weekly_available == set(latest["datasets"])


@needs_manifest
def test_mpatlas_available_but_not_in_any_weekly_snapshot(real_manifest_cwd):
    """Requirement 7.3: MPATLAS is a statistics-only source (no release week)."""
    body = get_sources(today=TODAY)
    mpatlas = next(s for s in body["sources"] if s["id"] == "MPATLAS")
    assert mpatlas["state"] == "available"
    assert mpatlas["release_week"] is None
    assert mpatlas["record_count"] and mpatlas["record_count"] > 0

    for week in regions.get_releases()["weeks"]:
        assert "MPATLAS" not in (week["datasets"] or [])


@needs_manifest
def test_stats_breakdown_ids_other_than_uploaded_are_available():
    """Requirement 7.2: dataset ids the map/stats breakdown shows are available sources.

    The breakdown comes from the `dataset` property of /regions features, i.e.
    the `dataset` column of the newest weekly snapshot (read-only, one column).
    """
    pq = pytest.importorskip("pyarrow.parquet")
    snapshots = sorted((REAL_DATA / "releases").glob("week*.parquet"))
    if not snapshots:
        pytest.skip("no weekly snapshot in data/processed/releases")
    column = pq.read_table(snapshots[-1], columns=["dataset"]).column("dataset")
    breakdown_ids = {v for v in column.unique().to_pylist() if v} - {"UPLOADED"}
    assert breakdown_ids, "snapshot has no dataset ids"

    manifest = svc.read_manifest(REAL_MANIFEST)
    body = svc.build_catalogue(manifest, svc.load_schedule(), TODAY)
    available = {s["id"] for s in body["sources"] if s["state"] == "available"}
    assert breakdown_ids <= available


def test_newer_wdpa_entry_keeps_one_entry_with_new_count_and_built_at(in_tmp_cwd):
    """Requirement 8.3: a newer load replaces the WDPA values, no duplicate entry."""
    processed = in_tmp_cwd / "data" / "processed"
    processed.mkdir(parents=True)
    path = processed / "manifest.json"

    def write(built_at: str, rows: int) -> None:
        path.write_text(
            json.dumps(
                {
                    "built_at": built_at,
                    "datasets": {"WDPA": {"week": 1, "status": "loaded", "rows": rows}},
                }
            ),
            encoding="utf-8",
        )

    write("2026-11-18T22:38:57+00:00", 17994)
    first = get_sources(today=TODAY)
    assert next(s for s in first["sources"] if s["id"] == "WDPA")["record_count"] == 17994

    write("2026-11-19T08:00:00+00:00", 18500)
    second = get_sources(today=TODAY)
    wdpa = [s for s in second["sources"] if s["id"] == "WDPA"]
    assert len(wdpa) == 1
    assert wdpa[0]["state"] == "available"
    assert wdpa[0]["record_count"] == 18500
    assert second["built_at"] == "2026-11-19T08:00:00+00:00"
    assert len({s["id"] for s in second["sources"]}) == len(second["sources"])
