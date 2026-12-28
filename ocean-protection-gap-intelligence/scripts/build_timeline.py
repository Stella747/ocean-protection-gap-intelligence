"""Protection timeline: how much of each country's sea was protected, year by year.

Writes data/processed/timeline.json, read by GET /stats/timeline. It uses the same
method as scripts/build_stats.py (exact overlay inside each EEZ piece, merged shapes
count once, definitions from backend/config/metrics.json), but counts only the
protected sites designated up to each checkpoint year, so the last checkpoint
plus the "year not recorded" area equals today's country_stats.json.

Usage (repo root; run scripts/build_data.py and scripts/build_stats.py's inputs first):
    .venv\\Scripts\\python.exe scripts/build_timeline.py --only FJI,PLW --dry-run
    .venv\\Scripts\\python.exe scripts/build_timeline.py --dry-run    # all, writes nothing
    .venv\\Scripts\\python.exe scripts/build_timeline.py              # write the file

Year of a protected site: WDPA STATUS_YR, MPAtlas designated_date (backend/core/years.py).
A site with no usable year is never placed on the timeline: its extra area (what it
adds beyond the dated sites) is reported as undated_km2. Important areas (EBSA, IMMA,
KBA) have no designation year and always count in full, so "unprotected important
area" in year Y means: today's important areas not covered by protection as of Y.
This is today's boundaries filtered by year, not a historical map.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.chdir(ROOT)

import numpy as np  # noqa: E402
import pyogrio  # noqa: E402
import shapely  # noqa: E402

from backend.core.years import MAX_YEAR, usable_year  # noqa: E402
from build_stats import (  # noqa: E402
    CONFIG_PATH, PROCESSED, area_km2, load_features, log, repair,
)

OUT_DEFAULT = PROCESSED / "timeline.json"


def default_checkpoints() -> list[int]:
    """Decades up to 1980, then every year to the data release year."""
    return [1950, 1960, 1970, 1980] + list(range(1990, MAX_YEAR + 1))


def site_year(dataset: str, metadata) -> int | None:
    """Designation year of one protected site, or None when not recorded."""
    try:
        meta = json.loads(metadata) if isinstance(metadata, str) else (metadata or {})
    except ValueError:
        return None
    if dataset == "MPATLAS":
        return usable_year(meta.get("designated_date"))
    return usable_year(meta.get("STATUS_YR"))


def piece_timeline(g, idx, is_prot, is_imp, years, geoms, checkpoints) -> dict:
    """Areas (km2) inside one EEZ piece, per checkpoint year.

    g: the piece geometry; idx: indexes of the features touching it; is_prot / is_imp:
    boolean arrays over all features; years: float array over all features (NaN =
    not recorded); geoms: all feature geometries (equal-area CRS, repaired).
    Returns lists aligned with `checkpoints`:
      protected_km2[i]            protected area of sites designated up to checkpoints[i]
      important_protected_km2[i]  important area covered by those sites
    plus protected_all_km2 / important_protected_all_km2 (every in-force site, dated or
    not, the same numbers build_stats.py gives), important_km2, eez_km2 and
    undated_km2 (area the sites with no year add beyond the dated ones).
    """
    empty = shapely.Polygon()
    prot_idx = idx[is_prot[idx]]
    imp_idx = idx[is_imp[idx]]
    imp_clip = shapely.intersection(g, shapely.union_all(geoms[imp_idx])) if len(imp_idx) else empty

    def covered(prot_geom) -> float:
        if prot_geom.is_empty or imp_clip.is_empty:
            return 0.0
        return area_km2(shapely.intersection(imp_clip, prot_geom))

    dated = prot_idx[~np.isnan(years[prot_idx])]
    running = empty
    prev = -np.inf
    prot_by_year, imp_by_year = [], []
    cur_prot = cur_imp = 0.0
    for year in checkpoints:
        delta = dated[(years[dated] > prev) & (years[dated] <= year)]
        if len(delta):
            running = shapely.union(running, shapely.intersection(g, shapely.union_all(geoms[delta])))
            cur_prot, cur_imp = area_km2(running), covered(running)
        prot_by_year.append(cur_prot)
        imp_by_year.append(cur_imp)
        prev = year

    if len(prot_idx):
        everything = shapely.intersection(g, shapely.union_all(geoms[prot_idx]))
    else:
        everything = empty
    all_prot = area_km2(everything)
    return {
        "eez_km2": area_km2(g),
        "important_km2": area_km2(imp_clip),
        "protected_km2": prot_by_year,
        "important_protected_km2": imp_by_year,
        "protected_all_km2": all_prot,
        "important_protected_all_km2": covered(everything),
        "undated_km2": max(0.0, all_prot - cur_prot),
    }


def pct(a: float, b: float):
    return round(100 * a / b, 2) if b > 0 else None


def finish(acc: dict) -> dict:
    """Round a summed accumulator into the output record (lists aligned with the years)."""
    eez, imp = acc["eez_km2"], acc["important_km2"]
    prot, ip = acc["protected_km2"], acc["important_protected_km2"]
    return {
        "eez_km2": round(eez, 1),
        "important_km2": round(imp, 1),
        "protected_km2": [round(v, 1) for v in prot],
        "pct_protected": [pct(v, eez) for v in prot],
        "unprotected_important_km2": [round(max(imp - v, 0.0), 1) for v in ip],
        "pct_important_protected": [pct(v, imp) for v in ip],
        "undated_km2": round(acc["undated_km2"], 1),
        "protected_all_km2": round(acc["protected_all_km2"], 1),
        "important_protected_all_km2": round(acc["important_protected_all_km2"], 1),
    }


def new_acc(n: int) -> dict:
    return {
        "eez_km2": 0.0, "important_km2": 0.0, "protected_all_km2": 0.0,
        "important_protected_all_km2": 0.0, "undated_km2": 0.0,
        "protected_km2": [0.0] * n, "important_protected_km2": [0.0] * n,
    }


def add_piece(acc: dict, piece: dict) -> None:
    for key in ("eez_km2", "important_km2", "protected_all_km2", "important_protected_all_km2", "undated_km2"):
        acc[key] += piece[key]
    for key in ("protected_km2", "important_protected_km2"):
        acc[key] = [a + b for a, b in zip(acc[key], piece[key])]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="comma-separated sovereign ISO3 codes (trial run)")
    ap.add_argument("--dry-run", action="store_true", help="compute and report; write nothing")
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT)
    args = ap.parse_args()
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    checkpoints = default_checkpoints()

    t0 = time.time()
    feats, week, snap_name = load_features(cfg, extra_columns=["metadata"])
    years = np.array(
        [np.nan if y is None else float(y) for y in (site_year(d, m) for d, m in zip(feats["dataset"], feats["metadata"]))]
    )
    prot_years = years[feats["is_protected"].to_numpy()]
    log(f"features: {len(feats)} (snapshot {snap_name}, week {week}); protected sites {len(prot_years)}, "
        f"with a year {int((~np.isnan(prot_years)).sum())}, without {int(np.isnan(prot_years).sum())} "
        f"in {time.time()-t0:.1f}s")

    t0 = time.time()
    shp = next(Path("data/raw/EEZ").rglob("*.shp"))
    where = "EEZ_MRGID <> 0 AND ISO_SOV1 IS NOT NULL"
    if args.only:
        codes = ",".join(f"'{c.strip().upper()}'" for c in args.only.split(","))
        where += f" AND ISO_SOV1 IN ({codes})"
    eez = pyogrio.read_dataframe(str(shp), where=where, columns=["EEZ_MRGID", "EEZ", "SOVEREIGN1", "ISO_SOV1"])
    log(f"EEZ pieces: {len(eez)} for {eez['ISO_SOV1'].nunique()} sovereigns in {time.time()-t0:.1f}s")

    t0 = time.time()
    crs = cfg["area_crs"]
    geoms = repair(np.asarray(feats.to_crs(crs).geometry.values))
    eez_g = repair(np.asarray(eez.to_crs(crs).geometry.values))
    tree = shapely.STRtree(geoms)
    is_prot = feats["is_protected"].to_numpy()
    is_imp = feats["is_important"].to_numpy()
    log(f"projected and repaired in {time.time()-t0:.1f}s")

    t0 = time.time()
    n = len(checkpoints)
    accs: dict = defaultdict(lambda: new_acc(n))
    names: dict = {}
    errors = 0
    for i in range(len(eez)):
        row = eez.iloc[i]
        sov = row["ISO_SOV1"]
        names[sov] = row["SOVEREIGN1"]
        g = eez_g[i]
        idx = tree.query(g, predicate="intersects")
        try:
            piece = piece_timeline(g, idx, is_prot, is_imp, years, geoms, checkpoints)
        except Exception as exc:  # noqa: BLE001
            errors += 1
            log(f"  piece {row['EEZ_MRGID']} ({row['EEZ']}) failed: {type(exc).__name__}: {str(exc)[:80]}")
            continue
        add_piece(accs[sov], piece)
    log(f"timeline of {len(eez)} pieces in {time.time()-t0:.1f}s, errors={errors}")

    world = new_acc(n)
    for acc in accs.values():
        add_piece(world, acc)
    countries = {sov: {"name": names[sov], **finish(acc)} for sov, acc in sorted(accs.items())}
    result = {
        "generated_at": built_at,
        "week": week,
        "snapshot": snap_name,
        "years": checkpoints,
        "world": {"name": "All national waters (EEZs)", **finish(world)},
        "countries": countries,
        "notes": [
            "A designation year is when a site was designated, not when protection began to be enforced.",
            "Today's boundaries filtered by year: this is not a historical map. Sites that were later redrawn or merged appear at their current shape.",
            "Sites with no recorded year are not placed on the timeline. The extra area they add is shown separately: the last year plus that area is today's total protected area.",
            "Important areas (EBSA, IMMA, KBA) have no designation year and count in full in every year.",
            "National waters only: the high seas are not included. WDPA point sites and Proposed sites are not counted.",
        ],
    }
    last = len(checkpoints) - 1
    log("\nSummary")
    for c in [c for c in ("FJI", "PLW", "AUS", "FRA", "GBR", "USA", "BRA", "NOR") if c in countries]:
        v = countries[c]
        log(f"  {c} {v['name'][:16]:16} 1990={v['pct_protected'][4]}% 2010={v['pct_protected'][24]}% "
            f"{checkpoints[last]}={v['pct_protected'][last]}% undated={v['undated_km2']} km2")
    w = result["world"]
    log(f"  world: {w['pct_protected'][last]}% protected at {checkpoints[last]}; undated {w['undated_km2']:,.0f} km2")

    if args.dry_run:
        log("\nDry run: nothing written.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent, prefix=".build_") as tmp:
        staged = Path(tmp) / args.out.name
        staged.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
        os.replace(staged, args.out)
    log(f"\nWritten: {args.out} ({args.out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
