"""Build the MPAtlas map layer that GET /layers/mpatlas serves (26 Nov).

MPAtlas is not in the weekly snapshots (build_data.py keeps it supplementary), so the
map had no MPAtlas shapes. This script writes the designated or implemented MPAtlas
zones, simplified for display, with their MPA Guide protection level, as one GeoJSON:

  data/processed/layers/mpatlas.geojson         the layer
  data/processed/layers/mpatlas_manifest.json   what produced it (input, settings, counts)

(The WDPA layer keeps layers/manifest.json; this file never touches it.)

Usage (repo root):
    .venv\\Scripts\\python.exe scripts/build_mpatlas_layer.py --dry-run   # report; writes nothing
    .venv\\Scripts\\python.exe scripts/build_mpatlas_layer.py             # write the layer

Input: the MPAtlas file geodatabase under data/raw/ (backend/core/loaders.load_mpatlas,
designated or implemented zones only; proposed zones are not protection and MPAtlas
says their boundaries must not be shown as official). Licence: see docs/contracts.md
(MPATLAS): not downloadable, attribution, release month and year, link to mpatlas.org.
The user accepted the download risk on 26 Nov, as for WDPA.

Rules: only polygons; the same fast simplification and rounding as the WDPA layer
(a shape that collapses or turns invalid keeps its original geometry; a shape empty
after rounding is dropped and counted). Properties: region_id, name, iso3, area_km2,
level (protection_mpaguide_level) and stage (establishment_stage).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import geopandas as gpd  # noqa: E402
import shapely  # noqa: E402

from backend.core import loaders  # noqa: E402
from backend.core.years import usable_year  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_wdpa_layer import simplified  # noqa: E402  (same display method as the WDPA layer)

OUT_DEFAULT = ROOT / "data" / "processed" / "layers"
TOLERANCE_DEFAULT = 0.01
DECIMALS_DEFAULT = 3
LEVELS = ("full", "high", "light", "minimal", "incompatible", "unknown")


def log(msg: str) -> None:
    print(msg, flush=True)


def _meta(metadata, key):
    try:
        value = json.loads(metadata).get(key) if isinstance(metadata, str) else None
    except ValueError:
        return None
    return None if value is None else str(value)


def build(tolerance: float, decimals: int) -> tuple[gpd.GeoDataFrame, dict]:
    gdb = loaders.find_mpatlas_gdb()
    log(f"reading {gdb}")
    mp = loaders.load_mpatlas(gdb)
    total = len(mp)
    is_area = mp.geometry.geom_type.isin(["Polygon", "MultiPolygon"]) & ~mp.geometry.is_empty
    not_drawn = int((~is_area).sum())
    mp = mp[is_area].copy()
    level = mp["metadata"].map(lambda m: _meta(m, "protection_mpaguide_level"))
    unknown_values = sorted({str(v) for v in level.dropna() if v not in LEVELS})
    mp["level"] = level.where(level.isin(LEVELS), "unknown")
    mp["stage"] = mp["metadata"].map(lambda m: _meta(m, "establishment_stage"))
    # Designation year for the timeline slider: null when MPAtlas has no usable date.
    mp["status_yr"] = mp["metadata"].map(lambda m: usable_year(_meta(m, "designated_date"))).astype("Int64")
    log(f"  designation year known for {int(mp['status_yr'].notna().sum())}, not recorded for {int(mp['status_yr'].isna().sum())}")
    duplicates = int(mp["region_id"].duplicated().sum())
    layer = mp[["region_id", "name", "iso3", "area_km2", "level", "stage", "status_yr", "geometry"]].to_crs("EPSG:4326")
    layer, kept_original = simplified(layer, tolerance)
    layer["geometry"] = shapely.set_precision(layer.geometry.values, 10.0 ** -decimals)
    before = len(layer)
    layer = layer[~layer.geometry.is_empty]
    dropped_empty = before - len(layer)
    invalid = int((~layer.geometry.is_valid).sum())
    by_level = {lv: int((layer["level"] == lv).sum()) for lv in LEVELS}
    log(f"  zones: {total}; drawn polygons: {len(layer)} ({not_drawn} without an area shape, "
        f"{dropped_empty} empty after rounding, {kept_original} kept unsimplified, {invalid} invalid)")
    log(f"  by level: {by_level}; level values outside the list (shown as unknown): {unknown_values or 'none'}")
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "built_from": str(gdb.relative_to(ROOT)) if gdb.is_absolute() else str(gdb),
        "dataset": "MPATLAS",
        "release": "September 2026 export (mpatlas_export_geo_w_tables_2026-09-14)",
        "layer": loaders.MPATLAS_DESIGNATED_LAYER,
        "tolerance_deg": tolerance,
        "decimals": decimals,
        "zones_read": total,
        "zones_without_area_shape": not_drawn,
        "shapes_kept_unsimplified": kept_original,
        "shapes_dropped_empty_after_rounding": dropped_empty,
        "invalid_after_rounding": invalid,
        "duplicate_region_ids": duplicates,
        "by_level": by_level,
        "level_values_shown_as_unknown": unknown_values,
        "feature_count": int(len(layer)),
        "shapes_without_year": int(layer["status_yr"].isna().sum()),
    }
    return layer, manifest


def write_outputs(out_dir: Path, layer: gpd.GeoDataFrame, manifest: dict, decimals: int) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=".build_") as tmp:
        tmp = Path(tmp)
        staged = tmp / "mpatlas.geojson"
        layer.to_file(staged, driver="GeoJSON", engine="pyogrio", COORDINATE_PRECISION=decimals)
        manifest["bytes"] = staged.stat().st_size
        staged_manifest = tmp / "mpatlas_manifest.json"
        staged_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        pairs = [(staged, out_dir / "mpatlas.geojson"), (staged_manifest, out_dir / "mpatlas_manifest.json")]
        for src, dst in pairs:
            os.replace(src, dst)
    return [dst for _src, dst in pairs]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="build and report; write nothing")
    ap.add_argument("--tolerance", type=float, default=TOLERANCE_DEFAULT, help="simplification, degrees")
    ap.add_argument("--decimals", type=int, default=DECIMALS_DEFAULT, help="coordinate decimals")
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT, help="output directory")
    args = ap.parse_args()
    if args.tolerance <= 0 or args.decimals < 0:
        raise SystemExit("--tolerance must be above 0 and --decimals must be 0 or more")
    t0 = time.time()
    layer, manifest = build(args.tolerance, args.decimals)
    if manifest["duplicate_region_ids"] or manifest["invalid_after_rounding"]:
        log("  WARNING: duplicate ids or invalid shapes (see the counts above)")
    if args.dry_run:
        log(f"dry run: {manifest['feature_count']} shapes would be written; nothing written ({time.time() - t0:.0f}s)")
        return 0
    paths = write_outputs(args.out, layer, manifest, args.decimals)
    size = (args.out / "mpatlas.geojson").stat().st_size / 1e6
    log(f"wrote {', '.join(str(p) for p in paths)} ({size:.1f} MB, {time.time() - t0:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
