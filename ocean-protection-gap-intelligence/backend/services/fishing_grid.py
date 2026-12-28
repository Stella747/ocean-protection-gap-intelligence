"""Fishing-effort cells for the map's pressure layer (GET /layers/fishing).

Source: data/processed/pressure/fishing_grid_{year}.parquet from scripts/build_pressure.py
(Global Fishing Watch AIS apparent fishing effort, 0.1 degree cells, one row per cell with
fishing hours and the main gear). Served at three resolutions so the map stays light:

    zoom <= 3   1 degree cells  (whole world, a few thousand cells)
    zoom 4-5    0.5 degree cells (view only)
    zoom >= 6   0.1 degree cells (view only, the native GFW grid)

Each cell is rated by fishing hours per km2 (cell area shrinks with latitude, so raw
hours would favour the tropics): "medium" above the median cell at that resolution,
"high" in the top 10% (the "pressured areas"); cells below the median are "low" and are
returned only on request. Thresholds are global per resolution, so a cell's level does
not change as the user pans.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from backend.services.pressure import CITATION, PRESSURE_DIR

RESOLUTIONS = (1.0, 0.5, 0.1)
MEDIUM_Q, HIGH_Q = 0.5, 0.9
KM_PER_DEG = 111.32
MAX_CELLS = 20_000  # safety cap per response (the 0.1 degree grid is only served for the view)


class FishingGridUnavailable(RuntimeError):
    """scripts/build_pressure.py has not been run (or its output was not synced)."""


def grid_path() -> Path | None:
    files = sorted(PRESSURE_DIR.glob("fishing_grid_*.parquet"))
    return files[-1] if files else None  # newest year


def resolution_for(zoom: int | None) -> float:
    if zoom is None or zoom <= 3:
        return 1.0
    if zoom <= 5:
        return 0.5
    return 0.1


def _cell_km2(lat_centre: np.ndarray, res: float) -> np.ndarray:
    return (res * KM_PER_DEG) ** 2 * np.clip(np.cos(np.radians(lat_centre)), 0.01, None)


@lru_cache(maxsize=2)
def _base(path: str, mtime: float) -> pd.DataFrame:
    df = pd.read_parquet(path, columns=["lat", "lon", "hours", "top_gear"])
    return df[df["hours"] > 0].reset_index(drop=True)


def _load() -> tuple[pd.DataFrame, int]:
    path = grid_path()
    if path is None:
        raise FishingGridUnavailable("Fishing pressure is not built yet - run scripts/build_pressure.py")
    year = int(path.stem.rsplit("_", 1)[-1])
    return _base(str(path), path.stat().st_mtime), year


@lru_cache(maxsize=6)
def _at(res: float, path: str, mtime: float) -> tuple[pd.DataFrame, tuple[float, float]]:
    """Cells at one resolution (lat/lon = lower-left corner) with density and level."""
    df = _base(path, mtime)
    if res == 0.1:
        # GFW 0.1 degree rows are cell corners already (e.g. lat -19.0 covers -19.0..-18.9).
        cells = pd.DataFrame({"lat": np.round(df["lat"].to_numpy(dtype="float64"), 1),
                              "lon": np.round(df["lon"].to_numpy(dtype="float64"), 1),
                              "hours": df["hours"].to_numpy(dtype="float64"), "gear": df["top_gear"].to_numpy()})
    else:
        lat0 = np.floor(df["lat"].to_numpy(dtype="float64") / res) * res
        lon0 = np.floor(df["lon"].to_numpy(dtype="float64") / res) * res
        tmp = pd.DataFrame({"lat": np.round(lat0, 2), "lon": np.round(lon0, 2), "hours": df["hours"].to_numpy(dtype="float64"),
                            "gear": df["top_gear"].to_numpy()})
        hours = tmp.groupby(["lat", "lon"], sort=False)["hours"].sum()
        # main gear of the coarse cell = the gear with the most hours in it
        gear = (tmp.groupby(["lat", "lon", "gear"], sort=False)["hours"].sum().reset_index()
                .sort_values("hours", ascending=False).drop_duplicates(["lat", "lon"]).set_index(["lat", "lon"])["gear"])
        cells = pd.DataFrame({"hours": hours}).join(gear).reset_index()
    cells["density"] = cells["hours"] / _cell_km2(cells["lat"].to_numpy() + res / 2, res)
    med, high = (float(np.quantile(cells["density"], q)) for q in (MEDIUM_Q, HIGH_Q))
    cells["level"] = np.where(cells["density"] >= high, "high", np.where(cells["density"] >= med, "medium", "low"))
    return cells, (med, high)


def cells(bbox: tuple[float, float, float, float] | None, zoom: int | None, include_low: bool = False) -> dict:
    """Cells in the view (bbox = west, south, east, north; west > east crosses the 180th meridian)."""
    base, year = _load()
    path = grid_path()
    res = resolution_for(zoom)
    df, (med, high) = _at(res, str(path), path.stat().st_mtime)
    sel = df if include_low else df[df["level"] != "low"]
    if bbox is not None:
        w, s, e, n = bbox
        lat_ok = (sel["lat"] + res > s) & (sel["lat"] < n)
        lon_ok = ((sel["lon"] + res > w) & (sel["lon"] < e)) if w <= e else ((sel["lon"] + res > w) | (sel["lon"] < e))
        sel = sel[lat_ok & lon_ok]
    elif res < 1.0:
        raise ValueError("bbox is required above zoom 3")
    total = int(len(sel))
    truncated = total > MAX_CELLS
    if truncated:  # keep the most pressured cells
        sel = sel.nlargest(MAX_CELLS, "density")
    return {
        "year": year,
        "resolution_deg": res,
        "unit": "AIS apparent fishing hours per km2",
        "thresholds": {"medium": round(med, 4), "high": round(high, 4)},
        "levels": {"medium": f"above the median cell at {res:g} degree", "high": f"top {int((1 - HIGH_Q) * 100)}% of cells (pressured areas)"},
        "total": total, "returned": int(len(sel)), "truncated": truncated,
        # compact rows: [west, south, hours, hours per km2, level, main gear]
        "cells": [[float(r.lon), float(r.lat), round(float(r.hours), 1), round(float(r.density), 4), r.level, r.gear]
                  for r in sel.itertuples(index=False)],
        "source": CITATION,
        "notes": ["Indicative only: AIS covers only vessels that carry and transmit it; small-scale fisheries are "
                  "under-represented and AIS reception varies by region.",
                  "Cells come from national waters (EEZs); the high seas are not included."],
    }


def parse_bbox(raw: str | None) -> tuple[float, float, float, float] | None:
    if raw is None or raw == "":
        return None
    parts = raw.split(",")
    if len(parts) != 4:
        raise ValueError("bbox must be west,south,east,north")
    w, s, e, n = (float(p) for p in parts)
    if not all(math.isfinite(v) for v in (w, s, e, n)) or not (-90 <= s < n <= 90):
        raise ValueError("bbox must be west,south,east,north with south < north")
    # normalise longitudes to -180..180 (Leaflet can report beyond them after panning)
    wrap = lambda x: ((x + 180) % 360) - 180  # noqa: E731
    if e - w >= 360:
        return (-180.0, s, 180.0, n)
    return (wrap(w), s, wrap(e) if wrap(e) != -180 else 180.0, n)
