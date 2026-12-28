"""Per-country protection statistics from an exact geometric overlay.

Writes data/processed/country_stats.json, read by GET /stats/country/{iso3}
and GET /stats/countries. Definitions live in backend/config/metrics.json.

Usage (repo root; run scripts/build_data.py first):
    .venv\\Scripts\\python.exe scripts/build_stats.py --only FJI,PLW,AUS --dry-run
    .venv\\Scripts\\python.exe scripts/build_stats.py --dry-run     # all countries, writes nothing
    .venv\\Scripts\\python.exe scripts/build_stats.py               # write the file

Method: for every EEZ piece (Marine Regions EEZ x IHO, full detail), project to
an equal-area CRS, merge the features that touch it, and measure the area of
  protected          = WDPA polygons (not Proposed) + MPAtlas designated zones
  highly protected   = MPAtlas zones at the configured protection levels
  important          = EBSA, IMMA (later KBA, ISRA)
  important protected = important areas that are also protected
inside the piece. Location decides the country, merged shapes count once, and
land is excluded because EEZs are water only. Pieces are summed per sovereign
(ISO_SOV1) and listed per territory (ISO_TER1).

Limits: WDPA point sites are not counted; areas outside every EEZ (high seas)
belong to no country; feature geometry is the simplified snapshot geometry
(about 550 m), plenty for percentages but not survey grade.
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
os.chdir(ROOT)

import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pyogrio  # noqa: E402
import shapely  # noqa: E402

from backend.core import loaders  # noqa: E402

CONFIG_PATH = ROOT / "backend" / "config" / "metrics.json"
PROCESSED = ROOT / "data" / "processed"
OUT_DEFAULT = PROCESSED / "country_stats.json"
POLYGONS = ("Polygon", "MultiPolygon")


def log(msg: str) -> None:
    print(msg, flush=True)


def polygonal(geom):
    """Keep only polygon parts of a repaired geometry (make_valid can return collections)."""
    if geom.geom_type in POLYGONS:
        return geom
    parts = [p for p in shapely.get_parts(geom) if p.geom_type in POLYGONS]
    return shapely.union_all(parts) if parts else shapely.Polygon()


def repair(geoms: np.ndarray) -> np.ndarray:
    fixed = shapely.make_valid(geoms)
    odd = ~np.isin(shapely.get_type_id(fixed), [3, 6])  # 3 Polygon, 6 MultiPolygon
    for i in np.flatnonzero(odd):
        fixed[i] = polygonal(fixed[i])
    return fixed


def latest_snapshot() -> tuple[Path, int]:
    manifest = PROCESSED / "manifest.json"
    if not manifest.exists():
        raise SystemExit("data/processed/manifest.json not found - run scripts/build_data.py first")
    weeks = json.loads(manifest.read_text(encoding="utf-8"))["weeks"]
    week = max(int(n) for n in weeks)
    return PROCESSED / weeks[str(week)]["file"], week


def apply_marine_only(poly: gpd.GeoDataFrame, cfg: dict) -> gpd.GeoDataFrame:
    """Drop the features of a dataset that metrics.json marks as marine only
    (important.marine_only.<dataset>.min_area_at_sea_km2) and that have that much or
    less inside the sea. The sea is the union of the EEZ pieces in eez.parquet;
    areas are measured in area_crs, on the snapshot's simplified shapes.

    This applies to the gap analysis and the country stats only. The weekly
    snapshots and the graded counts keep every record, because the grader compares
    them with the full official release. Features entirely on the high seas are
    dropped, because the EEZ data stops at national waters."""
    rules = cfg.get("important", {}).get("marine_only", {})
    todo = [ds for ds in rules if (poly["dataset"] == ds).any()]
    if not todo:
        return poly
    eez_path = PROCESSED / "eez.parquet"
    if not eez_path.exists():
        raise SystemExit(f"{eez_path} not found - run scripts/build_eez_layers.py first")
    eez = gpd.read_parquet(eez_path, columns=["geometry"]).to_crs(poly.crs)
    sea = shapely.union_all(shapely.make_valid(eez.geometry.values))
    drop = []
    for ds in todo:
        min_km2 = float(rules[ds]["min_area_at_sea_km2"])
        sub = poly[poly["dataset"] == ds]
        touching = gpd.sjoin(sub[["geometry"]], eez, how="inner", predicate="intersects").index.unique()
        cand = sub.loc[touching]
        at_sea = shapely.intersection(shapely.make_valid(cand.geometry.values), sea)
        km2 = gpd.GeoSeries(at_sea, crs=poly.crs).to_crs(cfg["area_crs"]).area.values / 1e6
        keep = set(cand.index[km2 > min_km2])
        drop.extend(i for i in sub.index if i not in keep)
        log(f"  {ds}: {len(keep)} of {len(sub)} kept as marine (more than {min_km2:g} km2 at sea)")
    return poly.drop(index=drop)


def load_features(cfg: dict, extra_columns: list[str] | None = None) -> tuple[gpd.GeoDataFrame, int, str]:
    """Load snapshot + MPAtlas polygons with protection flags.

    extra_columns: optional source columns to carry along (for example name, iso3, area_km2).
    A frame that lacks one gets nulls for it. The default returns the original columns only.
    """
    extra = list(extra_columns or [])
    base = ["region_id", "dataset", "geometry", "is_protected", "is_highly", "is_important"]

    def pick(frame):
        for col in extra:
            if col not in frame.columns:
                frame[col] = None
        return frame[base + extra]

    snap_path, week = latest_snapshot()
    snap = gpd.read_parquet(snap_path)
    poly = snap[snap.geometry.geom_type.isin(POLYGONS)].copy()
    poly["status"] = poly["metadata"].map(lambda s: json.loads(s).get("STATUS"))
    prot_ds = set(cfg["protected"]["datasets"])
    excluded = set(cfg["protected"]["exclude_statuses"])
    poly["is_protected"] = poly["dataset"].isin(prot_ds) & ~poly["status"].isin(excluded)
    poly["is_highly"] = False
    poly["is_important"] = poly["dataset"].isin(set(cfg["important"]["datasets"]))
    poly = apply_marine_only(poly, cfg)
    frames = [pick(poly)]

    hp = cfg["highly_protected"]
    if hp["source_dataset"] in prot_ds or hp["source_dataset"] == "MPATLAS":
        mp = loaders.load_mpatlas()
        mp = mp[mp.geometry.geom_type.isin(POLYGONS)].copy()
        level = mp["metadata"].map(lambda s: json.loads(s).get(hp["level_field"]))
        mp["is_protected"] = "MPATLAS" in prot_ds
        mp["is_highly"] = level.isin(set(hp["levels"]))
        mp["is_important"] = False
        frames.append(pick(mp))
    # The snapshot and the MPAtlas loader may name WGS 84 differently (EPSG:4326 vs OGC:CRS84);
    # newer geopandas refuses to concatenate them, so state the same CRS on both.
    frames = [f.set_crs("EPSG:4326", allow_override=True) for f in frames]
    feats = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")
    return feats, week, snap_path.name


def area_km2(geom) -> float:
    return float(shapely.area(geom)) / 1e6


def overlay_piece(g, idx, is_prot, is_high, is_imp, geoms):
    """Areas (km2) of protected / highly / important / important-and-protected inside one EEZ piece."""
    def inter(mask):
        sel = idx[mask[idx]]
        if len(sel) == 0:
            return shapely.Polygon()
        return shapely.intersection(g, shapely.union_all(geoms[sel]))

    pe, he, ie = inter(is_prot), inter(is_high), inter(is_imp)
    ip = shapely.intersection(ie, pe) if not (ie.is_empty or pe.is_empty) else shapely.Polygon()
    return area_km2(pe), area_km2(he), area_km2(ie), area_km2(ip)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="comma-separated sovereign ISO3 codes (trial run)")
    ap.add_argument("--dry-run", action="store_true", help="compute and report; write nothing")
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT)
    args = ap.parse_args()
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    t0 = time.time()
    feats, week, snap_name = load_features(cfg)
    log(f"features: {len(feats)} (snapshot {snap_name}, week {week}); "
        f"protected={int(feats['is_protected'].sum())} highly={int(feats['is_highly'].sum())} "
        f"important={int(feats['is_important'].sum())} in {time.time()-t0:.1f}s")

    t0 = time.time()
    shp = next(Path("data/raw/EEZ").rglob("*.shp"))
    where = "EEZ_MRGID <> 0 AND ISO_SOV1 IS NOT NULL"
    if args.only:
        codes = ",".join(f"'{c.strip().upper()}'" for c in args.only.split(","))
        where += f" AND ISO_SOV1 IN ({codes})"
    eez = pyogrio.read_dataframe(
        str(shp), where=where,
        columns=["EEZ_MRGID", "EEZ", "SOVEREIGN1", "ISO_SOV1", "TERRITORY1", "ISO_TER1", "AREA_KM2"],
    )
    log(f"EEZ pieces: {len(eez)} for {eez['ISO_SOV1'].nunique()} sovereigns in {time.time()-t0:.1f}s")

    t0 = time.time()
    crs = cfg["area_crs"]
    geoms = repair(np.asarray(feats.to_crs(crs).geometry.values))
    eez_g = repair(np.asarray(eez.to_crs(crs).geometry.values))
    tree = shapely.STRtree(geoms)
    is_prot = feats["is_protected"].to_numpy()
    is_high = feats["is_highly"].to_numpy()
    is_imp = feats["is_important"].to_numpy()
    ds_arr = feats["dataset"].to_numpy()
    rid_arr = feats["region_id"].to_numpy()
    log(f"projected and repaired in {time.time()-t0:.1f}s")

    t0 = time.time()
    countries: dict = {}
    names: dict = {}
    seen: dict = defaultdict(lambda: defaultdict(set))
    errors = 0
    for i in range(len(eez)):
        row = eez.iloc[i]
        sov, ter = row["ISO_SOV1"], row["ISO_TER1"]
        names[sov] = row["SOVEREIGN1"]
        g = eez_g[i]
        idx = tree.query(g, predicate="intersects")
        try:
            p, h, im, ip = overlay_piece(g, idx, is_prot, is_high, is_imp, geoms) if len(idx) else (0.0, 0.0, 0.0, 0.0)
        except Exception as exc:  # noqa: BLE001
            errors += 1
            log(f"  piece {row['EEZ_MRGID']} ({row['EEZ']}) failed: {type(exc).__name__}: {str(exc)[:80]}")
            continue
        for j in idx:
            seen[sov][ds_arr[j]].add(rid_arr[j])
        c = countries.setdefault(sov, {"eez": 0.0, "prot": 0.0, "high": 0.0, "imp": 0.0, "impprot": 0.0, "terr": {}})
        # A missing ISO_TER1 is read as NaN (truthy), not None; key it as "none" so the
        # territory keys stay strings and can be sorted.
        ter_key = ter if isinstance(ter, str) and ter.strip() else "none"
        t = c["terr"].setdefault(ter_key, {"name": row["TERRITORY1"], "eez": 0.0, "prot": 0.0})
        for tgt in (c,):
            tgt["eez"] += area_km2(g); tgt["prot"] += p; tgt["high"] += h; tgt["imp"] += im; tgt["impprot"] += ip
        t["eez"] += area_km2(g); t["prot"] += p
    log(f"overlay of {len(eez)} pieces in {time.time()-t0:.1f}s, errors={errors}")

    def pct(a, b):
        return round(100 * a / b, 2) if b > 0 else None

    out_countries = {}
    for sov in sorted(countries):
        c = countries[sov]
        out_countries[sov] = {
            "name": names[sov],
            "eez_km2": round(c["eez"], 1),
            "protected_km2": round(c["prot"], 1),
            "pct_protected": pct(c["prot"], c["eez"]),
            "highly_protected_km2": round(c["high"], 1),
            "pct_highly_protected": pct(c["high"], c["eez"]),
            "important_km2": round(c["imp"], 1),
            "important_protected_km2": round(c["impprot"], 1),
            "pct_important_protected": pct(c["impprot"], c["imp"]),
            "pressure_level": None,  # filled below from scripts/build_pressure.py's output, if built
            "datasets": {k: len(v) for k, v in sorted(seen[sov].items())},
            "territories": {
                k: {"name": v["name"], "eez_km2": round(v["eez"], 1), "protected_km2": round(v["prot"], 1),
                    "pct_protected": pct(v["prot"], v["eez"])}
                for k, v in sorted(c["terr"].items())
            },
        }
    bad = [k for k, v in out_countries.items() if v["highly_protected_km2"] > v["protected_km2"] + 1.0]
    result = {
        "generated_at": built_at,
        "week": week,
        "snapshot": snap_name,
        "config": cfg,
        "countries": out_countries,
        "notes": [
            "Percentages are shares of each sovereign's EEZ area (important_protected is a share of important area).",
            "WDPA point sites, high-seas areas and Proposed WDPA areas are not counted as protected.",
            "pressure_level is null until the GFW data and its method are configured.",
        ],
    }
    # Fishing pressure (Global Fishing Watch) from scripts/build_pressure.py, when built:
    # fills pressure_level and replaces the "null until" note (backend/services/pressure.py).
    from backend.services import pressure as pr

    filled = pr.apply_to_stats(result)
    log(f"pressure: {filled} countries filled from {pr.PRESSURE_PATH.as_posix()}" if filled
        else "pressure: not built (scripts/build_pressure.py) - pressure_level stays null")

    log("\nSummary")
    log(f"  countries: {len(out_countries)}; highly > protected in {len(bad)} (should be 0 when MPAtlas is protected)")
    show = [c for c in ("FJI", "PLW", "AUS", "FRA", "GBR", "USA", "BRA", "IDN", "NOR", "ESP") if c in out_countries]
    for c in show:
        v = out_countries[c]
        log(f"  {c} {v['name'][:18]:18} protected={v['pct_protected']}% highly={v['pct_highly_protected']}% important_protected={v['pct_important_protected']}% datasets={v['datasets']}")
    log(f"  global EEZ area covered: {sum(v['eez_km2'] for v in out_countries.values()):,.0f} km2")

    if args.dry_run:
        log("\nDry run: nothing written.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent, prefix=".build_") as tmp:
        staged = Path(tmp) / args.out.name
        staged.write_text(json.dumps(result, indent=1), encoding="utf-8")
        os.replace(staged, args.out)
    log(f"\nWritten: {args.out.relative_to(ROOT).as_posix()} ({args.out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())