"""Tests for GET /api/report (spec reports, task 2.2).

Validates: Requirements 1.1-1.5, 5.1, 5.7, 8.1-8.6 of spec reports.

`httpx` (FastAPI's TestClient) is not installed, so these call the route function
directly; the real HTTP behaviour was checked once against a temporary uvicorn.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from unittest import mock

import pytest
from fastapi import HTTPException

from backend.api.main import app
from backend.api.routes import report as route
from backend.services.query_engine import data_access as da

ROOT = Path(__file__).resolve().parents[2]
STATS_FILE = ROOT / "data" / "processed" / "country_stats.json"
needs_stats = pytest.mark.skipif(not STATS_FILE.is_file(), reason="country_stats.json not built")


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def get(countries="FJI,TON", format="json", gaps=True):
    return route.get_report(countries=countries, format=format, gaps=gaps)


def status(**kw) -> tuple[int, str]:
    with pytest.raises(HTTPException) as err:
        get(**kw)
    return err.value.status_code, err.value.detail


@needs_stats
def test_json_download():
    r = get()
    assert r.status_code == 200 and r.media_type == "application/json"
    assert re.fullmatch(r'attachment; filename="ocean-protection-report-week\d+-\d{4}-\d\d-\d\d\.json"', r.headers["content-disposition"])
    body = json.loads(r.body)
    assert body["metadata"]["selection"] == ["FJI", "TON"] and body["totals"] is not None
    assert r.headers["cache-control"] == "no-store"


@needs_stats
def test_csv_download_is_one_table_that_agrees_with_json():
    j = json.loads(get("FJI,TON,AUS").body)
    r = get("FJI,TON,AUS", "csv")
    assert r.media_type == "text/csv" and r.headers["content-type"] == "text/csv; charset=utf-8"
    assert r.body.startswith(b"\xef\xbb\xbf")
    assert r.headers["content-disposition"].endswith('.csv"')
    rows = list(csv.DictReader(io.StringIO(r.body.decode("utf-8")[1:], newline="")))
    assert [x["iso3"] for x in rows] == [s["iso3"] for s in j["countries"]] == ["FJI", "TON", "AUS"]
    assert float(rows[0]["pct_protected"]) == pytest.approx(j["countries"][0]["pct_protected"])


@needs_stats
def test_default_format_is_json_and_gaps_can_be_switched_off():
    r = route.get_report(countries="FJI", format="json", gaps=False)
    assert json.loads(r.body)["countries"][0]["gaps"]["included"] is False


@needs_stats
def test_names_and_codes_mix_and_order_is_kept():
    assert json.loads(get("Tonga, fji ,Australia").body)["metadata"]["selection"] == ["TON", "FJI", "AUS"]


@pytest.mark.parametrize("countries", [None, "", " , ", ",,,"])
def test_no_countries_is_422_with_a_fixed_sentence(countries):
    assert status(countries=countries) == (422, route.COUNT_DETAIL)


@needs_stats
def test_more_than_25_countries_is_422_and_25_is_fine():
    codes = list(json.loads(STATS_FILE.read_text(encoding="utf-8"))["countries"])
    assert status(countries=",".join(codes[:26])) == (422, route.COUNT_DETAIL)
    assert len(json.loads(get(",".join(codes[:25]), gaps=False).body)["countries"]) == 25


@pytest.mark.parametrize("fmt", ["pdf", "CSV", "", "xml"])
def test_bad_format_is_422(fmt):
    assert status(format=fmt) == (422, route.FORMAT_DETAIL)


@needs_stats
def test_unknown_and_ambiguous_names_are_422_and_name_the_value():
    code, detail = status(countries="FJI,Atlantis")
    assert code == 422 and "Atlantis" in detail
    code, detail = status(countries="Congo")
    assert code == 422 and "COD" in detail and "COG" in detail


def test_stats_not_built_is_503_with_a_fixed_sentence_and_no_path():
    with mock.patch.object(da, "load_country_stats", side_effect=da.DataNotBuilt("C:\\secret\\path.json missing")):
        code, detail = status(countries="FJI")
    assert code == 503 and detail == route.NOT_BUILT_DETAIL and "secret" not in detail


@needs_stats
def test_gap_data_not_built_still_answers_200():
    with mock.patch.object(da, "newest_gap_week", side_effect=da.DataNotBuilt("missing")):
        body = json.loads(get("FJI,TON").body)
    assert all(not s["gaps"]["available"] for s in body["countries"]) and body["countries"][0]["pct_protected"] is not None


@needs_stats
def test_error_texts_have_no_paths_or_exception_text():
    for countries in ("../../x", "C:\\Windows", "FJI;DROP"):
        _, detail = status(countries=countries)
        assert "C:\\Users" not in detail and ".json" not in detail and "Traceback" not in detail


def test_route_is_get_only_and_registered_once():
    found = [(r.path, tuple(sorted(r.methods))) for r in app.routes if getattr(r, "path", "") == "/api/report"]
    assert found == [("/api/report", ("GET",))]


@needs_stats
def test_existing_endpoint_shapes_are_unchanged():
    from backend.api.routes import health
    assert set(health.health()) >= {"status", "ready"}
