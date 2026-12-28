"""Unit tests for GET /sources route function (Requirements 2.2, 2.4, 2.6, 4.8, 5.x)."""
import json
from datetime import date

import pytest
from fastapi import HTTPException

from backend.api.main import app
from backend.api.routes import sources as route
from backend.services import sources as svc

TODAY = date(2026, 11, 20)
BUILT_AT = "2026-11-19T10:11:12+00:00"


def _write_manifest(root, text=None, rows=None):
    d = root / "data" / "processed"
    d.mkdir(parents=True, exist_ok=True)
    if text is None:
        rows = rows or {}
        text = json.dumps(
            {
                "built_at": BUILT_AT,
                "datasets": {k: {"status": "loaded", "rows": v} for k, v in rows.items()},
            }
        )
    (d / "manifest.json").write_text(text, encoding="utf-8")


@pytest.fixture(autouse=True)
def _clear_cache():
    svc.load_schedule.cache_clear()
    yield
    svc.load_schedule.cache_clear()


def test_200_shape_and_record_count(in_tmp_cwd):
    _write_manifest(in_tmp_cwd, rows={"cites_trade": 42})
    body = route.get_sources(today=TODAY)
    assert set(body) == {"built_at", "sources"}
    assert body["built_at"] == BUILT_AT
    assert body["sources"]
    keys = {"id", "label", "region_type", "release_week", "release_date",
            "state", "record_count", "licence", "citation"}
    for s in body["sources"]:
        assert set(s) == keys
        assert s["state"] in svc.SOURCE_STATES
    by_id = {s["id"]: s for s in body["sources"]}
    if "cites_trade" in by_id:
        assert by_id["cites_trade"]["state"] == "available"
        assert by_id["cites_trade"]["record_count"] == 42
    for s in body["sources"]:
        if s["state"] != "available":
            assert s["record_count"] is None


def test_missing_manifest_503(in_tmp_cwd):
    with pytest.raises(HTTPException) as e:
        route.get_sources(today=TODAY)
    assert e.value.status_code == 503
    assert e.value.detail == route.MISSING_DETAIL
    assert "build_data.py" in e.value.detail
    assert "manifest.json" not in e.value.detail and str(in_tmp_cwd) not in e.value.detail


def test_invalid_json_503(in_tmp_cwd):
    _write_manifest(in_tmp_cwd, text="{not json")
    with pytest.raises(HTTPException) as e:
        route.get_sources(today=TODAY)
    assert e.value.status_code == 503
    assert e.value.detail == route.INVALID_DETAIL
    assert "build_data.py" in e.value.detail
    assert "manifest.json" not in e.value.detail and str(in_tmp_cwd) not in e.value.detail


def test_invalid_schedule_503(in_tmp_cwd, monkeypatch):
    _write_manifest(in_tmp_cwd)
    bad = in_tmp_cwd / "bad_sources.json"
    bad.write_text("{}", encoding="utf-8")

    def broken():
        return svc._parse_schedule(bad)  # real validation of an invalid file

    monkeypatch.setattr(svc, "load_schedule", broken)
    with pytest.raises(HTTPException) as e:
        route.get_sources(today=TODAY)
    assert e.value.status_code == 503
    assert e.value.detail == "Source schedule is not available"
    assert str(in_tmp_cwd) not in e.value.detail


def test_current_date_is_date():
    from datetime import datetime

    d = route.current_date()
    assert isinstance(d, date) and not isinstance(d, datetime)


def test_graded_routes_still_registered():
    paths = {getattr(r, "path", None) for r in app.routes}
    for p in ("/health", "/countries", "/countries/{iso3}/summary",
              "/stats/summary", "/quality/report", "/sources"):
        assert p in paths, p
