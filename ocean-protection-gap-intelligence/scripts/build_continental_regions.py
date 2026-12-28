"""Continental regions layer (6 Dec): EEZs grouped by UN M49 region, one shape per group.

    python scripts/build_continental_regions.py

Reads   data/processed/eez.parquet        (one EEZ per row, ISO_TER1 = the territory's ISO3)
        data/reference/un_m49.csv         (UN M49 table, English, one row per country or area)
        data/processed/country_stats.json (protected km2 per territory, newest week)
Writes  frontend/data/continental_regions.geojson (tracked, served with the page)

Groups are the M49 regions, with the Americas split in two by the M49 sub-regions, so the
map has "Latin America and the Caribbean" and "Northern America" as well as Africa, Asia,
Europe and Oceania. An EEZ goes to the group of its territory (French Polynesia is Oceania,
not Europe). EEZs with no territory code (joint regimes, disputed areas) or no M49 row are
left out and listed in the file's "not_grouped". Parts of a country without a territory code
of their own take the sovereign's group, so Hawaii is in Northern America, the Azores and the
Canary Islands in Europe, and Galapagos in Latin America. M49 puts all of Russia in Europe, so
its Pacific waters are in Europe here too. Taiwan has no M49 row and stays ungrouped.

Figures per group: EEZ area (sum of the EEZ areas) and protected area (sum of the
territories' protected km2 in country_stats.json), so % protected is exact for the group.
Highly protected and important-area figures are per country in country_stats.json and are not
split by territory, so they are not given for groups.

M49 source: United Nations Statistics Division, Standard country or area codes for statistical
use (M49), https://unstats.un.org/unsd/methodology/m49/overview/ (English table, read 6 Dec 2026).
Refresh data/reference/un_m49.csv with --refresh-m49 (downloads that page).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

import geopandas as gpd
from shapely.geometry import mapping
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
EEZ = ROOT / "data" / "processed" / "eez.parquet"
M49 = ROOT / "data" / "reference" / "un_m49.csv"
STATS = ROOT / "data" / "processed" / "country_stats.json"
OUT = ROOT / "frontend" / "data" / "continental_regions.geojson"
M49_URL = "https://unstats.un.org/unsd/methodology/m49/overview/"
M49_CITATION = ("United Nations Statistics Division, Standard country or area codes for statistical use (M49), "
                "https://unstats.un.org/unsd/methodology/m49/overview/")
SIMPLIFY_DEG = 0.05  # display only; about 5 km
GROUPS = {  # id -> name, in the order they are listed
    "africa": "Africa",
    "latin_america": "Latin America and the Caribbean",
    "northern_america": "Northern America",
    "asia": "Asia",
    "europe": "Europe",
    "oceania": "Oceania",
}


def group_of(row: dict) -> str | None:
    region = row.get("region", "")
    if region == "Americas":
        return "latin_america" if row.get("subregion") == "Latin America and the Caribbean" else "northern_america"
    return {"Africa": "africa", "Asia": "asia", "Europe": "europe", "Oceania": "oceania"}.get(region)


def refresh_m49() -> int:
    req = urllib.request.Request(M49_URL, headers={"User-Agent": "Mozilla/5.0"})
    src = urllib.request.urlopen(req, timeout=60).read().decode("utf-8")
    start = src.index("downloadTableEN")
    table = src[start:src.index("</table>", start)]
    rows = []
    for tr in re.findall(r"<tr>(.*?)</tr>", table, re.S):
        tr = re.sub(r"<!--.*?-->", "", tr, flags=re.S)
        cells = [html.unescape(re.sub(r"\s+", " ", c)).strip() for c in re.findall(r"<td>(.*?)</td>", tr, re.S)]
        if len(cells) >= 12 and re.fullmatch(r"[A-Z]{3}", cells[11]):
            rows.append(cells)
    M49.parent.mkdir(parents=True, exist_ok=True)
    with M49.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["iso3", "country", "m49", "region_code", "region", "subregion_code", "subregion", "intermediate_code", "intermediate"])
        for c in sorted(rows, key=lambda c: c[11]):
            w.writerow([c[11], c[8], c[9], c[2], c[3], c[4], c[5], c[6], c[7]])
    return len(rows)


def territory_protected(stats: dict) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
    """Protected km2 per territory code, and per sovereign the "none" part: (eez_km2, protected_km2)
    of its waters without a territory code (Alaska and Hawaii, the Azores, overlapping claims)."""
    out: dict[str, float] = {}
    none: dict[str, tuple[float, float]] = {}
    for sov, country in stats["countries"].items():
        for iso, ter in (country.get("territories") or {}).items():
            if ter.get("protected_km2") is None:
                continue
            if iso == "none":
                none[sov] = (float(ter.get("eez_km2") or 0), float(ter["protected_km2"]))
            else:
                out[iso] = out.get(iso, 0.0) + float(ter["protected_km2"])
    return out, none


def build() -> dict:
    with M49.open(encoding="utf-8") as f:
        m49 = {row["iso3"]: row for row in csv.DictReader(f)}
    stats = json.loads(STATS.read_text(encoding="utf-8"))
    protected, none_part = territory_protected(stats)
    eez = gpd.read_parquet(EEZ)
    members: dict[str, list] = {g: [] for g in GROUPS}
    fallback_km2: dict[str, dict[str, float]] = {g: {} for g in GROUPS}  # group -> sovereign -> km2
    not_grouped = []
    for _, row in eez.iterrows():
        fell_back = not isinstance(row["ISO_TER1"], str)
        # Parts of a country (Alaska, Hawaii, the Azores, Galapagos) have no territory code of their
        # own: they take the sovereign's. Overlapping claims have neither and stay ungrouped.
        iso = row["ISO_TER1"] if isinstance(row["ISO_TER1"], str) else None
        if iso is None and not str(row["EEZ"]).startswith("Overlapping claim") and isinstance(row["ISO_SOV1"], str):
            iso = row["ISO_SOV1"]
        row = row.copy()
        row["ISO_TER1"] = iso
        group = group_of(m49[iso]) if iso in m49 else None
        if group is None:
            not_grouped.append(str(row["EEZ"]))
            continue
        members[group].append(row)
        if fell_back:
            sov = row["ISO_SOV1"]
            fallback_km2[group][sov] = fallback_km2[group].get(sov, 0.0) + float(row["AREA_KM2"] or 0)
    features = []
    for gid, name in GROUPS.items():
        rows = members[gid]
        if not rows:
            continue
        shape = unary_union([r["geometry"] for r in rows]).simplify(SIMPLIFY_DEG, preserve_topology=True)
        # Where the name is written on the map: a point inside the largest part of the group. (The
        # middle of the whole box is useless for Oceania, which crosses the 180th meridian.)
        parts = list(shape.geoms) if hasattr(shape, "geoms") else [shape]
        spot = max(parts, key=lambda g: g.area).representative_point()
        eez_km2 = sum(float(r["AREA_KM2"] or 0) for r in rows)
        territories = sorted({r["ISO_TER1"] for r in rows})
        # Waters that took the sovereign's code are not in the sovereign's own territory figure:
        # they are in its "none" part, shared by area when that part also holds overlapping claims.
        fell_back = fallback_km2[gid]
        prot = sum(protected.get(t, 0.0) for t in territories)
        for sov, km2 in fell_back.items():
            none_km2, none_prot = none_part.get(sov, (0.0, 0.0))
            if none_km2 > 0:
                prot += none_prot * min(1.0, km2 / none_km2)
        missing = [t for t in territories if t not in protected and t not in none_part]
        features.append({
            "type": "Feature",
            "geometry": mapping(shape),
            "properties": {
                "id": gid, "name": name, "label": [round(spot.y, 3), round(spot.x, 3)],
                "eez_km2": round(eez_km2, 1), "protected_km2": round(prot, 1),
                "pct_protected": round(100 * prot / eez_km2, 2) if eez_km2 else None,
                "territories": territories, "sovereigns": len({r["ISO_SOV1"] for r in rows}),
                "territories_without_figures": missing,
            },
        })
    return {
        "type": "FeatureCollection",
        "week": stats.get("week"),
        "source": M49_CITATION,
        "not_grouped": sorted(not_grouped),
        "features": features,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--refresh-m49", action="store_true", help="download the UN M49 table again first")
    args = ap.parse_args()
    if args.refresh_m49:
        print(f"M49 rows: {refresh_m49()}")
    data = build()
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    text = re.sub(r"(\d+\.\d{4})\d+", r"\1", text)  # 4 decimals (about 10 m) is plenty for display
    OUT.write_text(text, encoding="utf-8")
    for f in data["features"]:
        p = f["properties"]
        print(f"{p['name']}: {len(p['territories'])} territories, {p['eez_km2']:,.0f} km2 EEZ, {p['pct_protected']}% protected"
              + (f", no figures for {p['territories_without_figures']}" if p["territories_without_figures"] else ""))
    print(f"not grouped: {len(data['not_grouped'])} EEZs")
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
