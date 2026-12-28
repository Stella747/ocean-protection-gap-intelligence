"""Per-country ISRA figures (counts and area only, NO geometry).

LICENCE: ISRA's User Agreement forbids publishing the spatial data (terms 6
and 11). This script reads the shapes locally and writes numbers only, to
<ISRA folder>/isra_figures.json, outside the project folder (see loaders.isra_dir). Do not copy that file into
data/processed, S3 or the image until the figures are cleared for release
(term 7: derived data carries the same terms; term 10: send the ISRA
coordinator a copy of any product).

Run: python -m scripts.build_isra_figures
"""
from __future__ import annotations

import json
from pathlib import Path

from backend.core.loaders import isra_dir, load_isra

OUT_NAME = "isra_figures.json"  # written next to the ISRA files, outside the project folder (loaders.isra_dir)

CITATION = (
    "IUCN SSC Shark Specialist Group. 2026. Dataset of Important Shark and Rays Areas "
    "(IUCN SSC SSG-ISRA). Made available under a User License Agreement by the IUCN SSC "
    "Shark Specialist Group and accessible via the ISRA e-atlas. Available at: "
    "https://sharkrayareas.org/e-atlas/ Accessed February 2026."
)


def figures(gdf) -> dict:
    """{iso3: {areas, area_km2}}. An area shared by several jurisdictions is
    counted once for each of them; the area is not split."""
    out: dict[str, dict] = {}
    for iso3_list, area in zip(gdf["iso3"], gdf["area_km2"]):
        if not iso3_list:
            continue
        for code in str(iso3_list).split(";"):
            row = out.setdefault(code, {"areas": 0, "area_km2": 0.0})
            row["areas"] += 1
            row["area_km2"] += float(area or 0.0)
    for row in out.values():
        row["area_km2"] = round(row["area_km2"], 1)
    return dict(sorted(out.items()))


def main() -> None:
    gdf = load_isra()
    if gdf.empty:
        raise SystemExit(f"No ISRA shapefile under {isra_dir()} (set ISRA_DIR to the folder that holds isra_all).")
    payload = {
        "citation": CITATION,
        "note": "Figures only. Not cleared for publication; see the ISRA licence.",
        "polygons": int(len(gdf)),
        "countries": figures(gdf),
    }
    out = isra_dir() / OUT_NAME
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out} ({len(payload['countries'])} jurisdictions, {payload['polygons']} polygons)")


if __name__ == "__main__":
    main()
