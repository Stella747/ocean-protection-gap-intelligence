"""Fishing pressure from Global Fishing Watch (backend/services/pressure.py, 30 Nov).

Pure functions only (no network, no data files): thirds, level boundaries and how the
levels are merged into a stats file.
"""
from __future__ import annotations

import pytest

from backend.services import pressure as pr


def test_tertiles_split_into_thirds():
    cuts = pr.tertiles([0, 1, 2, 3, 4, 5, 6, 7, 8, 9])
    assert cuts == [3.0, 6.0]
    levels = [pr.level_for(v, cuts) for v in range(10)]
    assert levels.count("low") == 4 and levels.count("medium") == 3 and levels.count("high") == 3


def test_tertiles_need_three_values():
    with pytest.raises(ValueError):
        pr.tertiles([1.0, 2.0])


def test_level_boundaries_are_inclusive_upwards():
    assert pr.level_for(3.0, [3.0, 6.0]) == "low"
    assert pr.level_for(3.0001, [3.0, 6.0]) == "medium"
    assert pr.level_for(6.0, [3.0, 6.0]) == "medium"
    assert pr.level_for(6.5, [3.0, 6.0]) == "high"


def test_country_pressure_uses_density_not_total():
    # A small EEZ with fewer hours but higher density ranks above a big one.
    hours = {"BIG": 10_000.0, "MID": 500.0, "SMALL": 900.0, "NONE": 0.0}
    km2 = {"BIG": 10_000_000.0, "MID": 100_000.0, "SMALL": 10_000.0, "NONE": 50_000.0, "ZERO_AREA": 0.0}
    out = pr.country_pressure(hours, km2, 2024)["countries"]
    assert "ZERO_AREA" not in out
    assert out["SMALL"]["fishing_hours_per_1000km2"] == 90.0 and out["SMALL"]["pressure_level"] == "high"
    assert out["BIG"]["fishing_hours_per_1000km2"] == 1.0
    assert out["NONE"]["fishing_hours"] == 0 and out["NONE"]["pressure_level"] == "low"
    assert all(v["pressure_year"] == 2024 for v in out.values())


def test_apply_to_stats_fills_known_countries_and_replaces_the_note():
    pressure = {"year": 2024, "countries": {"FJI": {"pressure_level": "medium", "fishing_hours": 85871.4,
                                                    "fishing_hours_per_1000km2": 66.3, "pressure_year": 2024}}}
    stats = {"countries": {"FJI": {"pressure_level": None}, "XXX": {"pressure_level": None}},
             "notes": ["keep me", "pressure_level is null until the GFW data and its method are configured."]}
    assert pr.apply_to_stats(stats, pressure) == 1
    assert stats["countries"]["FJI"]["pressure_level"] == "medium" and stats["countries"]["FJI"]["fishing_hours"] == 85871.4
    assert stats["countries"]["XXX"]["pressure_level"] is None  # no value: stays null, never a guessed 0
    assert stats["notes"][0] == "keep me" and not any("is null until" in n for n in stats["notes"])
    assert any("Global Fishing Watch" in n for n in stats["notes"])
    pr.apply_to_stats(stats, pressure)  # applying twice adds the note once
    assert sum("Global Fishing Watch" in n for n in stats["notes"]) == 1


def test_apply_to_stats_without_a_pressure_file_changes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(pr, "PRESSURE_PATH", tmp_path / "missing.json")
    stats = {"countries": {"FJI": {"pressure_level": None}}}
    assert pr.apply_to_stats(stats) == 0 and stats == {"countries": {"FJI": {"pressure_level": None}}}
