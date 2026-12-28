"""GET /layers/wdpa/years: designation years from the weekly snapshot, so a layer file built before the
years were added can still be filtered by the timeline slider. `httpx` is not installed, so the route
function is called directly."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import HTTPException

from backend.api.main import app
from backend.api.routes import layers as route
from backend.services.query_engine import data_access as da

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    rows = [
        ("WDPA:1", "WDPA", {"STATUS_YR": 1973}),
        ("WDPA:2", "WDPA", {"STATUS_YR": 0}),          # not reported
        ("WDPA:3", "WDPA", {"STATUS_YR": 2015, "SITE_TYPE": "OECM"}),
        ("WDPA:4", "WDPA", {"SITE_ID": 4}),             # no year at all
        ("KBA:9", "KBA", {"STATUS_YR": 1990}),          # not WDPA: left out
    ]
    table = pa.table({
        "region_id": [r[0] for r in rows],
        "dataset": [r[1] for r in rows],
        "metadata": [json.dumps(r[2]) for r in rows],
    })
    pq.write_table(table, tmp_path / "week4.parquet")
    monkeypatch.setattr(da, "RELEASES_DIR", tmp_path)
    monkeypatch.setattr(da, "release_weeks", lambda: {"latest": 4})
    da._wdpa_years.cache_clear()
    yield tmp_path
    da._wdpa_years.cache_clear()


def test_route_is_registered():
    assert any(getattr(r, "path", None) == "/layers/wdpa/years" for r in app.routes)


def test_years_by_region_id_and_the_rest_counted(snapshot):
    body = route.get_wdpa_years()
    assert body["week"] == 4
    assert body["years"] == {"WDPA:1": 1973, "WDPA:3": 2015}  # 0, missing and non-WDPA rows are not placed
    assert body["counts"] == {"with_year": 2, "without_year": 2}


def test_no_snapshot_is_503(tmp_path, monkeypatch):
    monkeypatch.setattr(da, "release_weeks", lambda: {"latest": None})
    with pytest.raises(HTTPException) as err:
        route.get_wdpa_years()
    assert err.value.status_code == 503


def test_a_missing_file_is_503(tmp_path, monkeypatch):
    monkeypatch.setattr(da, "RELEASES_DIR", tmp_path)
    monkeypatch.setattr(da, "release_weeks", lambda: {"latest": 7})
    with pytest.raises(HTTPException) as err:
        route.get_wdpa_years()
    assert err.value.status_code == 503


# ------------------------------------------------------------------ the page uses it only when needed

JS = re.sub(r"//.*", "", (FRONTEND / "js" / "wdpaFull.js").read_text(encoding="utf-8"))


def test_the_page_fills_in_years_only_when_the_layer_file_has_none():
    assert "/layers/wdpa/years" in JS
    assert "if (byId && !featuresHaveYears(data.features))" in JS  # a layer with its own years is left alone
    assert "Number.isInteger(year) ? year : null" in JS  # sites not in the table are "year not recorded"
    assert "const years = loadYears();" in JS and "await years" in JS  # fetched in parallel with the big file
    assert "innerHTML" not in JS
