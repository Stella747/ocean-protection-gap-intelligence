"""Build the geographic-region catalogue (see backend/core/geo_regions.py).

Inputs:
  data/raw/EEZ/EEZ/Intersect_EEZ_IHO_v5_20241010.shp   (Marine Regions, CC BY 4.0)
  data/raw/M49/m49.csv  UN M49 country groupings. Downloaded once from
                        https://unstats.un.org/unsd/methodology/m49/overview/
                        and cached here if missing.
  data/processed/display/week{N}_mid.parquet (scripts/build_display.py, newest
                        weekly release) for which sites lie in each region

Outputs (data/processed/geo_regions/):
  catalog.json, pieces.parquet, site_membership.json

Run from solution/:  python scripts/build_geo_regions.py
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import pyogrio  # noqa: E402

from backend.core.display import DetailLevel, simplify_for_display  # noqa: E402
from backend.core.eez_rules import single_country_mask  # noqa: E402
from backend.core.sources import SOURCES, check_schema, eez_shapefile  # noqa: E402
from backend.core.geo_regions import CATALOG_PATH, MEMBERSHIP_PATH, PIECES_PATH, slug  # noqa: E402

M49_CSV = ROOT / "data/raw/M49/m49.csv"
M49_URL = "https://unstats.un.org/unsd/methodology/m49/overview/"
def _newest_week() -> int:
    weeks = [int(p.stem[4:]) for p in (ROOT / "data/processed/releases").glob("week*.parquet") if p.stem[4:].isdigit()]
    return max(weeks, default=1)


SITES = ROOT / f"data/processed/display/week{_newest_week()}_mid.parquet"
# Region outlines are drawn at country-to-ocean scale.
PIECE_LEVEL = DetailLevel("region", max_zoom=99, min_part_deg2=1e-3, tolerance_deg=0.02)
M49_LEVELS = ("Region Name", "Sub-region Name", "Intermediate Region Name")


def load_m49() -> list[dict[str, str]]:
    if not M49_CSV.exists():
        print(f"downloading UN M49 table from {M49_URL}", flush=True)
        page = urllib.request.urlopen(M49_URL, timeout=60).read().decode("utf-8")
        start = page.find('id = "downloadTableEN"')
        if start < 0:
            raise RuntimeError("M49 table not found on the UN page - its layout may have changed")
        table = page[page.rfind("<table", 0, start): page.find("</table>", start)]

        def cells(row: str) -> list[str]:
            return [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                    for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]

        rows = [cells(r) for r in re.findall(r"<tr.*?</tr>", table, re.S)]
        M49_CSV.parent.mkdir(parents=True, exist_ok=True)
        with M49_CSV.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(rows)
    with M49_CSV.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def main() -> None:
    t0 = time.perf_counter()
    m49 = load_m49()
    print(f"M49: {len(m49)} countries/areas", flush=True)

    eez_shp = eez_shapefile(ROOT / "data/raw")  # newest EEZ x IHO release
    check_schema(SOURCES["eez"], eez_shp)
    pieces = pyogrio.read_dataframe(
        eez_shp, columns=["IHO_Sea", "EEZ", "ISO_TER1", "ISO_TER2", "ISO_SOV1", "AREA_KM2"]
    ).reset_index(drop=True)
    # Every piece is one of: a single country's waters (same rule as the
    # country stats, backend/core/eez_rules.py), waters shared by two
    # territories, or high seas (no EEZ at all). Sea areas use all three;
    # UN regions only their members' own waters.
    high_seas = pieces["EEZ"].isna()
    single = ~high_seas & single_country_mask(pieces["ISO_TER1"], pieces["ISO_TER2"])
    pieces["zone"] = np.select([high_seas, single], ["high_seas", "national"], default="shared")
    pieces["iso3"] = pieces["ISO_TER1"].fillna(pieces["ISO_SOV1"]).where(single)
    pieces["geometry"] = simplify_for_display(pieces.geometry.to_numpy(), PIECE_LEVEL)
    pieces = gpd.GeoDataFrame(
        pieces[["IHO_Sea", "EEZ", "zone", "iso3", "AREA_KM2", "geometry"]].rename(
            columns={"IHO_Sea": "iho_sea", "EEZ": "eez", "AREA_KM2": "area_km2"}),
        geometry="geometry", crs="EPSG:4326",
    )
    print(f"EEZ pieces: {len(pieces)} ({time.perf_counter() - t0:.0f}s)", flush=True)

    regions: list[dict] = []

    def add(kind: str, name: str, level: str, piece_idx, members=None) -> None:
        piece_idx = sorted(int(i) for i in piece_idx)
        if not piece_idx:
            return  # e.g. a landlocked UN grouping: no national waters at all
        sub = pieces.iloc[piece_idx]
        area = sub.groupby("zone")["area_km2"].sum()
        regions.append({
            "id": slug(kind, name),
            "name": name,
            "kind": kind,
            "level": level,
            "countries": sorted(sub["iso3"].dropna().unique().tolist()),
            "member_count": len(members) if members is not None else int(sub["iso3"].nunique()),
            # Source-reported areas (AREA_KM2), by type of water.
            "national_waters_km2": round(float(area.get("national", 0.0)), 1),
            "shared_waters_km2": round(float(area.get("shared", 0.0)), 1),
            "high_seas_km2": round(float(area.get("high_seas", 0.0)), 1),
            "piece_index": piece_idx,
        })

    # Sea areas, plus a parent for basins sharing a prefix.
    by_sea = pieces.groupby("iho_sea").indices
    parents = defaultdict(list)
    for sea, idx in by_sea.items():
        add("sea", sea, "IHO sea area", idx)
        if " - " in sea:
            parents[sea.split(" - ")[0]].extend(idx)
    for parent, idx in parents.items():
        if parent not in by_sea:
            add("sea", parent, "IHO sea area (all basins)", idx)

    # UN M49 groupings at each level.
    piece_iso3 = pieces["iso3"].to_numpy()
    for level in M49_LEVELS:
        groups = defaultdict(set)
        for row in m49:
            if row.get(level) and row.get("ISO-alpha3 Code"):
                groups[row[level]].add(row["ISO-alpha3 Code"])
        for name, members in groups.items():
            # piece_iso3 is None for shared/high-seas pieces, so isin skips them
            add("un", name, f"UN M49 {level.replace(' Name', '').lower()}",
                np.flatnonzero(np.isin(piece_iso3, list(members))), members)

    ids = [r["id"] for r in regions]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise RuntimeError(f"duplicate region ids: {sorted(dupes)}")

    # Which sites touch which region: one vectorised spatial-index query.
    sites = gpd.read_parquet(SITES, columns=["region_id", "geometry"])
    piece_i, site_j = sites.sindex.query(pieces.geometry.to_numpy(), predicate="intersects")
    sites_of_piece = defaultdict(set)
    for p, s in zip(piece_i, site_j):
        sites_of_piece[int(p)].add(int(s))
    site_ids = sites["region_id"].to_numpy()
    membership = {}
    for r in regions:
        idx = set().union(*(sites_of_piece[p] for p in r["piece_index"]))
        membership[r["id"]] = sorted(site_ids[list(idx)].tolist()) if idx else []
        r["site_count"] = len(idx)

    CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    pieces.to_parquet(PIECES_PATH)
    CATALOG_PATH.write_text(json.dumps({
        "sources": [
            "Marine Regions, EEZ x IHO v5 (2024-10-10), CC BY 4.0",
            "UN Statistics Division, M49 standard country or area codes",
        ],
        "regions": sorted(regions, key=lambda r: (r["kind"], r["name"])),
    }, indent=1), encoding="utf-8")
    MEMBERSHIP_PATH.write_text(json.dumps(membership), encoding="utf-8")
    kinds = defaultdict(int)
    for r in regions:
        kinds[r["kind"]] += 1
    print(f"wrote {len(regions)} regions {dict(kinds)} ({time.perf_counter() - t0:.0f}s)")


if __name__ == "__main__":
    main()
