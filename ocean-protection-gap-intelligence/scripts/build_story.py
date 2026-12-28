"""Story tables: where protection matters most, who is moving, and the facts the tour quotes.

Writes data/processed/story.json, read by GET /stats/story. It only reorders numbers that
already exist, so nothing here is a new measurement:
  - data/processed/country_stats.json  (protected share, important area, pressure level)
  - data/processed/timeline.json       (protected share by year)

Run from the repo root (no geometry, takes a second):
    .venv\\Scripts\\python.exe scripts/build_story.py --dry-run
    .venv\\Scripts\\python.exe scripts/build_story.py

Definitions (all stated again in the file's "notes"):
  uncovered important area = important_km2 - important_protected_km2 (as the country card shows it)
  pressure tier            = pressure_level from country_stats.json (thirds of AIS fishing hours per
                             1,000 km2 of EEZ, 2024, across countries; one year only)
  low protection           = under LOW_PROTECTION_PCT of national waters protected
  high protection          = at least HIGH_PROTECTION_PCT
  mover                    = change in the protected share between MOVER_FROM_YEAR and the last year
  stalled                  = low protection now and a change under STALLED_MAX_POINTS since MOVER_FROM_YEAR
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATS = ROOT / "data" / "processed" / "country_stats.json"
TIMELINE = ROOT / "data" / "processed" / "timeline.json"
OUT_DEFAULT = ROOT / "data" / "processed" / "story.json"

TIERS = ("high", "medium", "low")
LOW_PROTECTION_PCT = 10.0
HIGH_PROTECTION_PCT = 30.0
MOVER_FROM_YEAR = 2010
STALLED_MAX_POINTS = 1.0
LIST_LIMIT = 15
MIN_UNCOVERED_KM2 = 0.5  # less rounds to 0 km2 on the page: not a priority


def uncovered_km2(entry: dict) -> float | None:
    """Important area with no protection found (None when unknown): the same difference the country card shows."""
    imp, prot = entry.get("important_km2"), entry.get("important_protected_km2")
    return None if imp is None or prot is None else imp - prot  # kept exact: the page rounds once, the way the country card does


def country_row(iso3: str, entry: dict) -> dict:
    uncovered = uncovered_km2(entry)
    imp = entry.get("important_km2")
    return {
        "iso3": iso3,
        "name": entry.get("name"),
        "pressure_level": entry.get("pressure_level"),
        "pct_protected": entry.get("pct_protected"),
        "eez_km2": entry.get("eez_km2"),
        "important_km2": imp,
        "uncovered_important_km2": uncovered,
        "pct_important_uncovered": None if not imp or uncovered is None else round(100 * uncovered / imp, 1),
        "fishing_hours_per_1000km2": entry.get("fishing_hours_per_1000km2"),
    }


def _by_uncovered(rows: list[dict]) -> list[dict]:
    """Largest uncovered important area first; equal values in ISO3 order so the file is stable."""
    rows = sorted(rows, key=lambda r: r["iso3"])
    return sorted(rows, key=lambda r: r["uncovered_important_km2"], reverse=True)


def priority_tables(rows: list[dict]) -> dict[str, list[dict]]:
    """Per pressure tier: countries with uncovered important area, largest first."""
    out = {}
    for tier in TIERS:
        tier_rows = [r for r in rows if r["pressure_level"] == tier and (r["uncovered_important_km2"] or 0) >= MIN_UNCOVERED_KM2]
        out[tier] = _by_uncovered(tier_rows)
    return out


def quadrants(rows: list[dict]) -> dict:
    """High pressure with low protection, and low pressure with high protection."""
    known = [r for r in rows if r["pct_protected"] is not None]
    high_low = [r for r in known if r["pressure_level"] == "high" and r["pct_protected"] < LOW_PROTECTION_PCT]
    low_high = [r for r in known if r["pressure_level"] == "low" and r["pct_protected"] >= HIGH_PROTECTION_PCT]
    high_low = sorted(sorted(high_low, key=lambda r: r["iso3"]), key=lambda r: r["uncovered_important_km2"] or 0, reverse=True)
    low_high = sorted(sorted(low_high, key=lambda r: r["iso3"]), key=lambda r: r["pct_protected"], reverse=True)
    return {
        "low_protection_below_pct": LOW_PROTECTION_PCT,
        "high_protection_from_pct": HIGH_PROTECTION_PCT,
        "high_pressure_low_protection": high_low,
        "low_pressure_high_protection": low_high,
    }


def _year_index(years: list[int], year: int) -> int:
    return max(i for i, y in enumerate(years) if y <= year)


def movers(timeline: dict, names: dict[str, str] | None = None) -> dict:
    """Fastest growers and stalled countries since MOVER_FROM_YEAR, from the per-year table."""
    years = timeline["years"]
    start, last = _year_index(years, MOVER_FROM_YEAR), len(years) - 1
    rows = []
    for iso3, rec in timeline["countries"].items():
        pct = rec["pct_protected"]
        if pct[start] is None or pct[last] is None or not rec.get("eez_km2"):
            continue
        steps = [(pct[i + 1] - pct[i], years[i + 1]) for i in range(start, last) if pct[i] is not None and pct[i + 1] is not None]
        jump, jump_year = max(steps, default=(0.0, None))
        change = round(pct[last] - pct[start], 2)
        rows.append({
            "iso3": iso3,
            "name": rec.get("name") or (names or {}).get(iso3),
            "from_year": years[start],
            "to_year": years[last],
            "from_pct": pct[start],
            "to_pct": pct[last],
            "change_points": change,
            # How much of the change came in one year: a single large designation, not steady growth.
            "biggest_jump_points": round(jump, 2),
            "biggest_jump_year": jump_year if jump > 0 else None,
        })
    growers = sorted(sorted(rows, key=lambda r: r["iso3"]), key=lambda r: r["change_points"], reverse=True)
    stalled = [r for r in rows if r["to_pct"] < LOW_PROTECTION_PCT and r["change_points"] < STALLED_MAX_POINTS]
    stalled = sorted(sorted(stalled, key=lambda r: r["iso3"]), key=lambda r: r["to_pct"])
    return {
        "from_year": years[start],
        "to_year": years[last],
        "stalled_below_pct": LOW_PROTECTION_PCT,
        "stalled_change_under_points": STALLED_MAX_POINTS,
        "fastest": growers[:LIST_LIMIT],
        "stalled": stalled[:LIST_LIMIT],
        "stalled_count": len(stalled),
    }


def tour_facts(stats: dict, timeline: dict, priority: dict, quad: dict) -> dict:
    """The numbers the guided tour reads out. Everything is looked up, nothing is typed in."""
    years, world = timeline["years"], timeline["world"]
    i1990, last = _year_index(years, 1990), len(years) - 1
    rows = [country_row(c, e) for c, e in stats.items()]
    biggest_gap = _by_uncovered([r for r in rows if r["uncovered_important_km2"] is not None])[:1]
    top_pressure_gap = priority["high"][:1]
    return {
        "world_from_year": years[i1990],
        "world_from_pct": world["pct_protected"][i1990],
        "world_to_year": years[last],
        "world_to_pct": world["pct_protected"][last],
        "world_undated_km2": world["undated_km2"],
        "biggest_gap_country": biggest_gap[0] if biggest_gap else None,
        "high_pressure_low_protection_count": len(quad["high_pressure_low_protection"]),
        "top_pressure_gap_country": top_pressure_gap[0] if top_pressure_gap else None,
        "countries_with_figures": len(rows),
    }


def build(stats_file: dict, timeline_file: dict, pressure_file: dict | None = None) -> dict:
    stats = stats_file["countries"]
    rows = [country_row(c, e) for c, e in sorted(stats.items())]
    no_pressure = sum(1 for r in rows if r["pressure_level"] not in TIERS)
    priority = priority_tables(rows)
    quad = quadrants(rows)
    pressure = pressure_file or {}
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "week": stats_file.get("week"),
        "pressure_year": pressure.get("year") or next((r.get("pressure_year") for r in stats.values() if r.get("pressure_year")), None),
        "priority": {tier: priority[tier] for tier in TIERS},
        "quadrants": quad,
        "movers": movers(timeline_file),
        "tour": tour_facts(stats, timeline_file, priority, quad),
        "countries_without_pressure": no_pressure,
        "notes": [
            "Fishing pressure is Global Fishing Watch AIS apparent fishing hours for one year, per 1,000 km2 of a country's waters, ranked in thirds across countries. Small-scale fishing is under-represented and the high seas are not included.",
            "Uncovered important area is the part of a country's important areas (EBSA, IMMA, KBA) with no protection found. Large seas give large areas, so the share is shown next to the area.",
            f"Low protection means under {LOW_PROTECTION_PCT:g}% of national waters protected; high protection means {HIGH_PROTECTION_PCT:g}% or more.",
            f"Movers compare the protected share in {MOVER_FROM_YEAR} with the latest year. A designation year is not an enforcement year, and one large designation can explain most of a change.",
            "Indicative only; not a recommendation to protect an area.",
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="compute and report; write nothing")
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT)
    args = ap.parse_args()
    for path in (STATS, TIMELINE):
        if not path.exists():
            raise SystemExit(f"{path.relative_to(ROOT)} not found: build it first")
    stats = json.loads(STATS.read_text(encoding="utf-8"))
    timeline = json.loads(TIMELINE.read_text(encoding="utf-8"))
    pressure_path = ROOT / "data" / "processed" / "pressure" / "gfw_pressure.json"
    pressure = json.loads(pressure_path.read_text(encoding="utf-8")) if pressure_path.exists() else None
    story = build(stats, timeline, pressure)

    t = story["tour"]
    print(f"countries with figures: {t['countries_with_figures']}; without a pressure level: {story['countries_without_pressure']}")
    for tier in TIERS:
        top = story["priority"][tier][:3]
        print(f"  {tier:6} pressure: {len(story['priority'][tier])} countries; first: " + ", ".join(f"{r['iso3']} {r['uncovered_important_km2']:,.0f} km2" for r in top))
    q = story["quadrants"]
    print(f"  high pressure and under {q['low_protection_below_pct']:g}% protected: {len(q['high_pressure_low_protection'])}; "
          f"low pressure and {q['high_protection_from_pct']:g}%+ protected: {len(q['low_pressure_high_protection'])}")
    m = story["movers"]
    print(f"  fastest since {m['from_year']}: " + ", ".join(f"{r['iso3']} {r['change_points']:+.1f}" for r in m["fastest"][:4]) + f"; stalled: {m['stalled_count']}")
    print(f"  world {t['world_from_year']} {t['world_from_pct']}% -> {t['world_to_year']} {t['world_to_pct']}%")
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent, prefix=".build_") as tmp:
        staged = Path(tmp) / args.out.name
        staged.write_text(json.dumps(story, indent=1), encoding="utf-8")
        os.replace(staged, args.out)
    print(f"Written: {args.out} ({args.out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
