"""Download Exclusive Economic Zones from Marine Regions and build:

  data/processed/eez_areas.json   {"FRA": km2, ...}  (used by the stats API)
  frontend/data/eez.geojson       simplified polygons (used by the map)

Source: Marine Regions / VLIZ (https://www.marineregions.org), EEZ layer,
licensed CC BY 4.0. Attribution: Flanders Marine Institute (VLIZ), Maritime
Boundaries Geodatabase.

Run from the solution/ directory:
    python scripts/build_eez.py            # download + build (~20 min)
    python scripts/build_eez.py --retag    # re-tag an existing eez.geojson only
Requires: shapely (pip install shapely).
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, mapping, shape

WFS = "https://geo.vliz.be/geoserver/MarineRegions/wfs"
PAGE_SIZE = 10
WORKERS = 8
SIMPLIFY_DEG = 0.1
MIN_PART_DEG2 = 0.05  # ~ 600 km2 at the equator
COORD_DECIMALS = 2
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
AREAS_OUT = ROOT / "data" / "processed" / "eez_areas.json"
GEOJSON_OUT = ROOT / "frontend" / "data" / "eez.geojson"
CACHE_DIR = ROOT / "data" / "processed" / "eez_pages"


def fetch_page(start: int, cache: bool = False) -> dict:
    cache_file = CACHE_DIR / f"page_{start}.json"
    if cache and cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))
    page = _fetch_page_remote(start)
    if cache:
        cache_file.write_text(json.dumps(page), encoding="utf-8")
        print(f"fetched page at {start}", flush=True)
    return page


def _fetch_page_remote(start: int) -> dict:
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "MarineRegions:eez",
        "outputFormat": "application/json",
        "sortBy": "mrgid",
        "count": PAGE_SIZE,
        "startIndex": start,
        "propertyName": "mrgid,geoname,iso_ter1,iso_sov1,sovereign1,area_km2,the_geom",
    }
    url = f"{WFS}?{urllib.parse.urlencode(params)}"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=180) as resp:
                return json.load(resp)
        except Exception as exc:  # network hiccups on a large public service
            print(f"  retry {attempt + 1} after error: {exc}")
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch page starting at {start}")


def strip_small_parts(geom):
    """Drop tiny polygons and tiny holes (islands) that only bloat the
    display file. Area figures come from the source attribute, not this."""
    polys = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    kept = []
    for poly in polys:
        if poly.area < MIN_PART_DEG2:
            continue
        holes = [r for r in poly.interiors if Polygon(r).area >= MIN_PART_DEG2]
        kept.append(Polygon(poly.exterior, holes))
    # Never return empty: small EEZs fall back to their largest part.
    if not kept:
        kept = [max(polys, key=lambda p: p.area)]
    return MultiPolygon(kept)


def round_coords(obj):
    if isinstance(obj, (list, tuple)):
        if obj and isinstance(obj[0], (int, float)):
            return [round(c, COORD_DECIMALS) for c in obj[:2]]
        return [round_coords(o) for o in obj]
    return obj


DISPUTED_PREFIXES = {
    "overlapping claim": "overlapping_claim",
    "joint regime": "joint_regime",
}


def zone_kind(name: str | None) -> str:
    """'eez', 'overlapping_claim' or 'joint_regime', from the Marine Regions
    zone name ('Overlapping claim Ile Tromelin: France / Madagascar / ...').

    Disputed and shared zones get no single owning country (iso3 = None):
    otherwise they'd be attributed to whichever claimant is listed first,
    e.g. "France" would highlight a zone near Vanuatu. This matches the stats
    build (backend/services/protection_stats.load_eez), which excludes them.
    """
    lowered = (name or "").lower()
    for prefix, kind in DISPUTED_PREFIXES.items():
        if lowered.startswith(prefix):
            return kind
    return "eez"


def single_territory_claims() -> dict[str, str]:
    """Zone name -> territory, for "overlapping claims" that are really one
    territory's own waters with disputed sovereignty (Ukraine, Falklands,
    Western Sahara, ...). Read from the EEZ x IHO shapefile, whose ISO_TER
    codes the WFS layer lacks; same rule as backend/core/eez_rules.py."""
    import pyogrio

    from backend.core.eez_rules import single_country_mask
    from backend.core.sources import SOURCES, eez_shapefile

    if not SOURCES["eez"].available(ROOT / "data/raw"):
        print("  no EEZ x IHO shapefile in data/raw/EEZ - all overlapping claims treated as shared")
        return {}
    df = pyogrio.read_dataframe(eez_shapefile(ROOT / "data/raw"), read_geometry=False,
                                columns=["EEZ", "ISO_TER1", "ISO_TER2"])
    own = df[df["ISO_TER2"].notna() & single_country_mask(df["ISO_TER1"], df["ISO_TER2"])]
    return dict(zip(own["EEZ"], own["ISO_TER1"]))


def retag_existing() -> None:
    """Apply zone_kind() to an already-built eez.geojson without re-downloading
    (the download takes ~20 min)."""
    data = json.loads(GEOJSON_OUT.read_text(encoding="utf-8"))
    own_waters = single_territory_claims()
    shared = owned = 0
    for feat in data["features"]:
        props = feat["properties"]
        kind = zone_kind(props.get("name"))
        claimant = props.get("first_claimant") or props.get("iso3")
        if kind == "eez":
            pass
        elif props.get("name") in own_waters:
            # disputed sovereignty, but the waters are this territory's own EEZ
            kind = "disputed_sovereignty"
            props["iso3"] = own_waters[props["name"]]
            owned += 1
        else:
            props["first_claimant"] = claimant
            props["iso3"] = None
            shared += 1
        props["kind"] = kind
    GEOJSON_OUT.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"retagged {GEOJSON_OUT}: {shared} shared zones (no single country), "
          f"{owned} disputed-sovereignty zones kept with their territory")


def main() -> None:
    if "--retag" in sys.argv:
        retag_existing()
        return
    areas: dict[str, float] = {}
    features = []
    # The service is slow per request, so fetch pages in parallel and cache
    # each raw page on disk (re-running resumes instead of starting over).
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    total = fetch_page(0, cache=True)["numberMatched"]
    starts = list(range(0, total, PAGE_SIZE))
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        pages = list(pool.map(lambda s: fetch_page(s, cache=True), starts))
    for start, page in zip(starts, pages):
        returned = page["features"]
        for feat in returned:
            props = feat["properties"]
            kind = zone_kind(props.get("geoname"))
            first_claimant = props.get("iso_ter1") or props.get("iso_sov1")
            code = first_claimant if kind == "eez" else None
            if code and props.get("area_km2"):
                areas[code] = round(areas.get(code, 0.0) + float(props["area_km2"]), 2)
            if not feat.get("geometry"):
                continue
            geom = strip_small_parts(shape(feat["geometry"])).simplify(
                SIMPLIFY_DEG, preserve_topology=True
            )
            if geom.is_empty:
                continue
            gj = mapping(geom)
            features.append({
                "type": "Feature",
                "properties": {
                    "iso3": code,
                    "kind": kind,
                    **({"first_claimant": first_claimant} if kind != "eez" else {}),
                    "name": props.get("geoname"),
                    "sovereign": props.get("sovereign1"),
                    "area_km2": props.get("area_km2"),
                },
                "geometry": {"type": gj["type"], "coordinates": round_coords(gj["coordinates"])},
            })

    AREAS_OUT.parent.mkdir(parents=True, exist_ok=True)
    GEOJSON_OUT.parent.mkdir(parents=True, exist_ok=True)
    AREAS_OUT.write_text(json.dumps(areas, indent=1, sort_keys=True), encoding="utf-8")
    GEOJSON_OUT.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"wrote {AREAS_OUT} ({len(areas)} countries)")
    print(f"wrote {GEOJSON_OUT} ({len(features)} zones)")


if __name__ == "__main__":
    main()
