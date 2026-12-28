"""Cached, simplified geometry for the multi-agent system and /geo-regions.

Moved out of backend/api/routes/regions.py during the merge with the team's
/regions (which reads the release snapshot lazily and needs none of this).

- display(week, level): the release at one display detail level
  (data/processed/display/week{N}_{level}.parquet from scripts/build_display.py,
  built in memory from the release when missing), with its spatial index.
- gaps_display(week, level): unprotected parts of important sites. Reads the
  team's gap file (data/processed/gaps/week{N}.parquet, scripts/build_gaps.py)
  and falls back to the older per-level display copies
  (display/week{N}_gaps_{level}.parquet). Columns are normalised to
  region_id, dataset, name, iso3, site_area_km2, gap_area_km2, pct_protected.

Cache keys include the input files' modification times, so a refreshed
dataset is picked up without restarting the server.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from backend.core.display import DISPLAY_DIR, LEVELS, build_display, display_path
from backend.core.schema import RegionType

log = logging.getLogger(__name__)

RELEASES_DIR = Path("data/processed/releases")
GAPS_DIR = Path("data/processed/gaps")
LEGACY_GAPS_PATH = GAPS_DIR / "week1_gaps.parquet"  # older single-file gap analysis

GAP_COLUMNS = ["region_id", "dataset", "name", "iso3", "site_area_km2", "gap_area_km2", "pct_protected"]


class DisplayDataUnavailable(RuntimeError):
    """A required processed file has not been built yet."""


def stamp(*paths: Path) -> tuple:
    """Modification times of a cache's input files (0.0 when missing)."""
    return tuple(p.stat().st_mtime if p.exists() else 0.0 for p in paths)


def release_path(week: int) -> Path:
    return RELEASES_DIR / f"week{week}.parquet"


def newest_week() -> int:
    """Newest weekly release built (releases/week{N}.parquet), 1 when none."""
    weeks = []
    for p in RELEASES_DIR.glob("week*.parquet"):
        suffix = p.stem[4:]
        if suffix.isdigit():
            weeks.append(int(suffix))
    return max(weeks, default=1)


def _level(level_name: str):
    try:
        return next(lv for lv in LEVELS if lv.name == level_name)
    except StopIteration:
        raise ValueError(f"unknown detail level {level_name!r}") from None


# --- sites at display detail ---------------------------------------------------

def display(week: int, level_name: str) -> gpd.GeoDataFrame:
    path = display_path(week, _level(level_name))
    return _display_cached(week, level_name, stamp(path, release_path(week)))


@lru_cache(maxsize=4)
def _display_cached(week: int, level_name: str, _stamp: tuple) -> gpd.GeoDataFrame:
    level = _level(level_name)
    path = display_path(week, level)
    if path.exists():
        gdf = gpd.read_parquet(path)
    else:
        release = release_path(week)
        if not release.exists():
            raise DisplayDataUnavailable(f"{release} not found - run 'python scripts/build_data.py' first")
        log.warning("%s missing - building in memory; run scripts/build_display.py", path)
        gdf = build_display(gpd.read_parquet(release), level)
    _ = gdf.sindex  # build the spatial index up front
    return gdf


def warm(week: int = 1) -> None:
    """Load every detail level (called in the background at startup)."""
    for level in LEVELS:
        display(week, level.name)


# --- small reads for the deployed app (512 MB task) ------------------------------

