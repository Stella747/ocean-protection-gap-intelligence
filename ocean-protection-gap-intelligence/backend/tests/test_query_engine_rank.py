"""Tests for the country_rank Tool (spec reports, task 1.1).

Validates: Requirement 2.5 of spec reports.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import pytest

from backend.services import query_engine as qe
from backend.services.query_engine import data_access as da

ROOT = Path(__file__).resolve().parents[2]
STATS_FILE = ROOT / "data" / "processed" / "country_stats.json"
needs_stats = pytest.mark.skipif(not STATS_FILE.is_file(), reason="country_stats.json not built")


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def fake(values: dict) -> dict:
    """Stats with the given {iso3: (pct_protected, pct_important_protected)}."""
    return {"week": 3, "generated_at": "x", "countries": {
        iso: {"name": iso, "pct_protected": a, "pct_important_protected": b} for iso, (a, b) in values.items()}}


def rank(iso3: str, stats: dict) -> dict:
    with mock.patch.object(da, "load_country_stats", return_value=stats):
        out = qe.call("country_rank", {"country": iso3})
    assert out["ok"], out
    return out["data"]["ranks"]


def test_ties_share_the_lowest_rank_and_are_counted():
    stats = fake({"FJI": (50, 10), "TON": (50, 20), "AUS": (10, 20), "NZL": (0, 5), "CHL": (0, 5), "PER": (0, 5)})
    assert rank("FJI", stats)["pct_protected"] == {"rank": 1, "of": 6, "tied": 2}
    assert rank("TON", stats)["pct_protected"] == {"rank": 1, "of": 6, "tied": 2}
    assert rank("AUS", stats)["pct_protected"] == {"rank": 3, "of": 6, "tied": 1}
    assert rank("NZL", stats)["pct_protected"] == {"rank": 4, "of": 6, "tied": 3}
    assert rank("TON", stats)["pct_important_protected"] == {"rank": 1, "of": 6, "tied": 2}
    assert rank("FJI", stats)["pct_important_protected"] == {"rank": 3, "of": 6, "tied": 1}


def test_missing_figure_gives_null_rank_not_zero_and_is_left_out_of_the_count():
    stats = fake({"FJI": (50, None), "TON": (20, 10), "AUS": (10, 30)})
    r = rank("FJI", stats)["pct_important_protected"]
    assert r == {"rank": None, "of": 2, "tied": None}
    assert rank("TON", stats)["pct_important_protected"] == {"rank": 2, "of": 2, "tied": 1}


def test_single_country_ranks_first_of_one():
    assert rank("FJI", fake({"FJI": (5, 5)}))["pct_protected"] == {"rank": 1, "of": 1, "tied": 1}


def test_unknown_and_ambiguous_countries_and_not_built():
    out = qe.call("country_rank", {"country": "Atlantis"})
    assert out["ok"] is False and out["error"]["code"] == "not_found"
    out = qe.call("country_rank", {"country": "Congo"})
    assert out["error"]["code"] == "ambiguous"
    assert qe.call("country_rank", {})["error"]["code"] == "invalid_input"
    with mock.patch.object(da, "load_country_stats", side_effect=da.DataNotBuilt("missing")):
        assert qe.call("country_rank", {"country": "FJI"})["error"]["code"] == "not_built"


@needs_stats
@pytest.mark.parametrize("iso3", ["FJI", "AUS", "FRA", "AGO"])
def test_real_ranks_equal_an_independent_sort(iso3):
    countries = json.loads(STATS_FILE.read_text(encoding="utf-8"))["countries"]
    out = qe.call("country_rank", {"country": iso3})
    assert out["ok"] and out["flags"]["imma_derived"] is True
    for metric in ("pct_protected", "pct_important_protected"):
        known = sorted((c[metric] for c in countries.values() if c.get(metric) is not None), reverse=True)
        mine = countries[iso3].get(metric)
        got = out["data"]["ranks"][metric]
        assert got["of"] == len(known)
        if mine is None:
            assert got["rank"] is None
        else:
            assert got["rank"] == known.index(mine) + 1 and got["tied"] == known.count(mine)


@needs_stats
def test_territory_name_ranks_the_sovereign():
    out = qe.call("country_rank", {"country": "New Caledonia"})
    assert out["ok"] and out["data"]["iso3"] == "FRA"
