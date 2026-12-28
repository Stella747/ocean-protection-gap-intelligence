"""Build the processed data the API serves.

Writes (under data/processed/):
  releases/week{N}.parquet  cumulative weekly snapshots read by GET /regions
  ground_truth.json         reference counts behind /health, /countries,
                            /stats/summary and /quality/report
  manifest.json             which inputs and settings produced this build

Usage (repo root):
    .venv\\Scripts\\python.exe scripts/build_data.py --dry-run   # load, check, report; writes nothing
    .venv\\Scripts\\python.exe scripts/build_data.py             # write the outputs

Which datasets exist, and in which week each is released, is defined in
backend/core/registry.py. Re-run after any new or updated raw data lands.
Datasets with no data yet (for example KBA before its release) are skipped.

Conventions (the code and portal do not define these; change here if the
organizers say otherwise):
  * A record whose ISO3 field lists several countries ("FRA;GBR") counts for,
    and credits its full area to, each country.
  * Only 3-letter alphabetic codes count as countries; "ABNJ" (areas beyond
    national jurisdiction) is ignored.
  * The country list and per-country counts come from WDPA records only.
  * "Duplicate" means a repeated region_id (dataset + source id). WDPA SITE_ID
    legitimately repeats across the parcels of one site, so it is not used.
  * "Invalid geometry" means shapely reports the geometry as not valid.
  * A name or ISO3 is "missing" when it is null or blank.
  * Snapshot geometry is simplified (default 0.005 degrees, about 550 m) for
    display; the loaders still return full geometry for other calculations.
    Raw WDPA has about 79 million vertices (a 1 GB snapshot), so this is needed.
    Topology-preserving simplification takes over 10 minutes, so the fast mode is
    used, and any shape that would collapse to nothing (about a quarter of WDPA
    at this tolerance) or become invalid keeps its original geometry.
  * MPAtlas is supplementary: it is not in the weekly snapshots or the totals.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)  # the loaders use paths relative to the repo root

import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import shapely  # noqa: E402

from backend.core.registry import REGISTRY  # noqa: E402
from backend.core.schema import Dataset, validate_common_gdf  # noqa: E402

OUT_DEFAULT = ROOT / "data" / "processed"
SIMPLIFY_DEFAULT = 0.005


def log(msg: str) -> None:
    print(msg, flush=True)


def rel(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def describe(path: Path) -> dict:
    p = Path(path)
    if not p.exists():
        return {"path": rel(p), "exists": False}
    if p.is_dir():
        files = [f for f in p.rglob("*") if f.is_file()]
        return {"path": rel(p), "exists": True, "files": len(files), "bytes": sum(f.stat().st_size for f in files)}
    st = p.stat()
    return {
        "path": rel(p),
        "exists": True,
        "bytes": st.st_size,
        "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
    }


def git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


def country_codes(value) -> list[str]:
    if not isinstance(value, str):
        return []
    codes = [c.strip().upper() for c in value.split(";")]
    return [c for c in codes if len(c) == 3 and c.isalpha()]


def is_blank(series: pd.Series) -> pd.Series:
    return series.isna() | (series.astype(str).str.strip() == "")


def load_all_specs() -> tuple[dict, dict]:
    """Run each registered loader. Returns (frames with data, status per id)."""
    frames, status = {}, {}
    for spec in REGISTRY:
        t0 = time.time()
        gdf = spec.loader()
        if len(gdf) == 0:
            log(f"  {spec.id}: no data yet, skipped")
            status[spec.id] = "no data"
            continue
        problems = validate_common_gdf(gdf)
        if problems:
            raise SystemExit(f"{spec.id} failed schema validation: {problems}")
        log(f"  {spec.id}: {len(gdf)} rows in {time.time() - t0:.1f}s, schema ok")
        frames[spec.id] = gdf
        status[spec.id] = "loaded"
    return frames, status


def build_ground_truth(frames: dict, generated_at: str) -> dict:
    graded = [s for s in REGISTRY if s.graded and s.id in frames]
    sources: dict = {}
    country_counts: Counter = Counter()

    if Dataset.WDPA in frames:
        wdpa = frames[Dataset.WDPA]
        is_point = wdpa.geometry.geom_type.str.contains("Point")
        for key, part in (("wdpa_polygons", wdpa[~is_point]), ("wdpa_points", wdpa[is_point])):
            area: Counter = Counter()
            for iso, a in zip(part["iso3"], part["area_km2"]):
                for code in country_codes(iso):
                    country_counts[code] += 1
                    if a == a:  # not NaN
                        area[code] += float(a)
            sources[key] = {
                "record_count": int(len(part)),
                "country_area_km2": {c: round(v, 2) for c, v in sorted(area.items())},
                "missing_name_count": int(is_blank(part["name"]).sum()),
                "missing_iso3_count": int(is_blank(part["iso3"]).sum()),
            }
    for spec in graded:
        if spec.id != Dataset.WDPA:
            sources[spec.id.lower()] = {"record_count": int(len(frames[spec.id]))}

    all_ids = pd.concat([frames[s.id]["region_id"] for s in graded], ignore_index=True)
    invalid = sum(int((~frames[s.id].geometry.is_valid).sum()) for s in graded)
    return {
        "generated_at": generated_at,
        "countries": sorted(country_counts),
        "country_counts": dict(sorted(country_counts.items())),
        "sources": sources,
        "totals": {
            "record_count": int(len(all_ids)),
            "duplicate_site_id_count": int(all_ids.duplicated().sum()),
            "invalid_geometry_count": invalid,
        },
    }


def simplified(gdf: gpd.GeoDataFrame, tolerance: float) -> gpd.GeoDataFrame:
    """Fast (non topology-preserving) simplification for display. Shapes that
    collapse to nothing or turn invalid keep their original geometry."""
    if tolerance <= 0:
        return gdf
    original = np.asarray(gdf.geometry.values)
    result = shapely.simplify(original, tolerance, preserve_topology=False)
    fallback = shapely.is_empty(result) | ~shapely.is_valid(result)
    result[fallback] = original[fallback]
    log(f"    simplified {len(gdf)} shapes; {int(fallback.sum())} kept unchanged")
    out = gdf.copy()
    out["geometry"] = gpd.GeoSeries(result, crs=gdf.crs, index=gdf.index)
    return out


def build_weeks(frames: dict, tolerance: float) -> dict:
    """Cumulative weekly snapshots: week N holds every dataset released by week N."""
    weekly = [s for s in REGISTRY if s.week is not None and s.id in frames]
    if not weekly:
        return {}
    simp = {s.id: simplified(frames[s.id], tolerance) for s in weekly}
    weeks = {}
    for n in range(1, max(s.week for s in weekly) + 1):
        ids = [s.id for s in weekly if s.week <= n]
        if ids:
            weeks[n] = gpd.GeoDataFrame(
                pd.concat([simp[i] for i in ids], ignore_index=True), geometry="geometry", crs="EPSG:4326"
            )
    return weeks


def build_manifest(frames: dict, status: dict, weeks: dict, tolerance: float, built_at: str) -> dict:
    return {
        "built_at": built_at,
        "git_commit": git_commit(),
        "simplify_tolerance_deg": tolerance,
        "datasets": {
            s.id: {
                "week": s.week,
                "graded": s.graded,
                "status": status.get(s.id, "not run"),
                "rows": int(len(frames[s.id])) if s.id in frames else 0,
                "inputs": [describe(p) for p in s.inputs()],
            }
            for s in REGISTRY
        },
        "weeks": {
            str(n): {
                "file": f"releases/week{n}.parquet",
                "rows": int(len(g)),
                "datasets": sorted(g["dataset"].unique().tolist()),
            }
            for n, g in weeks.items()
        },
    }


def write_outputs(out_dir: Path, weeks: dict, ground_truth: dict, manifest: dict) -> list[Path]:
    """Stage every file in a temp dir inside out_dir, then move each into place."""
    (out_dir / "releases").mkdir(parents=True, exist_ok=True)
    staged = []
    with tempfile.TemporaryDirectory(dir=out_dir, prefix=".build_") as tmp:
        tmp = Path(tmp)
        for n, gdf in weeks.items():
            p = tmp / f"week{n}.parquet"
            gdf.to_parquet(p, compression="zstd")
            staged.append((p, out_dir / "releases" / p.name))
        for name, obj in (("ground_truth.json", ground_truth), ("manifest.json", manifest)):
            p = tmp / name
            p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
            staged.append((p, out_dir / name))
        for src, dst in staged:
            os.replace(src, dst)
    return [dst for _src, dst in staged]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="load, check and report; write nothing")
    ap.add_argument("--simplify", type=float, default=SIMPLIFY_DEFAULT, help="snapshot simplification, degrees (0 = off)")
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT, help="output directory")
    args = ap.parse_args()

    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    log("Loading datasets:")
    frames, status = load_all_specs()
    if not frames:
        log("No datasets could be loaded; nothing to build.")
        return 1

    log("Computing ground truth ...")
    t0 = time.time()
    ground_truth = build_ground_truth(frames, built_at)
    log(f"  done in {time.time() - t0:.1f}s")

    log(f"Building weekly snapshots (simplify={args.simplify}) ...")
    t0 = time.time()
    weeks = build_weeks(frames, args.simplify)
    log(f"  done in {time.time() - t0:.1f}s")
    manifest = build_manifest(frames, status, weeks, args.simplify, built_at)

    log("\nSummary")
    for n, g in weeks.items():
        log(f"  week{n}: {len(g)} rows, datasets {sorted(g['dataset'].unique().tolist())}")
    t = ground_truth["totals"]
    log(f"  ground truth: total={t['record_count']} duplicates={t['duplicate_site_id_count']} invalid_geometries={t['invalid_geometry_count']}")
    log(f"  countries={len(ground_truth['countries'])} sources={ {k: v['record_count'] for k, v in ground_truth['sources'].items()} }")

    if args.dry_run:
        log("\nDry run: nothing written.")
        return 0
    written = write_outputs(args.out, weeks, ground_truth, manifest)
    log("\nWritten:")
    for p in written:
        log(f"  {rel(p)}  ({p.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())