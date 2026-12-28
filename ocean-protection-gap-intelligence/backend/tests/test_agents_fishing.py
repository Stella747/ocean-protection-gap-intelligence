"""Agents' fishing-pressure factor (Global Fishing Watch, 30 Nov): explanation phrases,
recommendations and scoring. Pure functions only; no data files."""
from __future__ import annotations

import math

import pandas as pd

from backend.agents.explanation import _fishing_reason, reasons
from backend.agents.recommendation import unit_recommendations
from backend.agents.risk_assessment import FACTORS, DEFAULT_WEIGHTS, score

COVERED = {"fishing_pressure": {"available": True}, "protection_gap": {"available": True}}


def row(**kw) -> pd.Series:
    base = {"name": "Site", "dataset": "KBA", "region_type": "important_area", "pct_protected": 10.0,
            "f_protection_gap": 0.9, "threat_score": 8.0, "gap_area_km2": 100.0}
    return pd.Series({**base, **kw})


def test_unknown_zero_and_measured_fishing_are_worded_differently():
    assert "not assessed here" in _fishing_reason("habitats", row(f_fishing_pressure=math.nan))
    assert "No AIS-recorded fishing" in _fishing_reason("habitats", row(f_fishing_pressure=0.0, fishing_hours_per_km2=0.0))
    high = _fishing_reason("protected_areas", row(f_fishing_pressure=0.9, fishing_hours_per_km2=43.85, main_gear="set_gillnets"))
    assert high.startswith("High AIS fishing effort inside the protected area") and "43.85" in high and "set gillnets" in high
    near = _fishing_reason("habitats", row(f_fishing_pressure=0.5, fishing_hours_per_km2=2.0, fishing_scope="adjacent"))
    assert near.startswith("Moderate") and "next to the site" in near
    assert "0.40 of 1" in _fishing_reason("regions", row(f_fishing_pressure=0.4))


def test_reasons_mention_fishing_only_when_the_factor_has_data():
    r = row(f_fishing_pressure=0.8, fishing_hours_per_km2=10.0)
    assert any("AIS fishing effort" in x for x in reasons("habitats", r, COVERED))
    no_data = reasons("habitats", r, {"protection_gap": {"available": True}})
    assert not any("AIS fishing effort" in x for x in no_data)
    assert "Fishing pressure not assessed (no data yet)" in no_data


def test_recommendations_follow_the_fishing_factor():
    pa = row(region_type="protected_area", f_fishing_pressure=0.9, main_gear="trawlers", iucn_cat="V")
    recs = unit_recommendations("protected_areas", pa, COVERED)
    assert any(r["type"] == "enforcement" and "trawlers" in r["action"] for r in recs)
    habitat = unit_recommendations("habitats", row(f_fishing_pressure=0.75), COVERED)
    assert any(r["type"] == "fisheries_management" for r in habitat)
    low = unit_recommendations("habitats", row(f_fishing_pressure=0.2), COVERED)
    assert not any(r["type"] in ("fisheries_management", "enforcement") for r in low)
    missing = unit_recommendations("habitats", row(f_fishing_pressure=math.nan), {"protection_gap": {"available": True}})
    assert any(r["type"] == "research_gap" and "Global Fishing Watch" in r["action"] for r in missing)


def test_fishing_raises_confidence_and_a_missing_value_is_left_out_not_zero():
    w = dict(DEFAULT_WEIGHTS)
    base = {f: None for f in FACTORS} | {"protection_gap": 0.9, "biodiversity_value": 0.5, "species_sensitivity": 0.6}
    s_without, c_without = score(base, w)
    s_with, c_with = score({**base, "fishing_pressure": 0.9}, w)
    assert c_with > c_without and s_with > s_without
    # unknown fishing (NaN) behaves exactly like no data, never like 0
    assert score({**base, "fishing_pressure": math.nan}, w) == (s_without, c_without)
