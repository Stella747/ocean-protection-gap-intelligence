"""Tests for query_engine.data_access (knowledge-and-agent task 1.2).

Validates: Requirements 1.6, 1.7, 1.8 of spec knowledge-and-agent.
All files live in a temporary working directory; the real data/ is never touched.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import pytest
from fastapi import HTTPException
from shapely.geometry import Point

from backend.api.routes import country_stats, gaps, regions
from backend.services.query_engine import data_access as da

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def fresh_caches():
    def clear():
        for fn in (da.load_release_attributes, da.load_gaps, da.load_country_stats,
                   da.territories_by_sovereign, regions._load_attributes, regions._load_bounds):
            fn.cache_clear()

    clear()
    yield
    clear()


def test_missing_files_raise_data_not_built_with_path_and_hint(in_tmp_cwd):
    with pytest.raises(da.DataNotBuilt) as e:
        da.load_release_attributes(3)
    assert str(e.value) == f"{Path('data/processed/releases/week3.parquet')} not found - run 'python scripts/build_data.py' first"
    with pytest.raises(da.DataNotBuilt) as e:
        da.load_gaps(3)
    assert "build_gaps.py" in str(e.value) and "week3.parquet" in str(e.value)
    with pytest.raises(da.DataNotBuilt) as e:
        da.newest_gap_week()
    assert str(e.value).startswith("no gap files in ") and "build_gaps.py" in str(e.value)
    with pytest.raises(da.DataNotBuilt) as e:
        da.load_country_stats()
    assert "build_stats.py" in str(e.value)


def test_routes_turn_data_not_built_into_the_same_503s(in_tmp_cwd):
    for call in (lambda: regions._load_attributes(3), lambda: gaps._gap_frame(3), lambda: gaps._gap_frame(None),
                 country_stats._load):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 503
        assert "not found" in e.value.detail or "no gap files" in e.value.detail
    with pytest.raises(HTTPException) as e:
        regions._load_attributes(3)
    assert e.value.detail == f"{Path('data/processed/releases/week3.parquet')} not found - run 'python scripts/build_data.py' first"


def test_a_failed_read_is_not_cached_and_a_later_build_is_seen(in_tmp_cwd):
    with pytest.raises(da.DataNotBuilt):
        da.load_release_attributes(2)
    releases = in_tmp_cwd / "data" / "processed" / "releases"
    releases.mkdir(parents=True)
    _snapshot_frame().to_parquet(releases / "week2.parquet")
    first = da.load_release_attributes(2)
    assert len(first) == 3 and list(first.columns) == da.RELEASE_ATTRIBUTES  # no geometry, no metadata
    assert da.load_release_attributes(2) is first  # cached after a success


def test_there_is_no_whole_snapshot_loader():
    # The whole-snapshot loader got the deployed 512 MB task killed (24 Nov); it was removed so it
    # cannot be called again by mistake.
    assert not hasattr(da, "load_release")


def _snapshot_frame() -> gpd.GeoDataFrame:
    from shapely.geometry import box
    rows = [("WDPA:1", "1", "Alpha", "protected_area", "WDPA", "FJI", 500.0, box(0, 0, 2, 2)),
            ("WDPA:2", "2", "Beta", "protected_area", "WDPA", "TON", 10.0, box(10, 10, 11, 11)),
            ("WDPA:3", "3", "Gamma", "protected_area", "WDPA", "FJI", 0.0, Point(5, 5))]
    return gpd.GeoDataFrame(
        {"region_id": [r[0] for r in rows], "source_id": [r[1] for r in rows], "name": [r[2] for r in rows],
         "region_type": [r[3] for r in rows], "dataset": [r[4] for r in rows], "iso3": [r[5] for r in rows],
         "area_km2": [r[6] for r in rows], "metadata": ["{}"] * 3},
        geometry=[r[7] for r in rows], crs="EPSG:4326")


def test_nothing_at_run_time_loads_a_whole_snapshot(in_tmp_cwd, monkeypatch):
    """The deployed task has 512 MB and a whole week 4 snapshot takes over 500 MB (it was killed
    once): /regions (legacy and view-based) and the chat's list_regions Tool must never read a whole
    snapshot with geopandas, only attributes and the geometry of the rows they return."""
    import inspect

    from backend.services import query_engine as qe

    releases = in_tmp_cwd / "data" / "processed" / "releases"
    releases.mkdir(parents=True)
    _snapshot_frame().to_parquet(releases / "week1.parquet")
    monkeypatch.setattr(regions, "RELEASES_DIR", Path("data/processed/releases"))

    real_read = gpd.read_parquet

    def guarded(path, *args, **kwargs):
        if "releases" in str(path):
            raise AssertionError("a whole snapshot was loaded")
        return real_read(path, *args, **kwargs)
    monkeypatch.setattr(gpd, "read_parquet", guarded)

    def call(**given):
        names = inspect.signature(regions.get_regions).parameters
        kwargs = {n: given.get(n) for n in names}
        kwargs["week"] = 1
        return regions.get_regions(**kwargs)

    legacy = call(limit=300)
    assert legacy["returned"] == 3 and legacy["matched"] == 3
    view = call(bbox="-1,-1,3,3", zoom="6")
    assert [f["properties"]["region_id"] for f in view["features"]] == ["WDPA:1"]
    assert view["in_view"] == 1 and view["visible"] == 1 and view["matched"] == 3
    out = qe.call("list_regions", {"dataset": "WDPA", "limit": 5})
    assert out["ok"] and out["data"]["total"] == 3 and out["data"]["rows"][0]["name"] == "Alpha"
    assert "geometry" not in json.dumps(out)


def test_country_stats_cached_and_route_uses_it(in_tmp_cwd):
    processed = in_tmp_cwd / "data" / "processed"
    processed.mkdir(parents=True)
    (processed / "country_stats.json").write_text(json.dumps({"countries": {}, "week": 3, "generated_at": "t"}), encoding="utf-8")
    data = da.load_country_stats()
    assert country_stats._load() is data


def test_release_weeks(in_tmp_cwd):
    assert da.release_weeks() == {"weeks": [], "latest": None}
    processed = in_tmp_cwd / "data" / "processed"
    (processed / "releases").mkdir(parents=True)
    (processed / "releases" / "week1.parquet").write_bytes(b"")
    (processed / "releases" / "week3.parquet").write_bytes(b"")
    assert da.release_weeks() == {"weeks": [{"week": 1, "datasets": None}, {"week": 3, "datasets": None}], "latest": 3}
    (processed / "manifest.json").write_text(json.dumps({"weeks": {"3": {"datasets": ["EBSA", "WDPA"]}, "1": "bad"}}), encoding="utf-8")
    assert da.release_weeks() == {"weeks": [{"week": 1, "datasets": None}, {"week": 3, "datasets": ["EBSA", "WDPA"]}], "latest": 3}
    (processed / "manifest.json").write_text("not json", encoding="utf-8")
    assert da.release_weeks()["latest"] == 3
    assert regions.get_releases() == da.release_weeks()


def test_newest_gap_week_and_territories(in_tmp_cwd):
    processed = in_tmp_cwd / "data" / "processed"
    (processed / "gaps").mkdir(parents=True)
    (processed / "gaps" / "week2.parquet").write_bytes(b"")
    (processed / "gaps" / "week5.parquet").write_bytes(b"")
    assert da.newest_gap_week() == 5
    assert da.territories_by_sovereign() == {}  # no eez.parquet: no expansion, no error


def test_data_access_imports_no_api_or_web_framework():
    code = (
        "import sys; import backend.services.query_engine.data_access; "
        "bad=[m for m in sys.modules if m in ('fastapi','starlette','backend.api','boto3','botocore') or m.startswith('backend.api')]; "
        "print(bad)"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    assert out == "[]"
