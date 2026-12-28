"""`/regions` must answer 200 with zero features when the filters leave nothing.

Live bug (26 Nov): category=protected_area with datasets=EBSA,IMMA emptied the table; the
iso3 / name filters then built an object-dtype mask on the empty frame, pandas read it as a
column selection, dropped every column and the route failed with KeyError 'region_id'.
"""
from __future__ import annotations

import inspect

import pandas as pd
import pytest

from backend.api.routes import regions as R


def _table() -> pd.DataFrame:
    return pd.DataFrame({
        "region_id": ["EBSA:1", "IMMA:1"],
        "name": ["Alpha", "Beta"],
        "dataset": ["EBSA", "IMMA"],
        "region_type": ["important_area", "important_area"],
        "iso3": ["FJI", "FJI"],
        "area_km2": [10.0, 20.0],
    })


@pytest.fixture
def fake_attributes(monkeypatch):
    monkeypatch.setattr(R, "_attributes", lambda week: _table())
    monkeypatch.setattr(R, "_territories_by_sovereign", lambda: {})


def _call(**kw):
    base = {k: None for k in inspect.signature(R.get_regions).parameters}
    base.update(week=4, **kw)
    return R.get_regions(**base)


@pytest.mark.parametrize("extra", [
    dict(category="protected_area", iso3="FJI"),
    dict(category="protected_area", iso3="FJI", q="Alpha"),
    dict(category="protected_area", q="Alpha"),
    dict(iso3="ZZZ"),
    dict(q="no such name"),
])
def test_empty_selection_returns_no_features(fake_attributes, extra):
    result = _call(**extra)
    assert result["features"] == []
    assert result["matched"] == 0


def test_non_empty_selection_still_works(fake_attributes):
    result = _call(iso3="FJI", q="alp")
    assert result["matched"] == 1
