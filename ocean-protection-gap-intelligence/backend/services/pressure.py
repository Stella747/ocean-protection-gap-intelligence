"""Fishing pressure per country from Global Fishing Watch (GFW) AIS apparent fishing effort.

Built offline by scripts/build_pressure.py (needs GFW_API_TOKEN in solution/.env; the
deployed app never calls GFW). Method, as configured in backend/config/metrics.json
("pressure"):

- fishing_hours: apparent fishing hours in the sovereign's EEZs in one calendar year
  (GFW 4Wings report, dataset public-global-fishing-effort, 0.1 degree cells), EEZs
  assigned by ISO_SOV1 like scripts/build_stats.py (joint and overlapping-claim
  areas go to their first sovereign);
- fishing_hours_per_1000km2 = fishing_hours / eez_km2 * 1000 (comparable across sizes);
- pressure_level: "low" / "medium" / "high" by thirds (tertiles) of that density
  across all sovereigns with an EEZ.

Indicative only: AIS covers only vessels that carry and transmit it, so small-scale
fisheries are under-represented and coverage varies by region. Source credit (GFW
terms, CC BY-NC 4.0): "Global Fishing Watch. www.globalfishingwatch.org".
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

PRESSURE_DIR = Path("data/processed/pressure")
PRESSURE_PATH = PRESSURE_DIR / "gfw_pressure.json"
CITATION = "Global Fishing Watch (2026). AIS apparent fishing effort (public-global-fishing-effort). www.globalfishingwatch.org"
LEVELS = ("low", "medium", "high")

# Fields copied into each country of country_stats.json / country_protection.json.
STAT_FIELDS = ("pressure_level", "fishing_hours", "fishing_hours_per_1000km2", "pressure_year")


def level_for(density: float, thresholds: list[float]) -> str:
    """'low' below the first tertile, 'high' above the second, else 'medium'."""
    low_max, medium_max = thresholds
    if density <= low_max:
        return "low"
    if density <= medium_max:
        return "medium"
    return "high"


def tertiles(values: list[float]) -> list[float]:
    """The 1/3 and 2/3 quantiles (linear interpolation), so the levels split the
    countries into thirds. Needs at least 3 values."""
    vals = sorted(values)
    if len(vals) < 3:
        raise ValueError("need at least 3 countries to split into thirds")

    def q(p: float) -> float:
        pos = p * (len(vals) - 1)
        lo = int(pos)
        hi = min(lo + 1, len(vals) - 1)
        return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)

    return [round(q(1 / 3), 4), round(q(2 / 3), 4)]


def country_pressure(hours_by_country: dict[str, float], eez_km2: dict[str, float], year: int) -> dict[str, Any]:
    """{iso3: {fishing_hours, fishing_hours_per_1000km2, pressure_level, pressure_year}}
    plus the thresholds used. Countries with no EEZ area are left out."""
    density = {iso: hours_by_country.get(iso, 0.0) / km2 * 1000.0 for iso, km2 in eez_km2.items() if km2 and km2 > 0}
    cuts = tertiles(list(density.values()))
    countries = {
        iso: {
            "fishing_hours": round(hours_by_country.get(iso, 0.0), 1),
            "fishing_hours_per_1000km2": round(d, 3),
            "pressure_level": level_for(d, cuts),
            "pressure_year": year,
        }
        for iso, d in sorted(density.items())
    }
    return {"thresholds_per_1000km2": cuts, "countries": countries}


@lru_cache(maxsize=2)
def _load(mtime: float) -> dict:
    return json.loads(PRESSURE_PATH.read_text(encoding="utf-8"))


def load_pressure() -> dict | None:
    """The built pressure file, or None when scripts/build_pressure.py has not run."""
    if not PRESSURE_PATH.exists():
        return None
    return _load(PRESSURE_PATH.stat().st_mtime)


def apply_to_stats(stats: dict, pressure: dict | None = None) -> int:
    """Fill the pressure fields of every country in a stats file (country_stats.json or
    country_protection.json, both {"countries": {iso3: {...}}}). Returns how many were
    filled; countries without a value keep pressure_level None."""
    pressure = pressure if pressure is not None else load_pressure()
    if not pressure:
        return 0
    by_iso = pressure["countries"]
    filled = 0
    for iso, entry in stats.get("countries", {}).items():
        values = by_iso.get(iso.upper())
        if values:
            entry.update({k: values[k] for k in STAT_FIELDS})
            filled += 1
    notes = stats.setdefault("notes", []) if isinstance(stats.get("notes", []), list) else None
    if notes is not None:
        notes[:] = [n for n in notes if "pressure_level is null" not in n]
        line = (f"pressure_level: Global Fishing Watch AIS apparent fishing hours per 1,000 km2 of EEZ in "
                f"{pressure['year']}, split into thirds across countries (low / medium / high). Indicative: "
                "AIS under-represents small-scale fisheries.")
        if line not in notes:
            notes.append(line)
    return filled
