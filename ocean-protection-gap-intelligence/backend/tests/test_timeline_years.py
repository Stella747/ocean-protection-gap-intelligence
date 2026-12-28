"""Designation years for the protection timeline (backend/core/years.py and the layer builds)."""
import json

import pytest

from backend.core.years import MAX_YEAR, MIN_YEAR, usable_year
from scripts.build_wdpa_layer import meta_year


@pytest.mark.parametrize(
    "value, expected",
    [
        (1998, 1998),
        (1998.0, 1998),
        ("1998", 1998),
        ("1998-06", 1998),
        ("2006-06-15", 2006),
        (" 2008-12 ", 2008),
        (MIN_YEAR, MIN_YEAR),
        (MAX_YEAR, MAX_YEAR),
    ],
)
def test_usable_years(value, expected):
    assert usable_year(value) == expected


@pytest.mark.parametrize(
    "value",
    [None, 0, 0.0, "0", "", "n/a", "Not Reported", float("nan"), 1998.5, True, MIN_YEAR - 1, MAX_YEAR + 1, "99", "12345", [1998], {}],
)
def test_unusable_years_are_none(value):
    assert usable_year(value) is None


def test_wdpa_meta_year_reads_json_text_and_dicts():
    assert meta_year(json.dumps({"STATUS_YR": 1999})) == 1999
    assert meta_year({"STATUS_YR": 2001}) == 2001
    assert meta_year(json.dumps({"STATUS_YR": 0})) is None  # WDPA "not reported"
    assert meta_year(json.dumps({"SITE_ID": 1})) is None
    assert meta_year("not json") is None
    assert meta_year(None) is None
