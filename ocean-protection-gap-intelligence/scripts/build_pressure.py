"""Fishing pressure from Global Fishing Watch (method: backend/services/pressure.py).

For every EEZ in the Marine Regions EEZ x IHO file, one GFW 4Wings report (AIS
apparent fishing effort, 0.1 degree cells, one calendar year, grouped by gear) is
fetched and cached under data/raw/GFW/api_cache/ (git-ignored, like all raw data).

Writes data/processed/pressure/:
  gfw_pressure.json         per sovereign: fishing hours, hours per 1,000 km2 of EEZ,
                            pressure level (thirds); per EEZ totals and gear split
  fishing_grid_{year}.parquet  one row per 0.1 degree cell: lat, lon (cell centre),
                            hours, top gear - for the agents' site factor and the map
and fills pressure_level (and the fishing figures) in data/processed/country_stats.json
and country_protection.json, so the stats panel, reports and chat show it without a
full stats rebuild (scripts/build_stats.py applies the same file when it runs).

Needs GFW_API_TOKEN in solution/.env (git-ignored). Run from solution/:
    python scripts/build_pressure.py              # 2024, all EEZs
    python scripts/build_pressure.py --year 2023
    python scripts/build_pressure.py --only 8325  # one EEZ (Fiji), for testing; no outputs written
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import pandas as pd  # noqa: E402
import pyogrio  # noqa: E402

from backend.core.sources import eez_shapefile  # noqa: E402
from backend.services import pressure as pr  # noqa: E402

API = "https://gateway.api.globalfishingwatch.org/v3/4wings/report"
DATASET = "public-global-fishing-effort:latest"
CACHE = ROOT / "data" / "raw" / "GFW" / "api_cache"
# Cloudflare in front of the API rejects the default Python client name (error 1010).
USER_AGENT = "gdsc-ocean-protection/1.0 (research; WWF hackathon)"


def log(msg: str) -> None:
    print(msg, flush=True)


def token() -> str:
    tok = os.environ.get("GFW_API_TOKEN")
    if not tok:
        from dotenv import dotenv_values

        tok = dotenv_values(ROOT / ".env").get("GFW_API_TOKEN")
    if not tok:
        raise SystemExit("GFW_API_TOKEN not set (put it in solution/.env)")
    return tok


def eez_list() -> pd.DataFrame:
    df = pyogrio.read_dataframe(eez_shapefile(ROOT / "data" / "raw"), read_geometry=False,
                                columns=["EEZ_MRGID", "EEZ", "ISO_SOV1", "AREA_KM2"],
                                where="EEZ_MRGID <> 0 AND ISO_SOV1 IS NOT NULL")
    return (df.groupby("EEZ_MRGID").agg(eez=("EEZ", "first"), iso3=("ISO_SOV1", "first"), km2=("AREA_KM2", "sum"))
            .reset_index().rename(columns={"EEZ_MRGID": "eez_id"}))


def fetch(eez_id: int, year: int, tok: str, retries: int = 6) -> list[dict]:
    """Rows {lat, lon, geartype, hours, ...} for one EEZ and year, cached on disk."""
    cache = CACHE / f"eez_{eez_id}_{year}.json.gz"
    if cache.exists():
        with gzip.open(cache, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    q = {"spatial-resolution": "LOW", "temporal-resolution": "YEARLY", "group-by": "GEARTYPE",
         "datasets[0]": DATASET, "date-range": f"{year}-01-01,{year + 1}-01-01", "format": "JSON"}
    body = json.dumps({"region": {"dataset": "public-eez-areas", "id": int(eez_id)}}).encode()
    headers = {"Authorization": "Bearer " + tok, "Content-Type": "application/json",
               "Accept": "application/json", "User-Agent": USER_AGENT}
    for attempt in range(retries):
        req = urllib.request.Request(API + "?" + urllib.parse.urlencode(q), data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                payload = json.load(resp)
            break
        except urllib.error.HTTPError as err:
            if err.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                wait = int(err.headers.get("Retry-After") or 0) or min(120, 5 * 2 ** attempt)
                log(f"    HTTP {err.code}, retry in {wait}s")
                time.sleep(wait)
                continue
            if err.code == 422:  # region unknown to GFW (e.g. a tiny joint area): no data, not an error
                log(f"    EEZ {eez_id}: not a GFW region (422), counted as 0 hours")
                payload = {"entries": []}
                break
            raise SystemExit(f"GFW request failed for EEZ {eez_id}: HTTP {err.code} {err.read()[:200]!r}")
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt < retries - 1:
                time.sleep(min(120, 5 * 2 ** attempt))
                continue
            raise SystemExit(f"GFW request failed for EEZ {eez_id}: {err}")
    # An EEZ with no recorded fishing comes back as {"<dataset>": null}: no rows, 0 hours.
    rows = [r for entry in payload.get("entries") or [] for rs in entry.values() for r in (rs or [])]
    rows = [{"lat": r["lat"], "lon": r["lon"], "geartype": r.get("geartype") or "unknown", "hours": float(r["hours"])}
            for r in rows if "lat" in r and r.get("hours")]
    CACHE.mkdir(parents=True, exist_ok=True)
    with gzip.open(cache, "wt", encoding="utf-8") as fh:
        json.dump(rows, fh)
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, default=2024)
    ap.add_argument("--only", type=int, nargs="*", help="EEZ_MRGID(s) to fetch, for testing (no outputs written)")
    args = ap.parse_args()
    tok = token()
    eez = eez_list()
    if args.only:
        eez = eez[eez["eez_id"].isin(args.only)]
    log(f"{len(eez)} EEZs, {eez['iso3'].nunique()} sovereigns, year {args.year}")

    t0 = time.time()
    per_eez, cells = {}, defaultdict(lambda: defaultdict(float))  # (lat, lon) -> gear -> hours
    for i, row in enumerate(eez.itertuples(index=False), 1):
        rows = fetch(int(row.eez_id), args.year, tok)
        by_gear = defaultdict(float)
        for r in rows:
            by_gear[r["geartype"]] += r["hours"]
            key = (round(r["lat"], 2), round(r["lon"], 2))
            # A border cell can be reported for two EEZs: keep the larger value per gear, not the sum.
            cells[key][r["geartype"]] = max(cells[key][r["geartype"]], r["hours"])
        total = sum(by_gear.values())
        per_eez[int(row.eez_id)] = {"eez": row.eez, "iso3": row.iso3, "eez_km2": round(float(row.km2), 1),
                                   "fishing_hours": round(total, 1),
                                   "by_gear": {g: round(h, 1) for g, h in sorted(by_gear.items(), key=lambda x: -x[1])}}
        if i % 20 == 0 or i == len(eez):
            log(f"  [{i}/{len(eez)}] {time.time() - t0:.0f}s - last: {row.eez[:50]} {total:,.0f} h")

    if args.only:
        log(json.dumps(per_eez, indent=1)[:2000])
        log("--only: test run, no outputs written")
        return

    hours = defaultdict(float)
    km2 = defaultdict(float)
    for v in per_eez.values():
        hours[v["iso3"]] += v["fishing_hours"]
        km2[v["iso3"]] += v["eez_km2"]
    # Same EEZ area as the protection stats where they exist, so the two line up.
    stats_path = ROOT / "data" / "processed" / "country_stats.json"
    team = json.loads(stats_path.read_text(encoding="utf-8"))["countries"] if stats_path.exists() else {}
    area = {iso: (team[iso]["eez_km2"] if iso in team and team[iso].get("eez_km2") else a) for iso, a in km2.items()}
    result = pr.country_pressure(dict(hours), area, args.year)
    gear_totals = defaultdict(float)
    for v in per_eez.values():
        for g, h in v["by_gear"].items():
            gear_totals[g] += h
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "year": args.year,
        "source": pr.CITATION,
        "dataset": DATASET,
        "method": ("AIS apparent fishing hours in each sovereign's EEZs (ISO_SOV1, as build_stats.py) per 1,000 km2 "
                   "of EEZ; pressure_level = thirds of that density across countries."),
        "notes": ["Indicative only: AIS covers only vessels that carry and transmit it; small-scale fisheries are "
                  "under-represented and AIS reception varies by region.",
                  "0 hours means no AIS-recorded fishing in GFW's data, not that no fishing happens (checked 30 Nov: "
                  "Jamaica and the Dominican Republic are 0 in 2023 and 2024, by region id and by custom polygon). "
                  "Large no-take reserves (Pitcairn, Tristan da Cunha, Easter Island) are also 0.",
                  "High seas (outside any EEZ) are not included."],
        "thresholds_per_1000km2": result["thresholds_per_1000km2"],
        "total_hours": round(sum(hours.values()), 1),
        "by_gear": {g: round(h, 1) for g, h in sorted(gear_totals.items(), key=lambda x: -x[1])},
        "countries": result["countries"],
        "eez": {str(k): v for k, v in per_eez.items()},
    }
    pr.PRESSURE_DIR.mkdir(parents=True, exist_ok=True)
    pr.PRESSURE_PATH.write_text(json.dumps(out, indent=1), encoding="utf-8")
    levels = pd.Series([c["pressure_level"] for c in out["countries"].values()]).value_counts().to_dict()
    log(f"wrote {pr.PRESSURE_PATH}: {len(out['countries'])} countries {levels}, "
        f"thresholds {out['thresholds_per_1000km2']} h/1000 km2, {out['total_hours']:,.0f} h total")

    grid = pd.DataFrame([{"lat": lat, "lon": lon, "hours": round(sum(g.values()), 3),
                          "top_gear": max(g.items(), key=lambda x: x[1])[0]} for (lat, lon), g in cells.items()])
    grid_path = pr.PRESSURE_DIR / f"fishing_grid_{args.year}.parquet"
    grid.astype({"lat": "float32", "lon": "float32", "hours": "float32"}).to_parquet(grid_path, index=False)
    log(f"wrote {grid_path}: {len(grid):,} cells")

    for name in ("country_stats.json", "country_protection.json"):
        path = ROOT / "data" / "processed" / name
        if path.exists():
            stats = json.loads(path.read_text(encoding="utf-8"))
            n = pr.apply_to_stats(stats, out)
            path.write_text(json.dumps(stats, indent=1), encoding="utf-8")
            log(f"filled pressure in {name}: {n} of {len(stats.get('countries', {}))} countries")


if __name__ == "__main__":
    main()
