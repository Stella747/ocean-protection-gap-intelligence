"""Story tables (scripts/build_story.py): rankings, quadrants, movers and the tour's facts."""
import json
from pathlib import Path

import pytest

from scripts import build_story as bs

ROOT = Path(__file__).resolve().parents[2]


def entry(name, pct, imp, imp_prot, level, hours=10.0):
    return {"name": name, "pct_protected": pct, "eez_km2": 1000.0, "important_km2": imp,
            "important_protected_km2": imp_prot, "pressure_level": level, "fishing_hours_per_1000km2": hours,
            "pressure_year": 2024}


STATS = {"countries": {
    "AAA": entry("Alpha", 2.0, 500.0, 100.0, "high"),     # uncovered 400
    "BBB": entry("Beta", 5.0, 900.0, 100.0, "high"),      # uncovered 800
    "CCC": entry("Gamma", 40.0, 300.0, 300.0, "low"),     # fully covered: not a priority
    "DDD": entry("Delta", 50.0, 700.0, 200.0, "low"),     # uncovered 500
    "EEE": entry("Epsilon", 20.0, None, None, "medium"),   # no important areas
    "FFF": entry("Zeta", None, 100.0, 0.0, "high"),        # no marine figure
    "GGG": entry("Eta", 1.0, 400.0, 0.0, "high"),          # uncovered 400, ties with AAA
}, "week": 4}

YEARS = [1950, 1960, 2008, 2009, 2010, 2011, 2012]


def series(*values):
    return list(values)


TIMELINE = {"years": YEARS, "world": {"pct_protected": [0, 0, 1, 1, 2, 3, 4], "undated_km2": 7.0}, "countries": {
    "AAA": {"name": "Alpha", "eez_km2": 1000.0, "pct_protected": series(0, 0, 1, 1, 2, 2, 2.5)},     # +0.5: stalled
    "BBB": {"name": "Beta", "eez_km2": 1000.0, "pct_protected": series(0, 0, 1, 1, 2, 2, 42)},      # +40 in one year
    "DDD": {"name": "Delta", "eez_km2": 1000.0, "pct_protected": series(0, 1, 2, 3, 4, 6, 9)},      # +5 steady
    "ZZZ": {"name": "NoSea", "eez_km2": 0, "pct_protected": series(None, None, None, None, None, None, None)},
}}


@pytest.fixture(scope="module")
def story():
    return bs.build(STATS, TIMELINE)


def test_priority_is_largest_uncovered_first_and_ties_are_stable(story):
    high = story["priority"]["high"]
    assert [r["iso3"] for r in high] == ["BBB", "AAA", "GGG", "FFF"]  # 800, then 400 and 400 in ISO3 order, then 100
    assert high[0]["uncovered_important_km2"] == 800.0 and high[0]["pct_important_uncovered"] == 88.9


def test_countries_with_nothing_uncovered_or_no_figures_are_left_out(story):
    assert story["priority"]["low"] == [r for r in story["priority"]["low"] if r["iso3"] == "DDD"]  # CCC fully covered
    all_codes = {r["iso3"] for tier in story["priority"].values() for r in tier}
    assert "EEE" not in all_codes  # no important area
    assert "FFF" in all_codes  # no marine share, but it has 100 km2 of uncovered important area
    assert story["priority"]["medium"] == []


def test_quadrants_use_the_stated_thresholds(story):
    q = story["quadrants"]
    assert [r["iso3"] for r in q["high_pressure_low_protection"]] == ["BBB", "AAA", "GGG"]  # FFF has no protected share
    assert [r["iso3"] for r in q["low_pressure_high_protection"]] == ["DDD", "CCC"]  # 50% then 40%
    assert q["low_protection_below_pct"] == 10.0 and q["high_protection_from_pct"] == 30.0


def test_movers_since_2010(story):
    m = story["movers"]
    assert m["from_year"] == 2010 and m["to_year"] == 2012
    assert [r["iso3"] for r in m["fastest"]] == ["BBB", "DDD", "AAA"]  # NoSea has no figure
    beta = m["fastest"][0]
    assert beta["change_points"] == 40.0 and beta["biggest_jump_points"] == 40.0 and beta["biggest_jump_year"] == 2012
    assert [r["iso3"] for r in m["stalled"]] == ["AAA"]  # under 10% now and under 1 point of change
    assert m["stalled_count"] == 1


def test_tour_facts_are_looked_up(story):
    t = story["tour"]
    assert (t["world_from_year"], t["world_to_year"]) == (1960, 2012)  # latest checkpoint up to 1990 in this small table
    assert t["world_to_pct"] == 4 and t["world_undated_km2"] == 7.0
    assert t["biggest_gap_country"]["iso3"] == "BBB"
    assert t["high_pressure_low_protection_count"] == 3
    assert t["top_pressure_gap_country"]["iso3"] == "BBB"


def test_notes_name_the_limits(story):
    text = " ".join(story["notes"])
    for phrase in ("one year", "Small-scale fishing", "not a recommendation"):
        assert phrase in text
    for internal in ("_km2", "country_stats.json", "metrics.json"):
        assert internal not in text


# ------------------------------------------------------------------ the real file

REAL = ROOT / "data" / "processed" / "story.json"
needs_story = pytest.mark.skipif(not REAL.exists(), reason="story.json not built")


@needs_story
def test_real_priority_rows_equal_country_stats():
    story = json.loads(REAL.read_text(encoding="utf-8"))
    stats = json.loads((ROOT / "data" / "processed" / "country_stats.json").read_text(encoding="utf-8"))["countries"]
    assert sum(len(v) for v in story["priority"].values()) > 100
    for tier, rows in story["priority"].items():
        values = [r["uncovered_important_km2"] for r in rows]
        assert values == sorted(values, reverse=True), tier
        for r in rows:
            e = stats[r["iso3"]]
            assert e["pressure_level"] == tier
            assert r["uncovered_important_km2"] == pytest.approx(e["important_km2"] - e["important_protected_km2"], abs=0.001)
            assert r["pct_protected"] == e["pct_protected"]


@needs_story
def test_real_quadrant_counts_match_the_stats():
    story = json.loads(REAL.read_text(encoding="utf-8"))
    stats = json.loads((ROOT / "data" / "processed" / "country_stats.json").read_text(encoding="utf-8"))["countries"]
    expect = sum(1 for e in stats.values() if e["pressure_level"] == "high" and e["pct_protected"] is not None and e["pct_protected"] < 10)
    assert len(story["quadrants"]["high_pressure_low_protection"]) == expect == story["tour"]["high_pressure_low_protection_count"]
