"""GET /stats/timeline. `httpx` is not installed, so the route function is called directly."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from backend.api.main import app
from backend.api.routes import timeline as route
from backend.services import timeline_stats as service

RECORD = {
    "eez_km2": 100.0,
    "important_km2": 30.0,
    "protected_km2": [0.0, 50.0],
    "pct_protected": [0.0, 50.0],
    "unprotected_important_km2": [30.0, 5.0],
    "pct_important_protected": [0.0, 83.33],
    "undated_km2": 10.0,
    "protected_all_km2": 60.0,
    "important_protected_all_km2": 25.0,
}
FILE = {
    "generated_at": "2026-12-07T00:00:00+00:00",
    "week": 4,
    "snapshot": "week4.parquet",
    "years": [1990, 2000],
    "world": {"name": "All national waters (EEZs)", **RECORD},
    "countries": {"FJI": {"name": "Fiji", **RECORD}},
    "notes": ["A designation year is not an enforcement year."],
}


@pytest.fixture
def built(tmp_path, monkeypatch):
    path = tmp_path / "timeline.json"
    path.write_text(json.dumps(FILE), encoding="utf-8")
    monkeypatch.setattr(service, "TIMELINE_PATH", path)
    return path


def test_route_is_registered():
    assert any(getattr(r, "path", None) == "/stats/timeline" for r in app.routes)


def test_a_country_returns_its_year_series(built):
    body = route.get_timeline("fji")
    assert body["iso3"] == "FJI" and body["name"] == "Fiji"
    assert body["years"] == [1990, 2000]
    assert body["pct_protected"] == [0.0, 50.0]
    assert body["undated_km2"] == 10.0
    assert body["notes"] == FILE["notes"]
    assert len(body["pct_protected"]) == len(body["years"])


@pytest.mark.parametrize("value", ["", "world", "WORLD", " all "])
def test_no_country_means_the_world(built, value):
    body = route.get_timeline(value)
    assert body["iso3"] == "WORLD" and body["name"].startswith("All national waters")


def test_unknown_country_is_404(built):
    with pytest.raises(HTTPException) as err:
        route.get_timeline("ZZZ")
    assert err.value.status_code == 404


def test_missing_file_is_503(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "TIMELINE_PATH", tmp_path / "nope.json")
    with pytest.raises(HTTPException) as err:
        route.get_timeline("FJI")
    assert err.value.status_code == 503 and "not been built" in err.value.detail


def test_a_rebuilt_file_is_picked_up_without_a_restart(built):
    assert route.get_timeline("FJI")["years"] == [1990, 2000]
    changed = {**FILE, "years": [1990, 2000, 2010]}
    built.write_text(json.dumps(changed), encoding="utf-8")
    import os
    stat = built.stat()
    os.utime(built, (stat.st_atime, stat.st_mtime + 5))  # a new modification time
    assert route.get_timeline("FJI")["years"] == [1990, 2000, 2010]
