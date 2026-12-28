"""Fishing pressure from the Global Fishing Watch daily CSV files (no API, no network).

Same outputs as scripts/build_pressure.py, built from the per-vessel daily files in
data/raw/mmsi-daily-csvs-10-v3-2024/ (one CSV per day; columns date, cell_ll_lat,
cell_ll_lon, mmsi, hours, fishing_hours; cell_ll_* is the lower-left corner of a 0.1
degree cell; there is no gear column).

Method
  1. Stream every CSV in chunks and sum `fishing_hours` per 0.1 degree cell over the
     year. `fishing_hours` (apparent fishing) is used, not `hours` (all time seen in the
     cell), because the pressure measure is fishing effort, as in the API build. The
     `hours` total is only reported. The mmsi column is never read, so no MMSI reaches
     any output.
  2. Assign each cell centre (corner + 0.05) to an EEZ polygon of the same EEZ file as
     build_pressure.py (backend.core.sources.eez_shapefile, pyogrio). A centre inside
     several polygons (overlapping claims, joint areas) goes to the first EEZ_MRGID, as
     the API build does. Country = ISO_SOV1, like build_stats.py. Centres in no EEZ are
     high seas (or land): counted and reported, left out of the country totals.
  3. pr.country_pressure: hours per sovereign, hours per 1,000 km2 of EEZ, thresholds in
     thirds.

Writes data/processed/pressure/ (git-ignored): gfw_pressure.json and
fishing_grid_{year}.parquet (lat, lon, hours, top_gear = "unknown": the CSVs carry no gear),
then fills the pressure fields of country_stats.json and country_protection.json.

Grid coordinates: the consumers (backend/services/fishing_grid.py and
backend/agents/data_collection.py) read lat/lon as the cell's LOWER-LEFT corner, as the API
build writes them. So the default here is --grid-anchor corner. --grid-anchor centre
writes centres (corner + 0.05); do not use it with the current backend code, which would
then shift the layer by half a cell.

Run from solution/ (use --dry-run first; the full run reads 3.35 GB):
    python scripts/build_pressure_csv.py --dry-run
    python scripts/build_pressure_csv.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import build_pressure as bp  # noqa: E402  (scripts/ is on the path when run as a script or from tests)
from backend.core.sources import eez_shapefile  # noqa: E402
from backend.services import pressure as pr  # noqa: E402

CSV_DIR = Path("data/raw/mmsi-daily-csvs-10-v3-2024")
FILE_PATTERN = "mmsi-daily-csvs-10-v3-*.csv"
USECOLS = ["date", "cell_ll_lat", "cell_ll_lon", "hours", "fishing_hours"]  # mmsi is deliberately not read
RES = 0.1
GEAR = "unknown"
LICENCE = "CC BY-NC 4.0 (non-commercial)"
CREDIT = "Global Fishing Watch. www.globalfishingwatch.org"
DATE_IN_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})\.csv$")

log = bp.log


def peak_memory_mb() -> float | None:
    """Peak working set of this process in MB (Windows only; None elsewhere). Approximate."""
    try:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        c = Counters()
        c.cb = ctypes.sizeof(c)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return None
        return round(c.PeakWorkingSetSize / 1024 / 1024, 0)
    except Exception:  # not Windows, or the call failed: memory is only informational
        return None


def list_files(folder: Path) -> list[Path]:
    return sorted(folder.glob(FILE_PATTERN))


def file_day(path: Path) -> str | None:
    m = DATE_IN_NAME.search(path.name)
    return m.group(1) if m else None


def _empty_stats() -> dict:
    return {"files": 0, "rows_read": 0, "rows_used": 0, "rows_nan_fishing_hours": 0, "rows_negative_fishing_hours": 0,
            "rows_bad_coordinates": 0, "rows_not_on_0.1_grid": 0, "rows_fishing_gt_hours": 0,
            "rows_date_differs_from_filename": 0, "dates": set()}


def aggregate_csvs(files: list[Path], chunksize: int = 1_000_000, progress=None) -> tuple[pd.DataFrame, dict]:
    """Sum fishing_hours and hours per 0.1 degree cell over all files.

    Returns (cells, stats). cells has int columns ilat, ilon (corner in tenths of a degree)
    and float columns fishing_hours, hours, one row per cell seen (also cells whose fishing
    is 0). Rows with a NaN or negative fishing_hours, or a corner outside the globe, are
    dropped and counted in stats. Reads in chunks, so memory stays small.
    """
    stats = _empty_stats()
    parts: list[pd.DataFrame] = []

    def merge(frames: list[pd.DataFrame]) -> pd.DataFrame:
        return pd.concat(frames).groupby(level=[0, 1], sort=False).sum()

    t0 = time.time()
    for n, path in enumerate(files, 1):
        stats["files"] += 1
        day = file_day(path)
        for chunk in pd.read_csv(path, usecols=USECOLS, chunksize=chunksize,
                                 dtype={"date": "string", "cell_ll_lat": "float64", "cell_ll_lon": "float64",
                                        "hours": "float64", "fishing_hours": "float64"}):
            stats["rows_read"] += len(chunk)
            stats["dates"].update(chunk["date"].dropna().unique().tolist())
            if day is not None:
                stats["rows_date_differs_from_filename"] += int((chunk["date"] != day).sum())
            lat = chunk["cell_ll_lat"].to_numpy()
            lon = chunk["cell_ll_lon"].to_numpy()
            fh = chunk["fishing_hours"].to_numpy()
            hrs = np.nan_to_num(chunk["hours"].to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
            nan_fh = ~np.isfinite(fh)
            neg_fh = np.isfinite(fh) & (fh < 0)
            # lower-left corners run -90 .. 89.9 and -180 .. 179.9 (small tolerance for float text)
            bad_xy = ~(np.isfinite(lat) & np.isfinite(lon) & (lat >= -90 - 1e-6) & (lat <= 90 - RES + 1e-6)
                       & (lon >= -180 - 1e-6) & (lon <= 180 - RES + 1e-6))
            ok = ~(nan_fh | neg_fh | bad_xy)
            stats["rows_nan_fishing_hours"] += int(nan_fh.sum())
            stats["rows_negative_fishing_hours"] += int(neg_fh.sum())
            stats["rows_bad_coordinates"] += int((bad_xy & ~nan_fh & ~neg_fh).sum())
            stats["rows_used"] += int(ok.sum())
            lat, lon, fh, hrs = lat[ok], lon[ok], fh[ok], hrs[ok]
            tl, tn = lat * 10.0, lon * 10.0
            stats["rows_not_on_0.1_grid"] += int(((np.abs(tl - np.rint(tl)) > 1e-3) | (np.abs(tn - np.rint(tn)) > 1e-3)).sum())
            stats["rows_fishing_gt_hours"] += int((fh > hrs + 1e-3).sum())
            part = pd.DataFrame({"ilat": np.rint(tl).astype(np.int32), "ilon": np.rint(tn).astype(np.int32),
                                 "fishing_hours": fh, "hours": hrs})
            parts.append(part.groupby(["ilat", "ilon"], sort=False).sum())
            if len(parts) >= 12:
                parts = [merge(parts)]
        if progress and (n % 20 == 0 or n == len(files)):
            progress(f"  [{n}/{len(files)}] {time.time() - t0:.0f}s, {stats['rows_read']:,} rows, "
                     f"{sum(len(p) for p in parts):,} cells so far")
    cells = merge(parts).reset_index() if parts else pd.DataFrame(
        {"ilat": np.array([], dtype=np.int32), "ilon": np.array([], dtype=np.int32),
         "fishing_hours": np.array([], dtype=float), "hours": np.array([], dtype=float)})
    stats["dates"] = sorted(stats["dates"])
    return cells, stats


def cell_corner(ilat, ilon) -> tuple[np.ndarray, np.ndarray]:
    """Lower-left corner in degrees from integer tenths."""
    return np.round(np.asarray(ilat) / 10.0, 1), np.round(np.asarray(ilon) / 10.0, 1)


def cell_centre(ilat, ilon) -> tuple[np.ndarray, np.ndarray]:
    """Centre of the 0.1 degree cell: corner + 0.05."""
    lat, lon = cell_corner(ilat, ilon)
    return np.round(lat + RES / 2, 2), np.round(lon + RES / 2, 2)


def load_eez_polygons() -> tuple[list, np.ndarray, np.ndarray, np.ndarray]:
    """EEZ pieces sorted by EEZ_MRGID: (geometries, eez_ids, iso3, names). Same filter as
    build_pressure.eez_list()."""
    import pyogrio

    df = pyogrio.read_dataframe(eez_shapefile(ROOT / "data" / "raw"), columns=["EEZ_MRGID", "EEZ", "ISO_SOV1"],
                                where="EEZ_MRGID <> 0 AND ISO_SOV1 IS NOT NULL")
    if df.crs is not None and df.crs.to_epsg() != 4326:
        df = df.to_crs(4326)
    df = df.sort_values("EEZ_MRGID", kind="stable").reset_index(drop=True)
    return (list(df.geometry.values), df["EEZ_MRGID"].to_numpy(dtype="int64"),
            df["ISO_SOV1"].to_numpy(dtype=object), df["EEZ"].to_numpy(dtype=object))


def assign_cells_to_pieces(lat, lon, geoms, batch: int = 400_000) -> tuple[np.ndarray, int]:
    """Index of the first geometry (lowest index) that contains or touches each point, or -1.
    Also returns how many points matched more than one geometry. geoms should be sorted so that
    the first match is the wanted one (load_eez_polygons sorts by EEZ_MRGID)."""
    import shapely

    lat = np.asarray(lat, dtype="float64")
    lon = np.asarray(lon, dtype="float64")
    out = np.full(len(lat), -1, dtype=np.int64)
    multi = 0
    if not len(lat) or not len(geoms):
        return out, multi
    tree = shapely.STRtree(np.asarray(geoms, dtype=object))
    for s in range(0, len(lat), batch):
        pts = shapely.points(lon[s:s + batch], lat[s:s + batch])
        pi, gi = tree.query(pts, predicate="intersects")
        if not len(pi):
            continue
        order = np.lexsort((gi, pi))
        pi, gi = pi[order], gi[order]
        first = np.r_[True, pi[1:] != pi[:-1]]
        out[s + pi[first]] = gi[first]
        multi += int(len(np.unique(pi[~first])))
    return out, multi


def eez_totals(cells: pd.DataFrame, piece_idx: np.ndarray, eez_ids, iso3, names, km2_by_eez: dict) -> tuple[dict, dict]:
    """Per EEZ (id -> record like build_pressure.py) and per sovereign hours from matched cells."""
    m = piece_idx >= 0
    ids = np.asarray(eez_ids)[piece_idx[m]]
    h = cells["fishing_hours"].to_numpy()[m]
    by_id = pd.Series(h).groupby(ids).sum()
    info = {}
    for i, name, iso in zip(eez_ids, names, iso3):
        info.setdefault(int(i), (name, iso))
    per_eez = {}
    for eid, (name, iso) in sorted(info.items()):
        per_eez[eid] = {"eez": name, "iso3": iso, "eez_km2": round(float(km2_by_eez.get(eid, 0.0)), 1),
                        "fishing_hours": round(float(by_id.get(eid, 0.0)), 1),
                        "by_gear": {GEAR: round(float(by_id.get(eid, 0.0)), 1)} if by_id.get(eid, 0.0) else {}}
    hours = {}
    for v in per_eez.values():
        hours[v["iso3"]] = hours.get(v["iso3"], 0.0) + v["fishing_hours"]
    return per_eez, hours


def build_grid(cells: pd.DataFrame, anchor: str = "corner") -> pd.DataFrame:
    """One row per cell with fishing: lat, lon (corner or centre), hours, top_gear."""
    c = cells[cells["fishing_hours"] > 0]
    lat, lon = (cell_centre if anchor == "centre" else cell_corner)(c["ilat"].to_numpy(), c["ilon"].to_numpy())
    return pd.DataFrame({"lat": lat.astype("float32"), "lon": lon.astype("float32"),
                         "hours": c["fishing_hours"].round(3).to_numpy().astype("float32"), "top_gear": GEAR})


def expected_days(year: int) -> int:
    return (date(year + 1, 1, 1) - date(year, 1, 1)).days


def validate_inputs(files: list[Path], stats: dict, year: int, partial: bool) -> tuple[list[str], list[str]]:
    """(problems, warnings). Problems stop a full build; warnings are reported."""
    problems, warns = [], []
    days = sorted({d for d in (file_day(f) for f in files) if d})
    want = expected_days(year)
    if not partial and len(days) != want:
        problems.append(f"{len(days)} day files, expected {want}")
    if not partial:
        missing = sorted(set((date(year, 1, 1).fromordinal(date(year, 1, 1).toordinal() + i)).isoformat()
                             for i in range(want)) - set(days))
        if missing:
            problems.append(f"missing days: {missing[:5]}{'...' if len(missing) > 5 else ''}")
    if any(not d.startswith(str(year)) for d in days):
        problems.append(f"files outside year {year}")
    if stats["rows_date_differs_from_filename"]:
        problems.append(f"{stats['rows_date_differs_from_filename']} rows whose date differs from the file name")
    for k in ("rows_nan_fishing_hours", "rows_negative_fishing_hours", "rows_bad_coordinates"):
        if stats[k]:
            warns.append(f"{stats[k]:,} rows dropped: {k}")
    for k in ("rows_not_on_0.1_grid", "rows_fishing_gt_hours"):
        if stats[k]:
            warns.append(f"{stats[k]:,} rows: {k}")
    if stats["rows_used"] == 0:
        problems.append("no usable rows")
    return problems, warns


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=ROOT / CSV_DIR, help="folder with the daily CSV files")
    ap.add_argument("--year", type=int, default=2024)
    ap.add_argument("--chunksize", type=int, default=1_000_000, help="rows per chunk")
    ap.add_argument("--grid-anchor", choices=("corner", "centre"), default="corner",
                    help="lat/lon of the grid file: lower-left corner (what the backend reads, default) or centre")
    ap.add_argument("--dry-run", action="store_true", help="read 3 files and a small sample, write nothing")
    args = ap.parse_args(argv)

    files = list_files(args.dir)
    if not files:
        raise SystemExit(f"no files matching {FILE_PATTERN} in {args.dir}")
    t0 = time.time()
    if args.dry_run:
        picked = [files[0], files[len(files) // 2], files[-1]]
        log(f"DRY RUN: {len(files)} files found, reading {[p.name for p in picked]}")
        cells, stats = aggregate_csvs(picked, args.chunksize, log)
    else:
        log(f"{len(files)} files, {sum(f.stat().st_size for f in files) / 1e9:.2f} GB, year {args.year}")
        cells, stats = aggregate_csvs(files, args.chunksize, log)
    problems, warns = validate_inputs(files, stats, args.year, partial=args.dry_run)
    # the files that were not read in a dry run are checked by name only
    log(f"aggregated {stats['rows_read']:,} rows into {len(cells):,} cells in {time.time() - t0:.0f}s")

    sample = cells[cells["fishing_hours"] > 0].reset_index(drop=True)  # cells with no fishing are not mapped or joined
    if args.dry_run:
        sample = sample.iloc[:: max(1, len(sample) // 20000)].reset_index(drop=True)
    clat, clon = cell_centre(sample["ilat"].to_numpy(), sample["ilon"].to_numpy())
    t1 = time.time()
    geoms, eez_ids, iso3, names = load_eez_polygons()
    log(f"{len(geoms)} EEZ pieces read in {time.time() - t1:.0f}s; assigning {len(sample):,} cell centres")
    t1 = time.time()
    piece_idx, multi = assign_cells_to_pieces(clat, clon, geoms)
    log(f"EEZ join done in {time.time() - t1:.0f}s")
    matched = int((piece_idx >= 0).sum())

    eez_tbl = bp.eez_list()
    km2_by_eez = dict(zip(eez_tbl["eez_id"].astype(int), eez_tbl["km2"]))
    per_eez, hours = eez_totals(sample, piece_idx, eez_ids, iso3, names, km2_by_eez)
    km2: dict[str, float] = {}
    for v in per_eez.values():
        km2[v["iso3"]] = km2.get(v["iso3"], 0.0) + v["eez_km2"]
    stats_path = ROOT / "data" / "processed" / "country_stats.json"
    team = json.loads(stats_path.read_text(encoding="utf-8"))["countries"] if stats_path.exists() else {}
    area = {iso: (team[iso]["eez_km2"] if iso in team and team[iso].get("eez_km2") else a) for iso, a in km2.items()}
    result = pr.country_pressure(hours, area, args.year)
    levels = pd.Series([c["pressure_level"] for c in result["countries"].values()]).value_counts().to_dict()

    total_fish = float(sample["fishing_hours"].sum())
    in_eez = float(sample["fishing_hours"].to_numpy()[piece_idx >= 0].sum())
    n_fishing = int((sample["fishing_hours"] > 0).sum())
    high_seas_cells = int((sample["fishing_hours"].to_numpy()[piece_idx < 0] > 0).sum())
    grid = build_grid(sample, args.grid_anchor)
    dup = int(grid.duplicated(["lat", "lon"]).sum())
    if dup:
        problems.append(f"{dup} duplicate grid cells")
    if len(grid) and (grid["lat"].min() < -90 or grid["lat"].max() > 90 or grid["lon"].min() < -180 or grid["lon"].max() > 180):
        problems.append("grid coordinates out of range")
    if (grid["hours"] < 0).any() or grid["hours"].isna().any():
        problems.append("negative or NaN hours in the grid")

    csv_source = {
        "pattern": f"{args.dir.name}/{FILE_PATTERN}", "files": stats["files"],
        "days_present": len({d for d in (file_day(f) for f in files) if d}),
        "date_min": stats["dates"][0] if stats["dates"] else None, "date_max": stats["dates"][-1] if stats["dates"] else None,
        "distinct_dates_in_rows": len(stats["dates"]),
        "columns_read": USECOLS, "hours_column_used": "fishing_hours",
        "rows_read": stats["rows_read"], "rows_used": stats["rows_used"],
        "rows_dropped": {k: stats[k] for k in ("rows_nan_fishing_hours", "rows_negative_fishing_hours", "rows_bad_coordinates")},
        "rows_not_on_0.1_grid": stats["rows_not_on_0.1_grid"], "rows_fishing_gt_hours": stats["rows_fishing_gt_hours"],
        "cells_seen": int(len(cells)), "cells_with_fishing": n_fishing,
        "cells_in_eez": matched, "cells_outside_any_eez": int(len(sample) - matched),
        "cells_in_more_than_one_eez_piece": multi,
        "eez_match_rate_cells": round(matched / len(sample), 4) if len(sample) else None,
        "total_fishing_hours": round(total_fish, 1), "total_hours_all_activity": round(float(sample["hours"].sum()), 1),
        "fishing_hours_in_eez": round(in_eez, 1), "fishing_hours_high_seas_or_outside_eez": round(total_fish - in_eez, 1),
        "high_seas_share_of_fishing_hours": round((total_fish - in_eez) / total_fish, 4) if total_fish else None,
        "grid_anchor": args.grid_anchor, "top_gear": GEAR,
        "mmsi_in_outputs": False,
        "note": ("Per-vessel (MMSI) daily files aggregated to one total per 0.1 degree cell; the mmsi column is not read and "
                 "no MMSI or vessel count is written. There is no gear column, so top_gear is 'unknown'."),
        "dry_run_files": [p.name for p in picked] if args.dry_run else None,
    }

    def report() -> None:
        for k, v in csv_source.items():
            if k not in ("note", "columns_read", "dry_run_files", "pattern"):
                log(f"  {k}: {v}")
        log(f"  countries: {len(result['countries'])}, levels {levels}, thresholds {result['thresholds_per_1000km2']} h/1000 km2")
        top = sorted(result["countries"].items(), key=lambda x: -x[1]["fishing_hours"])[:5]
        log("  top 5 by hours: " + ", ".join(f"{k} {v['fishing_hours']:,.0f} h" for k, v in top))
        for iso in ("FJI", "AUS", "ESP", "CHN", "USA"):
            c = result["countries"].get(iso)
            log(f"  {iso}: " + (f"{c['fishing_hours']:,.0f} h, {c['fishing_hours_per_1000km2']:.1f} h/1000 km2, {c['pressure_level']}" if c else "none"))
        for w in warns:
            log("  WARNING: " + w)
        for p in problems:
            log("  PROBLEM: " + p)
        mem = peak_memory_mb()
        log(f"  peak memory about {mem:.0f} MB, elapsed {time.time() - t0:.0f}s" if mem else f"  elapsed {time.time() - t0:.0f}s")

    if args.dry_run:
        report()
        log(f"DRY RUN: would write {pr.PRESSURE_PATH}, {pr.PRESSURE_DIR / f'fishing_grid_{args.year}.parquet'} "
            f"({len(grid):,} cells in this sample) and fill pressure in country_stats.json and country_protection.json. "
            "Nothing written. (Sample numbers are for three days, so levels and shares are not final.)")
        return 1 if problems else 0
    report()
    if problems:
        log("not written: fix the problems above")
        return 1

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "year": args.year, "source": pr.CITATION,
        "dataset": f"Global Fishing Watch daily fishing effort by MMSI, 0.1 degree cells ({args.dir.name})",
        "licence": LICENCE, "credit": CREDIT, "build": "scripts/build_pressure_csv.py (CSV files, not the 4Wings API)",
        "method": ("Apparent fishing hours (column fishing_hours) summed per 0.1 degree cell over the year; each cell centre "
                   "assigned to an EEZ polygon, then summed per sovereign (ISO_SOV1, as build_stats.py) per 1,000 km2 of EEZ; "
                   "pressure_level = thirds of that density across countries."),
        "notes": ["Indicative only: AIS covers only vessels that carry and transmit it; small-scale fisheries are "
                  "under-represented and AIS reception varies by region.",
                  "0 hours means no AIS-recorded fishing in GFW's data, not that no fishing happens.",
                  "High seas (cell centres outside any EEZ) are not included in the country totals; their share is in csv_source.",
                  "No gear information: the daily CSVs have no gear column, so the grid's top_gear is 'unknown' and by_gear is 'unknown'.",
                  "A cell is assigned by its centre, so a cell crossing a border counts fully for one EEZ (approximation of at most "
                  "half a 0.1 degree cell along the border)."],
        "csv_source": csv_source,
        "thresholds_per_1000km2": result["thresholds_per_1000km2"],
        "total_hours": round(sum(hours.values()), 1),
        "by_gear": {GEAR: round(sum(hours.values()), 1)},
        "countries": result["countries"],
        "eez": {str(k): v for k, v in per_eez.items()},
    }
    pr.PRESSURE_DIR.mkdir(parents=True, exist_ok=True)
    pr.PRESSURE_PATH.write_text(json.dumps(out, indent=1), encoding="utf-8")
    log(f"wrote {pr.PRESSURE_PATH}")
    grid_path = pr.PRESSURE_DIR / f"fishing_grid_{args.year}.parquet"
    grid.to_parquet(grid_path, index=False)
    log(f"wrote {grid_path}: {len(grid):,} cells")
    for name in ("country_stats.json", "country_protection.json"):
        path = ROOT / "data" / "processed" / name
        if path.exists():
            stats_json = json.loads(path.read_text(encoding="utf-8"))
            n = pr.apply_to_stats(stats_json, out)
            path.write_text(json.dumps(stats_json, indent=1), encoding="utf-8")
            log(f"filled pressure in {name}: {n} of {len(stats_json.get('countries', {}))} countries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
