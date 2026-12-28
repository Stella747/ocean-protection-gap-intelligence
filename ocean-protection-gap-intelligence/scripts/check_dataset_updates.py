"""Confirm the pipeline handles updated versions of released datasets.

Simulates WWF re-releases in a temporary folder (nothing in data/ is touched)
and checks that the source registry (backend/core/sources.py):
  1. picks the newest release when several sit side by side - by the date in
     the name (Jan2027 beats Nov2026, although "J" < "N"), else by mtime;
  2. ignores non-polygon companions (KBA *_PNT.shp);
  3. picks up a pending dataset (ISRA) as soon as files appear;
  4. stops with a clear SchemaChanged error when a release renames a column.

Run from solution/:  python scripts/check_dataset_updates.py
Exit code 0 = all checks passed.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import geopandas as gpd  # noqa: E402
from shapely.geometry import box  # noqa: E402

from backend.core.sources import SOURCES, SchemaChanged, check_schema  # noqa: E402


def main() -> int:
    failures = 0

    def check(label: str, ok: bool, detail: str) -> None:
        nonlocal failures
        failures += not ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}: {detail}")

    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)

        def touch(rel: str, age_days: float = 0) -> Path:
            p = raw / rel
            if rel.endswith(".gdb"):
                p.mkdir(parents=True, exist_ok=True)
                (p / "a00000001.gdbtable").write_text("x")
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
            if age_days:
                t = time.time() - age_days * 86400
                os.utime(p, (t, t))
            return p

        touch("WPDA/WDPA_WDOECM_Nov2026_Public_marine.gdb")
        touch("WPDA/WDPA_WDOECM_Jan2027_Public_marine/WDPA_WDOECM_Jan2027_Public_marine.gdb")
        touch("KBA/KBA_Data/KBAsGlobal_2026_March_01_POL.shp")
        touch("KBA/KBA_Data_Sept/KBAsGlobal_2026_September_01_PNT.shp")
        touch("KBA/KBA_Data_Sept/KBAsGlobal_2026_September_01_POL.shp")
        touch("EEZ/EEZ/Intersect_EEZ_IHO_v5_20241010.shp")
        touch("EEZ/EEZ_v6/Intersect_EEZ_IHO_v6_20260301.shp")
        touch("IMMA/iucn-imma.geojson", age_days=30)          # undated: older download
        touch("IMMA/iucn-imma-update/iucn-imma.geojson")      # undated: newer download

        expect = {
            "wdpa": "Jan2027",
            "kba": "September_01_POL",
            "eez": "v6",
            "imma": "iucn-imma-update",
        }
        for key, want in expect.items():
            got = SOURCES[key].latest(raw)
            check(f"newest {key}", want in str(got), str(got.relative_to(raw)))

        check("ISRA pending before files arrive", not SOURCES["isra"].available(raw), "not available")
        touch("ISRA/isra_2027/ISRA_polygons.shp")
        check("ISRA picked up once files arrive", SOURCES["isra"].available(raw),
              str(SOURCES["isra"].latest(raw).relative_to(raw)))

        # A release that renames AREA_KM2 -> AREA_SQKM must stop the pipeline.
        shp = raw / "schema/Intersect_EEZ_IHO_v7_20270101.shp"
        shp.parent.mkdir(parents=True)
        gpd.GeoDataFrame(
            {"IHO_Sea": ["X"], "EEZ": ["Y"], "ISO_TER1": ["FRA"], "ISO_TER2": [None],
             "ISO_SOV1": ["FRA"], "AREA_SQKM": [1.0]},
            geometry=[box(0, 0, 1, 1)], crs="EPSG:4326",
        ).to_file(shp)
        try:
            check_schema(SOURCES["eez"], shp)
            check("renamed column is caught", False, "no error raised")
        except SchemaChanged as exc:
            check("renamed column is caught", "AREA_KM2" in str(exc), str(exc)[:110] + "...")

    # The real data currently in data/raw passes the same schema checks.
    real_raw = ROOT / "data" / "raw"
    for key, src in SOURCES.items():
        if src.available(real_raw) and src.required_fields:
            try:
                check_schema(src, src.latest(real_raw))
                check(f"current {key} release has all required fields", True, src.latest(real_raw).name)
            except SchemaChanged as exc:
                check(f"current {key} release has all required fields", False, str(exc))

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
