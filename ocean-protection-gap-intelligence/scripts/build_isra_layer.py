"""Build the ISRA map layer that GET /layers/isra serves (7 Dec).

Important Shark and Ray Areas (IUCN SSC Shark Specialist Group), simplified for display, as one GeoJSON:

  data/processed/layers/isra.geojson         the layer
  data/processed/layers/isra_manifest.json   what produced it (input, settings, counts, licence record)

LICENCE (read before shipping this file anywhere): the ISRA User Agreement of February 2026 forbids
publishing or hosting the spatial data, original or modified, on any web map, API or dashboard (terms 6 and
11) and passing the original files to third parties (term 5). On 7 Dec 2026 the team chose to show the layer
on the challenge map anyway, as an accepted risk, after the organisers replied that participants are not
expected to validate the licensing of the resources provided for GDSC9 (docs/data-licensing.md has the
record). No written permission from the ISRA Data Coordinator exists. Obligations that remain: the
citation is shown wherever the layer is on, the ISRA logo is never used (term 8), and a copy of the
product goes to the ISRA Data Coordinator (term 10, www.sharkrayareas.org/contact).

The layer folder is git-ignored, so this file never enters the repository; it reaches a deployed site only
when it is deliberately uploaded with the other data.

Usage (repo root):
    .venv\\Scripts\\python.exe scripts/build_isra_layer.py --dry-run   # report; writes nothing
    .venv\\Scripts\\python.exe scripts/build_isra_layer.py             # write the layer

Input: <ISRA folder>/**/isra_all.shp, found by loaders.isra_dir (the ISRA_DIR environment variable, else ~/isra-private/ISRA; backend/core/loaders.load_isra: buffer polygons dropped, invalid
shapes repaired). Properties kept: region_id, name, iso3, area_km2, code (the ISRA code) and url (the
area's page on the ISRA e-atlas, the source the licence allows linking to).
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_wdpa_layer import simplified  # noqa: E402  (same display method as the other layers)

OUT_DEFAULT = ROOT / "data" / "processed" / "layers"
TOLERANCE_DEFAULT = 0.01
DECIMALS_DEFAULT = 3
EATLAS = "https://sharkrayareas.org/e-atlas/"
CITATION = (
    "IUCN SSC Shark Specialist Group. 2026. Dataset of Important Shark and Rays Areas (IUCN SSC SSG-ISRA). "
    "Made available under a User License Agreement by the IUCN SSC Shark Specialist Group and accessible via "
    "the ISRA e-atlas. Available at: https://sharkrayareas.org/e-atlas/ Accessed February 2026."
)


def log(msg: str) -> None:
    print(msg, flush=True)


def _meta(metadata, key):
    try:
        value = json.loads(metadata).get(key) if isinstance(metadata, str) else None
    except ValueError:
        return None
    return None if value is None else str(value)


def only_https_eatlas(url) -> str | None:
    """The page of an area on the ISRA site, or None: only links to sharkrayareas.org are kept."""
    if isinstance(url, str) and url.startswith("https://sharkrayareas.org/"):
        return url
    return None


def build(tolerance: float, decimals: int, path: Path | None = None) -> tuple[gpd.GeoDataFrame, dict]:
    isra = loaders.load_isra(path)
    if isra.empty:
        raise SystemExit(f"No ISRA shapefile under {loaders.isra_dir()} (set ISRA_DIR to the folder that holds isra_all). Nothing to build.")
    total = len(isra)
    isra = isra[isra.geometry.geom_type.isin(["Polygon", "MultiPolygon"]) & ~isra.geometry.is_empty].copy()
    isra["code"] = isra["source_id"]
    isra["url"] = isra["metadata"].map(lambda m: only_https_eatlas(_meta(m, "URL")))
    # A few areas have two polygons under one ISRA code (sub-regions). Keep every polygon; the second one
    # gets "#2" on its id so ids stay unique.
    nth = isra.groupby("region_id").cumcount()
    isra["region_id"] = isra["region_id"].where(nth == 0, isra["region_id"] + "#" + (nth + 1).astype(str))
    layer = isra[["region_id", "name", "iso3", "area_km2", "code", "url", "geometry"]].to_crs("EPSG:4326")
    layer["area_km2"] = layer["area_km2"].round(1)
    layer, kept_original = simplified(layer, tolerance)
    layer["geometry"] = shapely.set_precision(layer.geometry.values, 10.0 ** -decimals)
    before = len(layer)
    layer = layer[~layer.geometry.is_empty]
    dropped_empty = before - len(layer)
    invalid = int((~layer.geometry.is_valid).sum())
    duplicates = int(layer["region_id"].duplicated().sum())
    log(f"  polygons read: {total}; drawn: {len(layer)} ({dropped_empty} empty after rounding, "
        f"{kept_original} kept unsimplified, {invalid} invalid, {int(layer['url'].isna().sum())} without an e-atlas link)")
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "built_from": "ISRA files kept outside the project folder (isra_all.shp, February 2026 release)",
        "dataset": "ISRA",
        "release": "February 2026",
        "tolerance_deg": tolerance,
        "decimals": decimals,
        "polygons_read": total,
        "shapes_kept_unsimplified": kept_original,
        "shapes_dropped_empty_after_rounding": dropped_empty,
        "invalid_after_rounding": invalid,
        "duplicate_region_ids": duplicates,
        "feature_count": int(len(layer)),
        "citation": CITATION,
        "eatlas": EATLAS,
        "licence_record": (
            "ISRA User Agreement, February 2026: terms 6 and 11 forbid showing the spatial data on a web map. "
            "Shown on the challenge map on 7 Dec 2026 as an accepted risk (see docs/data-licensing.md); no "
            "written permission from the ISRA Data Coordinator. Do not use the ISRA logo; send a copy of the "
            "product to the Data Coordinator (term 10)."
        ),
    }
    return layer, manifest


def write_outputs(out_dir: Path, layer: gpd.GeoDataFrame, manifest: dict, decimals: int) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=".build_") as tmp:
        tmp = Path(tmp)
        staged = tmp / "isra.geojson"
        layer.to_file(staged, driver="GeoJSON", engine="pyogrio", COORDINATE_PRECISION=decimals)
        manifest["bytes"] = staged.stat().st_size
        staged_manifest = tmp / "isra_manifest.json"
        staged_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        pairs = [(staged, out_dir / "isra.geojson"), (staged_manifest, out_dir / "isra_manifest.json")]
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
    size = (args.out / "isra.geojson").stat().st_size / 1e6
    log(f"wrote {', '.join(str(p) for p in paths)} ({size:.1f} MB, {time.time() - t0:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
