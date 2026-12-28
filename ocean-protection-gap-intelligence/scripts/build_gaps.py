"""Gaps: the unprotected part of every important area (EBSA, IMMA, KBA, ISRA).

Writes data/processed/gaps/week{N}.parquet and data/processed/gaps/manifest.json,
read by GET /gaps. Definitions (what is protected, which datasets are important)
live in backend/config/metrics.json and are shared with build_stats.py.

Usage (repo root; run scripts/build_data.py first):
    .venv\\Scripts\\python.exe scripts/build_gaps.py --only EBSA --dry-run
    .venv\\Scripts\\python.exe scripts/build_gaps.py --only EBSA --out C:\\temp\\gaps
    .venv\\Scripts\\python.exe scripts/build_gaps.py                 # write data/processed/gaps

Method: project every feature to the equal-area CRS of metrics.json, merge the
protected shapes that touch an important feature (overlaps count once), subtract
them, and keep the remainder as the gap with its area and percent of the feature.
Each gap gets iso3 = sovereign codes of the EEZ pieces it intersects (source value
kept as source_iso3; used as fallback when no EEZ is touched or the EEZ file is
missing). Gaps are not clipped to EEZs.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_stats as bs  # noqa: E402  (chdirs to the repo root, puts it on sys.path)

import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import shapely  # noqa: E402

ROOT = bs.ROOT
PROCESSED = bs.PROCESSED
OUT_DEFAULT = PROCESSED / "gaps"
EEZ_PARQUET = PROCESSED / "eez.parquet"
SIMPLIFY_DEFAULT = 0.005
COLUMNS = ["region_id", "dataset", "name", "iso3", "source_iso3", "area_km2", "gap_km2", "pct_unprotected", "geometry"]
# well_protected_week{N}.parquet: important areas with at least highly_protected.well_protected_min_pct
# percent inside highly protected MPAtlas zones (metrics.json). Read by GET /well-protected.
WELL_COLUMNS = ["region_id", "dataset", "name", "iso3", "source_iso3", "area_km2", "highly_protected_km2",
                "pct_highly_protected", "geometry"]
LIMITS = [
    "Protection means WDPA polygons (not Proposed) and MPAtlas zones as set in metrics.json; WDPA point sites are not protection.",
    "Gaps are not clipped to EEZs, so they are not comparable with country stats outside EEZ water.",
    "Geometry is the simplified snapshot geometry (about 550 m), then simplified again for display.",
    "area_km2 and gap_km2 are measured on the snapshot geometry in the equal-area CRS and can differ slightly from the source area_km2.",
    "A feature counts as fully protected when its gap rounds to 0.000 km2.",
]


def log(msg: str) -> None:
    print(msg, flush=True)


def simplify_display(geoms: np.ndarray, tolerance: float) -> tuple[np.ndarray, int]:
    """Fast simplification; shapes that collapse or turn invalid keep the original."""
    if tolerance <= 0 or len(geoms) == 0:
        return geoms, 0
    out = shapely.simplify(geoms, tolerance, preserve_topology=False)
    bad = shapely.is_empty(out) | ~shapely.is_valid(out)
    out[bad] = geoms[bad]
    return out, int(bad.sum())


def load_eez(crs: str):
    """EEZ pieces in the area CRS with their sovereign codes, or None if the file is missing."""
    if not EEZ_PARQUET.exists():
        return None
    eez = gpd.read_parquet(EEZ_PARQUET, columns=["ISO_SOV1", "geometry"])
    eez = eez[eez["ISO_SOV1"].notna()]
    geoms = bs.repair(np.asarray(eez.to_crs(crs).geometry.values))
    return shapely.STRtree(geoms), geoms, eez["ISO_SOV1"].astype(str).to_numpy()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="comma-separated important dataset ids (for example EBSA,IMMA)")
    ap.add_argument("--dry-run", action="store_true", help="compute and report; write nothing")
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT, help="output directory")
    ap.add_argument("--simplify", type=float, default=SIMPLIFY_DEFAULT, help="display simplification, degrees (0 = off)")
    args = ap.parse_args()
    cfg = json.loads(bs.CONFIG_PATH.read_text(encoding="utf-8"))
    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    crs = cfg["area_crs"]

    wanted = list(cfg["important"]["datasets"])
    if args.only:
        only = [d.strip().upper() for d in args.only.split(",") if d.strip()]
        unknown = [d for d in only if d not in wanted]
        if unknown:
            raise SystemExit(f"unknown important dataset(s) {unknown}; configured: {wanted}")
        wanted = [d for d in wanted if d in only]

    timings: dict[str, float] = {}
    t0 = time.time()
    feats, week, snap_name = bs.load_features(cfg, extra_columns=["name", "iso3", "area_km2"])
    timings["load"] = time.time() - t0
    imp_all = feats[feats["is_important"]]
    log(f"features: {len(feats)} (snapshot {snap_name}, week {week}) in {timings['load']:.1f}s")
    well_min = float(cfg["highly_protected"]["well_protected_min_pct"])

    t0 = time.time()
    datasets: dict[str, dict] = {}
    todo = []
    for ds in wanted:
        n = int((imp_all["dataset"] == ds).sum())
        if n == 0:
            log(f"  {ds}: no data in this snapshot, skipped")
            datasets[ds] = {"features": 0, "fully_protected": 0, "gap_features": 0, "area_km2": 0.0,
                            "gap_km2": 0.0, "errors": 0, "note": "no data"}
        else:
            todo.append(ds)
    prot_mask = feats["is_protected"].to_numpy()
    imp_mask = feats["is_important"].to_numpy() & feats["dataset"].isin(todo).to_numpy()
    prot_geoms = bs.repair(np.asarray(feats[prot_mask].to_crs(crs).geometry.values))
    imp = feats[imp_mask].reset_index(drop=True)
    imp_geoms = bs.repair(np.asarray(imp.to_crs(crs).geometry.values))
    tree = shapely.STRtree(prot_geoms)
    # Highly protected shapes (MPAtlas zones at the levels of metrics.json): for the share of each
    # important area that is highly protected, and the "well protected" list.
    high_geoms = bs.repair(np.asarray(feats[feats["is_highly"].to_numpy()].to_crs(crs).geometry.values))
    high_tree = shapely.STRtree(high_geoms)
    timings["project"] = time.time() - t0
    log(f"important features: {len(imp)}; protected shapes: {len(prot_geoms)}; projected in {timings['project']:.1f}s")

    t0 = time.time()
    keep_idx: list[int] = []
    gap_geoms: list = []
    areas: list[float] = []
    gaps: list[float] = []
    well_idx: list[int] = []  # important areas that are well protected (metrics.json)
    well_area: list[float] = []
    well_high: list[float] = []
    well_stats: dict[str, int] = {}
    well_errors: list[str] = []
    stats = {ds: {"features": 0, "fully_protected": 0, "gap_features": 0, "area_km2": 0.0, "gap_km2": 0.0, "errors": 0}
             for ds in todo}
    last = time.time()
    for i in range(len(imp)):
        ds = imp.at[i, "dataset"]
        st = stats[ds]
        st["features"] += 1
        try:
            g = imp_geoms[i]
            area = bs.area_km2(g)
            cand = tree.query(g, predicate="intersects")
            if len(cand):
                gap = shapely.difference(g, shapely.union_all(prot_geoms[cand]))
                gap = bs.polygonal(shapely.make_valid(gap)) if not gap.is_empty else gap
            else:
                gap = g
            gap_area = 0.0 if gap.is_empty else min(bs.area_km2(gap), area)
        except Exception as exc:  # noqa: BLE001
            st["errors"] += 1
            log(f"  {imp.at[i, 'region_id']} failed: {type(exc).__name__}: {str(exc)[:80]}")
            continue
        try:
            hcand = high_tree.query(g, predicate="intersects")
            high_area = 0.0
            if len(hcand) and area > 0:
                inside = shapely.intersection(g, shapely.union_all(high_geoms[hcand]))
                inside = bs.polygonal(shapely.make_valid(inside)) if not inside.is_empty else inside
                high_area = 0.0 if inside.is_empty else min(bs.area_km2(inside), area)
            pct_high = 100 * high_area / area if area > 0 else 0.0
            if pct_high >= well_min:
                well_idx.append(i)
                well_area.append(area)
                well_high.append(high_area)
                well_stats[ds] = well_stats.get(ds, 0) + 1
        except Exception as exc:  # noqa: BLE001
            well_errors.append(str(imp.at[i, "region_id"]))
            log(f"  {imp.at[i, 'region_id']} highly protected share failed: {type(exc).__name__}: {str(exc)[:80]}")
        st["area_km2"] += area
        if round(gap_area, 3) <= 0:
            st["fully_protected"] += 1
            continue
        st["gap_features"] += 1
        st["gap_km2"] += gap_area
        keep_idx.append(i)
        gap_geoms.append(gap)
        areas.append(area)
        gaps.append(gap_area)
        if time.time() - last > 30:
            log(f"  ... {i + 1}/{len(imp)} features")
            last = time.time()
    timings["gaps"] = time.time() - t0
    log(f"gap overlay of {len(imp)} features in {timings['gaps']:.1f}s")

    # Countries from the EEZ pieces each gap touches.
    t0 = time.time()
    eez = load_eez(crs)
    rows = imp.iloc[keep_idx].reset_index(drop=True)
    source_iso3 = rows["iso3"].where(rows["iso3"].notna(), None).tolist()
    iso3 = list(source_iso3)
    if eez is not None and gap_geoms:
        etree, egeoms, ecodes = eez
        garr = np.asarray(gap_geoms, dtype=object)
        gi, ei = etree.query(garr, predicate="intersects")
        found: dict[int, set] = {}
        for a, b in zip(gi, ei):
            found.setdefault(int(a), set()).add(ecodes[b])
        for a, codes in found.items():
            iso3[a] = ";".join(sorted(codes))
    timings["countries"] = time.time() - t0
    eez_note = "ok" if eez is not None else "data/processed/eez.parquet missing: iso3 kept from the source"
    log(f"countries assigned in {timings['countries']:.1f}s ({eez_note})")

    t0 = time.time()
    if gap_geoms:
        back = gpd.GeoSeries(gap_geoms, crs=crs).to_crs("EPSG:4326")
        disp, kept = simplify_display(np.asarray(back.values, dtype=object), args.simplify)
    else:
        disp, kept = np.array([], dtype=object), 0
    out = gpd.GeoDataFrame({
        "region_id": rows["region_id"], "dataset": rows["dataset"], "name": rows["name"],
        "iso3": iso3, "source_iso3": source_iso3,
        "area_km2": np.round(areas, 3), "gap_km2": np.round(gaps, 3),
        "pct_unprotected": np.round([100 * g / a if a > 0 else 0.0 for g, a in zip(gaps, areas)], 2),
    }, geometry=disp, crs="EPSG:4326")[COLUMNS]
    out["area_km2"] = np.maximum(out["area_km2"], out["gap_km2"])
    timings["finish"] = time.time() - t0
    log(f"simplified {len(out)} gaps at {args.simplify} deg ({kept} kept unchanged) in {timings['finish']:.1f}s")

    # Well protected important areas: the whole feature (not a gap), with the share inside
    # highly protected zones; countries from the EEZ pieces it touches, like the gaps.
    t0 = time.time()
    wrows = imp.iloc[well_idx].reset_index(drop=True)
    w_source_iso3 = wrows["iso3"].where(wrows["iso3"].notna(), None).tolist()
    w_iso3 = list(w_source_iso3)
    if eez is not None and len(wrows):
        etree, egeoms, ecodes = eez
        warr = np.asarray([imp_geoms[i] for i in well_idx], dtype=object)
        wi, ei = etree.query(warr, predicate="intersects")
        wfound: dict[int, set] = {}
        for a, b in zip(wi, ei):
            wfound.setdefault(int(a), set()).add(ecodes[b])
        for a, codes in wfound.items():
            w_iso3[a] = ";".join(sorted(codes))
    if len(wrows):
        wback = gpd.GeoSeries([imp_geoms[i] for i in well_idx], crs=crs).to_crs("EPSG:4326")
        wdisp, _ = simplify_display(np.asarray(wback.values, dtype=object), args.simplify)
    else:
        wdisp = np.array([], dtype=object)
    well = gpd.GeoDataFrame({
        "region_id": wrows["region_id"], "dataset": wrows["dataset"], "name": wrows["name"],
        "iso3": w_iso3, "source_iso3": w_source_iso3,
        "area_km2": np.round(well_area, 3), "highly_protected_km2": np.round(well_high, 3),
        "pct_highly_protected": np.round([100 * h / a if a > 0 else 0.0 for h, a in zip(well_high, well_area)], 2),
    }, geometry=wdisp, crs="EPSG:4326")[WELL_COLUMNS]
    timings["well_protected"] = time.time() - t0
    log(f"well protected (>= {well_min:g}% in highly protected zones): {len(well)} important areas "
        f"{dict(sorted(well_stats.items()))}; {len(well_errors)} failed; {timings['well_protected']:.1f}s")

    for ds, st in stats.items():
        st["area_km2"] = round(st["area_km2"], 1)
        st["gap_km2"] = round(st["gap_km2"], 1)
        st["well_protected"] = int(well_stats.get(ds, 0))
        datasets[ds] = st
    manifest = {
        "built_at": built_at, "week": week, "snapshot": snap_name,
        "simplify_tolerance_deg": args.simplify, "config": cfg,
        "eez_countries": eez_note, "datasets": datasets, "notes": LIMITS,
        "well_protected": {
            "file": f"well_protected_week{week}.parquet", "min_pct_highly_protected": well_min,
            "levels": cfg["highly_protected"]["levels"], "features": int(len(well)),
            "by_dataset": dict(sorted(well_stats.items())), "errors": well_errors,
            "highly_protected_shapes": int(len(high_geoms)),
        },
    }

    log("\nSummary")
    for ds, st in datasets.items():
        log(f"  {ds}: {st}")
    errors = sum(s["errors"] for s in datasets.values())
    log(f"  gap rows: {len(out)}; errors: {errors}")
    ebsa = out[out["dataset"] == "EBSA"]
    if len(ebsa):
        log(f"  EBSA gaps with at least one country: {int(ebsa['iso3'].notna().sum())} of {len(ebsa)}")
    log("  timings: " + ", ".join(f"{k}={v:.1f}s" for k, v in timings.items()))

    if args.dry_run:
        log("\nDry run: nothing written.")
        return 0
    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=out_dir, prefix=".build_"))
    try:
        out.to_parquet(tmp / f"week{week}.parquet", index=False)
        well.to_parquet(tmp / f"well_protected_week{week}.parquet", index=False)
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        for f in tmp.iterdir():
            os.replace(f, out_dir / f.name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log(f"\nWritten: {out_dir / f'week{week}.parquet'}, well_protected_week{week}.parquet and manifest.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
