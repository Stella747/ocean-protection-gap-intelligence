"""Build a public, synthetic runtime without competition or restricted data.

The portfolio demo intentionally uses six toy polygons from
``tutorials/sample_data``. It writes only to ``.portfolio-runtime`` by default;
it never reads or modifies the production ``data/processed`` directory.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
from pyproj import Geod
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.schema import CANONICAL_COLUMN_NAMES, validate_common_gdf  # noqa: E402

DEFAULT_OUTPUT = ROOT / ".portfolio-runtime"
GEOD = Geod(ellps="WGS84")


def geometry_area_km2(geometry) -> float:
    area, _ = GEOD.geometry_area_perimeter(geometry)
    return abs(float(area)) / 1_000_000.0


def load_toy_protected(path: Path) -> gpd.GeoDataFrame:
    source = gpd.read_file(path, engine="pyogrio").to_crs("EPSG:4326")
    rows = []
    for index, row in source.iterrows():
        source_id = str(row.get("site_id") or f"PA-{index + 1}")
        rows.append({
            "region_id": f"WDPA:{source_id}",
            "source_id": source_id,
            "name": str(row.get("name") or source_id),
            "region_type": "protected_area",
            "dataset": "WDPA",
            "iso3": None,
            "area_km2": geometry_area_km2(row.geometry),
            "geometry": row.geometry,
            "metadata": json.dumps({"SITE_TYPE": "PA", "STATUS": "Designated", "DEMO": True}),
        })
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


def load_toy_important(path: Path) -> gpd.GeoDataFrame:
    source = gpd.read_file(path, engine="pyogrio").to_crs("EPSG:4326")
    rows = []
    for index, row in source.iterrows():
        source_id = str(row.get("region_id") or f"IA-{index + 1}")
        rows.append({
            "region_id": f"EBSA:{source_id}",
            "source_id": source_id,
            "name": str(row.get("name") or source_id),
            "region_type": "important_area",
            "dataset": "EBSA",
            "iso3": None,
            "area_km2": geometry_area_km2(row.geometry),
            "geometry": row.geometry,
            "metadata": json.dumps({"DEMO": True, "source_area_km2": row.get("area_km2")}),
        })
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


def build_gap_frame(important: gpd.GeoDataFrame, protected: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    protected_union = unary_union(protected.geometry.tolist())
    rows = []
    for _, row in important.iterrows():
        gap = row.geometry.difference(protected_union)
        if gap.is_empty:
            continue
        total = geometry_area_km2(row.geometry)
        gap_area = geometry_area_km2(gap)
        rows.append({
            "region_id": row.region_id,
            "dataset": row.dataset,
            "name": row["name"],
            "iso3": None,
            "area_km2": total,
            "gap_km2": gap_area,
            "pct_unprotected": min(100.0, max(0.0, gap_area / total * 100.0 if total else 0.0)),
            "geometry": gap,
        })
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


def build_demo(output_root: Path = DEFAULT_OUTPUT) -> Path:
    output_root = output_root.resolve()
    if output_root.name != ".portfolio-runtime":
        raise ValueError("The synthetic builder may write only to a .portfolio-runtime directory")
    if output_root.exists():
        shutil.rmtree(output_root)

    processed = output_root / "data" / "processed"
    releases = processed / "releases"
    gaps_dir = processed / "gaps"
    layers = processed / "layers"
    for directory in (releases, gaps_dir, layers):
        directory.mkdir(parents=True, exist_ok=True)

    sample_dir = ROOT / "tutorials" / "sample_data"
    protected = load_toy_protected(sample_dir / "toy_protected_areas.geojson")
    important = load_toy_important(sample_dir / "toy_important_areas.geojson")
    release = gpd.GeoDataFrame(
        list(protected.to_dict("records")) + list(important.to_dict("records")),
        columns=CANONICAL_COLUMN_NAMES,
        geometry="geometry",
        crs="EPSG:4326",
    )
    problems = validate_common_gdf(release)
    if problems:
        raise ValueError("Invalid synthetic release: " + "; ".join(problems))

    release.to_parquet(releases / "week1.parquet", index=False)
    gap_frame = build_gap_frame(important, protected)
    gap_frame.to_parquet(gaps_dir / "week1.parquet", index=False)

    layer = json.loads(protected.drop(columns=["metadata"]).to_json())
    for feature in layer["features"]:
        feature["properties"]["demo"] = True
    (layers / "wdpa.geojson").write_text(json.dumps(layer), encoding="utf-8")

    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    manifest = {
        "built_at": generated_at,
        "git_commit": None,
        "simplify_tolerance_deg": 0.0,
        "datasets": {
            "WDPA": {"week": 1, "graded": False, "status": "synthetic demo", "rows": 2},
            "EBSA": {"week": 1, "graded": False, "status": "synthetic demo", "rows": 4},
        },
        "weeks": {"1": {"file": "releases/week1.parquet", "rows": 6, "datasets": ["EBSA", "WDPA"]}},
    }
    ground_truth = {
        "generated_at": generated_at,
        "countries": [],
        "country_counts": {},
        "sources": {
            "wdpa_polygons": {"record_count": 2, "country_area_km2": {}, "missing_name_count": 0, "missing_iso3_count": 0},
            "wdpa_points": {"record_count": 0, "country_area_km2": {}, "missing_name_count": 0, "missing_iso3_count": 0},
            "ebsa": {"record_count": 4},
            "imma": {"record_count": 0},
        },
        "totals": {"record_count": 6, "duplicate_site_id_count": 0, "invalid_geometry_count": 0},
    }
    country_stats = {"generated_at": generated_at, "week": 1, "countries": {}}
    (processed / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (processed / "ground_truth.json").write_text(json.dumps(ground_truth, indent=2), encoding="utf-8")
    (processed / "country_stats.json").write_text(json.dumps(country_stats, indent=2), encoding="utf-8")

    print(f"Built synthetic portfolio runtime at {output_root}")
    print("Rows: 6 (2 protected, 4 important); gaps: 4")
    return output_root


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


if __name__ == "__main__":
    build_demo(parse_args().output)
