"""Protection timeline: the per-piece overlay (scripts/build_timeline.py) on small known shapes.

Shapes are in metres (an equal-area CRS), so a 1,000 m x 1,000 m square is 1 km2.
"""
import numpy as np
import pytest
from shapely.geometry import box

from scripts.build_timeline import (
    add_piece, default_checkpoints, finish, new_acc, piece_timeline, site_year,
)

KM = 1000.0


def _rect(x0, x1, y0=0, y1=10):
    return box(x0 * KM, y0 * KM, x1 * KM, y1 * KM)


@pytest.fixture
def piece():
    g = _rect(0, 10)  # 100 km2 of sea
    geoms = np.array([
        _rect(0, 5),    # 0: protected 1995, 50 km2
        _rect(5, 7),    # 1: protected 2005, 20 km2
        _rect(8, 9),    # 2: protected, no year, 10 km2
        _rect(0, 2.5),  # 3: protected 2000, sits inside site 0 (counts once)
        _rect(0, 6, 0, 5),  # 4: important area, 30 km2
    ], dtype=object)
    is_prot = np.array([True, True, True, True, False])
    is_imp = np.array([False, False, False, False, True])
    years = np.array([1995, 2005, np.nan, 2000, np.nan], dtype=float)
    idx = np.arange(5)
    return piece_timeline(g, idx, is_prot, is_imp, years, geoms, [1990, 2000, 2010])


def test_protected_area_grows_by_year_and_overlaps_count_once(piece):
    assert piece["protected_km2"] == pytest.approx([0, 50, 70])
    assert piece["eez_km2"] == pytest.approx(100)


def test_sites_without_a_year_are_reported_not_placed(piece):
    assert piece["undated_km2"] == pytest.approx(10)
    # the last year plus the undated area is today's protected area
    assert piece["protected_km2"][-1] + piece["undated_km2"] == pytest.approx(piece["protected_all_km2"])
    assert piece["protected_all_km2"] == pytest.approx(80)


def test_important_area_covered_follows_the_protection(piece):
    assert piece["important_km2"] == pytest.approx(30)
    assert piece["important_protected_km2"] == pytest.approx([0, 25, 30])
    assert piece["important_protected_all_km2"] == pytest.approx(30)


def test_a_site_older_than_the_first_year_counts_from_the_start():
    g = _rect(0, 10)
    geoms = np.array([_rect(0, 1)], dtype=object)
    out = piece_timeline(g, np.array([0]), np.array([True]), np.array([False]), np.array([1900.0]), geoms, [1950, 1960])
    assert out["protected_km2"] == pytest.approx([10, 10])


def test_no_features_gives_zeros():
    g = _rect(0, 10)
    out = piece_timeline(g, np.array([], dtype=int), np.array([], dtype=bool), np.array([], dtype=bool),
                         np.array([]), np.array([], dtype=object), [2000, 2010])
    assert out["protected_km2"] == [0.0, 0.0] and out["important_km2"] == 0.0 and out["undated_km2"] == 0.0


def test_pieces_add_up_and_finish_rounds(piece):
    acc = new_acc(3)
    add_piece(acc, piece)
    add_piece(acc, piece)
    out = finish(acc)
    assert out["eez_km2"] == pytest.approx(200)
    assert out["pct_protected"] == [0.0, 50.0, 70.0]  # two identical pieces: same share
    assert out["unprotected_important_km2"] == pytest.approx([60, 10, 0])
    assert out["pct_important_protected"] == [0.0, 83.33, 100.0]


def test_percent_is_null_without_an_area():
    out = finish(new_acc(2))
    assert out["pct_protected"] == [None, None] and out["pct_important_protected"] == [None, None]


def test_site_year_uses_the_right_field_per_dataset():
    assert site_year("WDPA", '{"STATUS_YR": 1999}') == 1999
    assert site_year("WDPA", '{"STATUS_YR": 0}') is None
    assert site_year("MPATLAS", '{"designated_date": "2006-06-15"}') == 2006
    assert site_year("MPATLAS", '{"designated_date": null}') is None
    assert site_year("WDPA", "not json") is None


def test_checkpoints_end_at_the_release_year_and_are_increasing():
    years = default_checkpoints()
    assert years == sorted(set(years)) and years[-1] == 2026 and years[0] == 1950

