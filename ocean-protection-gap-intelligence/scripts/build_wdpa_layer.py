"""Build the full WDPA map layer that GET /layers/wdpa serves.

The map's normal route (GET /regions) returns at most a few hundred regions, so
WDPA looks sparse there. This script writes ALL WDPA polygons that count as
protected, simplified for display, as one GeoJSON file:

  data/processed/layers/wdpa.geojson    the layer
  data/processed/layers/manifest.json   what produced it (input, settings, counts)

Usage (repo root):
    .venv\\Scripts\\python.exe scripts/build_wdpa_layer.py --dry-run   # report; writes nothing
    .venv\\Scripts\\python.exe scripts/build_wdpa_layer.py             # write the layer

Input: the newest data/processed/releases/week*.parquet (run build_data.py first).
Takes about 1.5 minutes and, at peak, several GB of memory.

Rules (so the layer agrees with the statistics):
  * Which statuses are left out comes from backend/config/metrics.json
    ("protected" -> "exclude_statuses"), never from this file. The status is the
    STATUS field inside each record's metadata.
  * Only polygons are drawn. WDPA point sites cannot be shown as areas and are
    counted in the manifest, not drawn.
  * Simplification is the fast, non topology-preserving kind used by
    build_data.py. A shape that would collapse to nothing or turn invalid keeps
    its original geometry.
  * Coordinates are rounded to --decimals places (default 3, about 110 m). A
    shape that is empty after rounding is dropped and counted in the manifest.
    Do not lower --decimals to 2: that drops about 4,000 small areas.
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
os.chdir(ROOT)  # paths below are relative to the repo root

import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import shapely  # noqa: E402

from backend.core.years import usable_year  # noqa: E402

OUT_DEFAULT = ROOT / "data" / "processed" / "layers"
RELEASES_DIR = ROOT / "data" / "processed" / "releases"
METRICS_PATH = ROOT / "backend" / "config" / "metrics.json"
TOLERANCE_DEFAULT = 0.01  # degrees, about 1.1 km
DECIMALS_DEFAULT = 3
KEEP_COLUMNS = ["region_id", "name", "dataset", "region_type", "iso3", "area_km2"]
# The designation year ("status_yr") is added after these: an int, or null when WDPA has none
# (0 = "not reported"). Used by the protection timeline slider (backend/core/years.py).


def log(msg: str) -> None:
    print(msg, flush=True)


def excluded_statuses() -> list[str]:
    """Statuses that do not count as protected, from metrics.json."""
    metrics = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    statuses = metrics["protected"]["exclude_statuses"]
    if not isinstance(statuses, list):
        raise SystemExit(f"{METRICS_PATH}: protected.exclude_statuses must be a list")
    return [str(s) for s in statuses]


def newest_release() -> Path:
    files = sorted(RELEASES_DIR.glob("week*.parquet"), key=lambda p: int(p.stem.removeprefix("week")))
    if not files:
        raise SystemExit(f"No snapshots in {RELEASES_DIR}. Run scripts/build_data.py first.")
    return files[-1]


def status_of(metadata) -> str | None:
    """STATUS from a record's metadata (JSON text or a dict); None if missing."""
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return None
    if isinstance(metadata, dict):
        value = metadata.get("STATUS")
        return str(value) if value is not None else None
    return None


def meta_year(metadata) -> int | None:
    """STATUS_YR from a record's metadata (JSON text or a dict) as a usable year, else None."""
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return None
    return usable_year(metadata.get("STATUS_YR")) if isinstance(metadata, dict) else None


def simplified(gdf: gpd.GeoDataFrame, tolerance: float) -> tuple[gpd.GeoDataFrame, int]:
    """Same method as build_data.simplified: fast simplification, and any shape
    that collapses or turns invalid keeps its original geometry. Returns the
    frame and how many shapes were kept unchanged."""
    original = np.asarray(gdf.geometry.values)
    result = shapely.simplify(original, tolerance, preserve_topology=False)
    fallback = shapely.is_empty(result) | ~shapely.is_valid(result)
    result[fallback] = original[fallback]
    out = gdf.copy()
    out["geometry"] = gpd.GeoSeries(result, crs=gdf.crs, index=gdf.index)
    return out, int(fallback.sum())


def build(tolerance: float, decimals: int) -> tuple[gpd.GeoDataFrame, dict]:
    source = newest_release()
    skip = excluded_statuses()
    log(f"reading {source.name}")
    gdf = gpd.read_parquet(source)
    wdpa = gdf[gdf["dataset"] == "WDPA"].copy()
    log(f"  WDPA records: {len(wdpa)}")
    is_area = wdpa.geometry.geom_type.isin(["Polygon", "MultiPolygon"])
    points = int((~is_area).sum())
    wdpa = wdpa[is_area]
    status = wdpa["metadata"].map(status_of)
    left_out = status.isin(skip)
    excluded_by_status = {s: int((status == s).sum()) for s in skip}
    wdpa = wdpa[~left_out]
    log(f"  polygons that count as protected (statuses left out: {skip}): {len(wdpa)}")
    wdpa["status_yr"] = wdpa["metadata"].map(meta_year).astype("Int64")
    without_year = int(wdpa["status_yr"].isna().sum())
    log(f"  designation year known for {len(wdpa) - without_year}, not recorded for {without_year}")
    wdpa = wdpa[KEEP_COLUMNS + ["status_yr", "geometry"]]
    wdpa, kept_original = simplified(wdpa, tolerance)
    wdpa["geometry"] = shapely.set_precision(wdpa.geometry.values, 10.0 ** -decimals)
    before = len(wdpa)
    wdpa = wdpa[~wdpa.geometry.is_empty]
    dropped_empty = before - len(wdpa)
    log(f"  simplified at {tolerance} degrees, rounded to {decimals} decimals: {len(wdpa)} shapes, "
        f"{kept_original} kept unsimplified, {dropped_empty} dropped as empty after rounding")
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "built_from": source.name,
        "dataset": "WDPA",
        "tolerance_deg": tolerance,
        "decimals": decimals,
        "statuses_left_out": skip,
        "records_left_out_by_status": excluded_by_status,
        "point_records_not_drawn": points,
        "shapes_kept_unsimplified": kept_original,
        "shapes_dropped_empty_after_rounding": dropped_empty,
        "feature_count": int(len(wdpa)),
        "shapes_without_year": int(wdpa["status_yr"].isna().sum()),
    }
    return wdpa, manifest


def write_outputs(out_dir: Path, layer: gpd.GeoDataFrame, manifest: dict, decimals: int) -> list[Path]:
    """Stage both files in a temp dir inside out_dir, then move them into place."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=".build_") as tmp:
        tmp = Path(tmp)
        staged_layer = tmp / "wdpa.geojson"
        layer.to_file(staged_layer, driver="GeoJSON", engine="pyogrio", COORDINATE_PRECISION=decimals)
        manifest["bytes"] = staged_layer.stat().st_size
        staged_manifest = tmp / "manifest.json"
        staged_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        pairs = [(staged_layer, out_dir / "wdpa.geojson"), (staged_manifest, out_dir / "manifest.json")]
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
    if args.dry_run:
        log(f"dry run: {manifest['feature_count']} shapes would be written; nothing written ({time.time() - t0:.0f}s)")
        return 0
    paths = write_outputs(args.out, layer, manifest, args.decimals)
    size = (args.out / "wdpa.geojson").stat().st_size / 1e6
    log(f"wrote {', '.join(str(p) for p in paths)} ({size:.1f} MB, {time.time() - t0:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