def read_rows(path: Path, region_ids, columns: list[str]) -> pd.DataFrame | gpd.GeoDataFrame:
    """Only the given regions (and columns) of a parquet file, read in batches
    so the whole file is never in memory. Returns a GeoDataFrame (EPSG:4326)
    when "geometry" is among the columns."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    import shapely

    wanted = pa.array([str(r) for r in region_ids], type=pa.string())
    cols = ["region_id"] + [c for c in columns if c != "region_id"]
    parts = []
    pf = pq.ParquetFile(path)
    for batch in pf.iter_batches(batch_size=2000, columns=cols):
        sub = batch.filter(pc.is_in(batch.column(0), value_set=wanted))
        if sub.num_rows:
            parts.append(sub.to_pandas())
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=cols)
    if "geometry" in cols:
        df["geometry"] = shapely.from_wkb(df["geometry"].to_numpy()) if len(df) else []
        return gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4326")
    return df


def display_rows(week: int, level_name: str, region_ids) -> gpd.GeoDataFrame:
    path = display_path(week, _level(level_name))
    if not path.exists():
        gdf = display(week, level_name)  # local fallback: builds in memory
        return gdf[gdf["region_id"].isin(set(region_ids))][["region_id", "geometry"]]
    return read_rows(path, region_ids, ["geometry"])


def gap_rows(week: int, level_name: str, region_ids) -> gpd.GeoDataFrame:
    src = gaps_source(week)
    if src == LEGACY_GAPS_PATH:
        gdf = gaps_display(week, level_name)
        return gdf[gdf["region_id"].isin(set(region_ids))][["region_id", "geometry"]]
    return read_rows(src, region_ids, ["geometry"])


def site_attributes(week: int, columns: list[str]) -> pd.DataFrame:
    """Non-geometry columns of every site at display detail (cheap: no shapes)."""
    path = display_path(week, LEVELS[0])
    if path.exists():
        return pd.read_parquet(path, columns=columns)
    return pd.read_parquet(release_path(week), columns=columns)


# Precomputed by scripts/build_agent_data.py, one file per weekly release.
AGENTS_DIR = Path("data/processed/agents")


def overlaps_path(week: int) -> Path:
    return AGENTS_DIR / f"overlaps_week{week}.json"


def site_points_path(week: int) -> Path:
    return AGENTS_DIR / f"site_points_week{week}.parquet"


def mpas_path(week: int) -> Path:
    return AGENTS_DIR / f"protected_areas_week{week}.parquet"


def fishing_path(week: int) -> Path:
    """Per-site fishing pressure (Global Fishing Watch grid), scripts/build_agent_data.py."""
    return AGENTS_DIR / f"fishing_week{week}.parquet"


# --- gaps ----------------------------------------------------------------------

def _team_gap_file(week: int) -> Path | None:
    path = GAPS_DIR / f"week{week}.parquet"
    return path if path.exists() else None


def _from_team_file(path: Path) -> gpd.GeoDataFrame:
    """Team format: area_km2, gap_km2, pct_unprotected; one row per site with a gap."""
    gdf = gpd.read_parquet(path)
    gdf = gdf.rename(columns={"area_km2": "site_area_km2", "gap_km2": "gap_area_km2"})
    gdf["pct_protected"] = (100.0 - gdf["pct_unprotected"].astype(float)).clip(0.0, 100.0)
    return gdf


def _from_legacy_file(path: Path) -> gpd.GeoDataFrame:
    from backend.services.gaps import cap_pct, is_real_gap

    gdf = gpd.read_parquet(path)
    gdf = gdf[is_real_gap(gdf["gap_area_km2"].to_numpy())].copy()  # drop sub-precision leftovers
    gdf["pct_protected"] = cap_pct(gdf["pct_protected"].to_numpy(), gdf["gap_area_km2"].to_numpy())
    return gdf


def gaps_source(week: int = 1) -> Path:
    """The gap file in use: the team's weekly file, else the legacy one."""
    team = _team_gap_file(week)
    if team is not None:
        return team
    if LEGACY_GAPS_PATH.exists():
        return LEGACY_GAPS_PATH
    raise DisplayDataUnavailable(
        f"{GAPS_DIR / f'week{week}.parquet'} not found - run 'python scripts/build_gaps.py' first"
    )


def gaps_display(week: int, level_name: str) -> gpd.GeoDataFrame:
    """Gap geometry (the unprotected parts of important sites)."""
    src = gaps_source(week)
    legacy_display = DISPLAY_DIR / f"week{week}_gaps_{level_name}.parquet"
    return _gaps_cached(week, level_name, str(src), stamp(src, legacy_display))


@lru_cache(maxsize=4)
def _gaps_cached(week: int, level_name: str, src: str, _stamp: tuple) -> gpd.GeoDataFrame:
    path = Path(src)
    if path != LEGACY_GAPS_PATH:
        gdf = _from_team_file(path)  # already simplified for display by the builder
    else:
        legacy_display = DISPLAY_DIR / f"week{week}_gaps_{level_name}.parquet"
        gdf = _from_legacy_file(legacy_display if legacy_display.exists() else path)
    gdf["layer"] = gdf["dataset"]
    gdf["region_type"] = RegionType.IMPORTANT_AREA
    _ = gdf.sindex
    return gdf


def gap_table(week: int = 1) -> pd.DataFrame:
    """Per important site: area, unprotected area and percent protected.

    The team's gap file lists the marine important sites that have a gap
    (KBAs only when at least 1 km2 lies at sea, see backend/config/metrics.json).
    Fully protected sites are not listed by id, and the release can't tell
    them apart from land KBAs, so they are left out rather than guessed:
    the agents rank unprotected habitat, where they would score lowest anyway."""
    src = gaps_source(week)
    return _gap_table_cached(week, str(src), stamp(src, release_path(week)))


@lru_cache(maxsize=2)
def _gap_table_cached(week: int, src: str, _stamp: tuple) -> pd.DataFrame:
    path = Path(src)
    if path == LEGACY_GAPS_PATH:
        cols = ["region_id", "name", "dataset", "iso3", "site_area_km2", "gap_area_km2", "pct_protected"]
        table = pd.read_parquet(path, columns=cols)
    else:
        raw = pd.read_parquet(path, columns=["region_id", "name", "dataset", "iso3", "area_km2",
                                             "gap_km2", "pct_unprotected"])
        table = raw.rename(columns={"area_km2": "site_area_km2", "gap_km2": "gap_area_km2"})
        table["pct_protected"] = (100.0 - table.pop("pct_unprotected").astype(float)).clip(0.0, 100.0)
    table["pct_protected"] = table["pct_protected"].astype(float)
    return table[GAP_COLUMNS]
