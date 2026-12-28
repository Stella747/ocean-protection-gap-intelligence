"""One-time build of the map-visibility geometry layers (EEZ + countries).

Outputs (GeoParquet, EPSG:4326, simplified for browser rendering):
  data/processed/eez.parquet        - one feature per EEZ (Marine Regions EEZ x IHO v5,
                                      dissolved on EEZ_MRGID)
  data/processed/countries.parquet  - Natural Earth admin-0 countries (public domain)

Usage (repo root):
    .venv\\Scripts\\python.exe scripts/build_eez_layers.py [--countries-zip PATH]

EEZ input: data/raw/Datasets/Datasets/EEZ.zip
Countries input: --countries-zip, else downloaded from Natural Earth (1:110m).
If the countries source is unavailable, only eez.parquet is written.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import geopandas as gpd
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
EEZ_ZIP = ROOT / "data/raw/Datasets/Datasets/EEZ.zip"
OUT_DIR = ROOT / "data/processed"
NE_URL = "https://naturalearth.s3.amazonaws.com/110m_cultural/ne_110m_admin_0_countries.zip"
TOLERANCE_DEG = 0.1

MIN_HOLE_AREA_DEG2 = 0.5


def _drop_small_holes(geom):
    """Remove interior rings smaller than MIN_HOLE_AREA_DEG2 (polygons only)."""
    def fix(poly: Polygon) -> Polygon:
        keep = [r for r in poly.interiors if Polygon(r).area >= MIN_HOLE_AREA_DEG2]
        return Polygon(poly.exterior, keep)

    if isinstance(geom, Polygon):
        return fix(geom)
    if isinstance(geom, MultiPolygon):
        return MultiPolygon([fix(p) for p in geom.geoms])
    if isinstance(geom, GeometryCollection):
        polys = [g for g in geom.geoms if isinstance(g, (Polygon, MultiPolygon))]
        return _drop_small_holes(unary_union(polys)) if polys else geom
    return geom


EEZ_KEEP = ["EEZ_MRGID", "EEZ", "SOVEREIGN1", "ISO_SOV1", "TERRITORY1", "ISO_TER1", "AREA_KM2"]


def build_eez(tmp: Path) -> None:
    with zipfile.ZipFile(EEZ_ZIP) as z:
        z.extractall(tmp)
    shp = next(tmp.rglob("*.shp"))
    gdf = gpd.read_file(shp, engine="pyogrio")
    if gdf.crs is None or gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    # Intersect layer is split by IHO sea; collapse to one polygon set per EEZ.
    attrs = gdf.drop_duplicates("EEZ_MRGID").set_index("EEZ_MRGID")[EEZ_KEEP[1:-1]]
    area = gdf.groupby("EEZ_MRGID")["AREA_KM2"].sum()
    # Simplify BEFORE dissolving: unioning the full-resolution 174MB layer is
    # prohibitively slow, and the result is only used for a coarse overview map.
    slim = gdf[["EEZ_MRGID", "geometry"]].copy()
    slim["geometry"] = slim.geometry.simplify(TOLERANCE_DEG, preserve_topology=True)
    # Simplification can produce self-intersections that break the union.
    slim["geometry"] = slim.geometry.make_valid()
    slim = slim[~slim.geometry.is_empty & slim.geometry.notna()]
    dissolved = slim.dissolve(by="EEZ_MRGID")
    out = dissolved.join(attrs).join(area).reset_index()
    # EEZ_MRGID 0 is the high-seas remainder of the EEZ x IHO intersect, not an EEZ.
    out = out[out["EEZ_MRGID"] != 0]
    # EEZs exclude land, so coastlines/islands become tens of thousands of tiny
    # holes; drop them for the overview map, then simplify the dissolved shape.
    out["geometry"] = out.geometry.apply(_drop_small_holes)
    out["geometry"] = out.geometry.simplify(TOLERANCE_DEG, preserve_topology=True)
    out = out[~out.geometry.is_empty & out.geometry.notna()]
    out = gpd.GeoDataFrame(out[EEZ_KEEP + ["geometry"]], crs=4326)
    out.to_parquet(OUT_DIR / "eez.parquet")
    print(f"eez.parquet: {len(out)} features")


def build_countries(tmp: Path, zip_path: Path | None) -> bool:
    if zip_path is None:
        zip_path = tmp / "countries.zip"
        try:
            urllib.request.urlretrieve(NE_URL, zip_path)
        except Exception as exc:  # noqa: BLE001
            print(f"countries: download failed ({exc}); skipping countries.parquet")
            return False
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp / "ne")
    shp = next((tmp / "ne").rglob("*.shp"))
    gdf = gpd.read_file(shp, engine="pyogrio")
    if gdf.crs is None or gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    cols = [c for c in ("NAME", "ISO_A3", "ADM0_A3", "CONTINENT") if c in gdf.columns]
    out = gdf[cols + ["geometry"]].copy()
    out["geometry"] = out.geometry.simplify(0.02, preserve_topology=True)
    out.to_parquet(OUT_DIR / "countries.parquet")
    print(f"countries.parquet: {len(out)} features")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--countries-zip", type=Path, default=None)
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        build_eez(tmp)
        build_countries(tmp, args.countries_zip)
    return 0


if __name__ == "__main__":
    sys.exit(main())
