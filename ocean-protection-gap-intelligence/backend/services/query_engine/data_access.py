"""The only module of the Query_Engine that reads processed data files.

Moved here from the API routes (spec knowledge-and-agent, task 1.2) so the routes
and the Tools share one cache. It imports nothing from `backend/api` and no web
framework: a missing file raises `DataNotBuilt`, and each route turns that into
the same HTTP 503 it returned before.

Paths are relative to the working directory, like the routes always were (in the
container the app runs from /srv, see backend.md). Reads are cached for the life
of the process: restart after a rebuild. A failed read is never cached.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq
import shapely

PROCESSED_DIR = Path("data/processed")
RELEASES_DIR = PROCESSED_DIR / "releases"
GAPS_DIR = PROCESSED_DIR / "gaps"
EEZ_PATH = PROCESSED_DIR / "eez.parquet"
MANIFEST_PATH = PROCESSED_DIR / "manifest.json"
STATS_PATH = PROCESSED_DIR / "country_stats.json"

HINT_DATA = "run 'python scripts/build_data.py' first"
HINT_GAPS = "run 'python scripts/build_gaps.py' first"
HINT_STATS = "run 'python scripts/build_stats.py' first"


class DataNotBuilt(Exception):
    """A processed file is missing. `str(exc)` is the user-facing message (it names
    the relative path and the build command, as the 503 responses always did)."""


# There is deliberately no loader for a whole weekly snapshot here. The old one (`load_release`,
# cached up to 8 weeks) is what got the deployed 512 MB task killed out of memory on 24 Nov: a whole
# week 4 snapshot takes over 500 MB. Read the attribute columns (below), and for geometry read only
# the rows you need (routes/regions.py `_load_geometries`). A test fails if a request path loads a
# whole snapshot.

RELEASE_ATTRIBUTES = ["region_id", "source_id", "name", "region_type", "dataset", "iso3", "area_km2"]


@lru_cache(maxsize=6)
def load_release_attributes(week: int) -> pd.DataFrame:
    """The attribute columns of a weekly snapshot, without geometry and metadata.

    A few MB even for week 4, where the whole snapshot (`load_release`) takes over 500 MB: the
    deployed task has 512 MB. Anything that needs only names, areas and codes (the chat's
    list_regions) must use this one.
    """
    path = RELEASES_DIR / f"week{week}.parquet"
    if not path.exists():
        raise DataNotBuilt(f"{path} not found - {HINT_DATA}")
    return pd.read_parquet(path, columns=RELEASE_ATTRIBUTES)


def geometry_bounds(geom) -> list[float] | None:
    """[west, south, east, north] of a shape, or None when it is empty.

    A shape that crosses the 180th meridian (its plain box is wider than 180 degrees) is
    measured with western longitudes shifted by +360, so east may be above 180: the box
    then hugs the shape instead of spanning the world. The map accepts such a box.
    """
    if geom is None or geom.is_empty:
        return None
    west, south, east, north = (float(v) for v in shapely.bounds(geom))
    if east - west > 180:
        shifted = shapely.transform(geom, lambda xy: np.column_stack([np.where(xy[:, 0] < 0, xy[:, 0] + 360, xy[:, 0]), xy[:, 1]]))
        w2, s2, e2, n2 = (float(v) for v in shapely.bounds(shifted))
        if e2 - w2 < east - west:
            west, south, east, north = w2, s2, e2, n2
    if not (west < east and south < north):  # a point: give it a small box
        west, east, south, north = west - 0.05, east + 0.05, max(-90.0, south - 0.05), min(90.0, north + 0.05)
    return [round(west, 4), round(south, 4), round(east, 4), round(north, 4)]


SITE_TYPE_VALUES = ("PA", "OECM")


def _site_type(metadata) -> str | None:
    try:
        value = json.loads(metadata).get("SITE_TYPE") if isinstance(metadata, str) else None
    except (ValueError, AttributeError):
        return None
    return value if value in SITE_TYPE_VALUES else None


@lru_cache(maxsize=2)
def _site_types(path: str, mtime_ns: int) -> dict:
    table = pq.read_table(path, columns=["region_id", "metadata"], filters=[("dataset", "=", "WDPA")])
    counts = {value: 0 for value in SITE_TYPE_VALUES}
    oecm: list[str] = []
    unknown = 0
    for region_id, metadata in zip(table.column("region_id").to_pylist(), table.column("metadata").to_pylist()):
        site_type = _site_type(metadata)
        if site_type is None:
            unknown += 1
            continue
        counts[site_type] += 1
        if site_type == "OECM":
            oecm.append(region_id)
    return {"oecm_ids": tuple(sorted(oecm)), "counts": {**counts, "unknown": unknown}}


def wdpa_site_types(week: int) -> dict:
    """{"oecm_ids": tuple of region_ids, "counts": {"PA", "OECM", "unknown"}} for the WDPA rows of a
    weekly snapshot, by SITE_TYPE in metadata. Cached per file version; reads two columns of the
    WDPA rows only (week 4: about 0.3 s and 66 MB extra peak, once)."""
    path = RELEASES_DIR / f"week{week}.parquet"
    try:
        mtime = path.stat().st_mtime_ns
    except FileNotFoundError:
        raise DataNotBuilt(f"{path} not found - {HINT_DATA}") from None
    return _site_types(str(path), mtime)


@lru_cache(maxsize=2)
def _wdpa_years(path: str, mtime_ns: int) -> dict:
    from backend.core.years import usable_year

    table = pq.read_table(path, columns=["region_id", "metadata"], filters=[("dataset", "=", "WDPA")])
    years: dict[str, int] = {}
    without = 0
    for region_id, metadata in zip(table.column("region_id").to_pylist(), table.column("metadata").to_pylist()):
        try:
            year = usable_year(json.loads(metadata).get("STATUS_YR")) if metadata else None
        except (ValueError, AttributeError):
            year = None
        if year is None:
            without += 1
        else:
            years[region_id] = year
    return {"years": years, "counts": {"with_year": len(years), "without_year": without}}


def wdpa_years(week: int) -> dict:
    """{"years": {region_id: designation year}, "counts": {"with_year", "without_year"}} for the WDPA rows of
    a weekly snapshot (STATUS_YR in metadata; 0 or missing means not recorded and is left out of "years").
    The same two columns as wdpa_site_types, cached per file version. Lets a layer file built before the
    years were added still be filtered by year."""
    path = RELEASES_DIR / f"week{week}.parquet"
    try:
        mtime = path.stat().st_mtime_ns
    except FileNotFoundError:
        raise DataNotBuilt(f"{path} not found - {HINT_DATA}") from None
    return _wdpa_years(str(path), mtime)


def region_bounds(week: int, region_id: str) -> list[float] | None:
    """Bounds of one region of a weekly snapshot, or None when it is not there or has no shape.

    Reads the snapshot in batches of 1,000 rows and turns only the wanted row into a shape,
    like GET /regions does, so the whole snapshot is never in memory (512 MB task).
    """
    path = RELEASES_DIR / f"week{week}.parquet"
    if not path.exists():
        raise DataNotBuilt(f"{path} not found - {HINT_DATA}")
    pf = pq.ParquetFile(path)
    for batch in pf.iter_batches(batch_size=1000, columns=["region_id", "geometry"]):
        sub = batch.filter(pc.equal(batch.column(0), region_id))
        if sub.num_rows:
            return geometry_bounds(shapely.from_wkb(sub.column(1)[0].as_py()))
    return None


@lru_cache(maxsize=1)
def territories_by_sovereign() -> dict[str, frozenset[str]]:
    """{sovereign ISO3: territory ISO3 codes} from eez.parquet (ISO_TER1 -> ISO_SOV1).

    Reads only the two code columns (no geometry). Returns an empty map if the
    file is missing or unreadable (no expansion, no error).
    """
    try:
        df = pd.read_parquet(EEZ_PATH, columns=["ISO_SOV1", "ISO_TER1"])
    except Exception:
        return {}
    out: dict[str, set[str]] = {}
    for sov, ter in zip(df["ISO_SOV1"], df["ISO_TER1"]):
        if not isinstance(sov, str) or not isinstance(ter, str):
            continue
        sov, ter = sov.strip().upper(), ter.strip().upper()
        if len(sov) == 3 and len(ter) == 3 and ter != sov:
            out.setdefault(sov, set()).add(ter)
    return {k: frozenset(v) for k, v in out.items()}


def release_weeks() -> dict:
    """The body of GET /releases: weeks (1-6) whose snapshot file exists, plus the newest.

    The files are the truth; manifest.json only supplies "datasets" per week
    (null when the manifest is missing, invalid or lacks that week). Read on every
    call so a rebuild shows without a restart. No snapshots is a valid answer:
    {"weeks": [], "latest": None}.
    """
    try:
        manifest_weeks = json.loads(MANIFEST_PATH.read_text(encoding="utf-8")).get("weeks", {})
        if not isinstance(manifest_weeks, dict):
            manifest_weeks = {}
    except Exception:
        manifest_weeks = {}

    weeks = []
    for n in range(1, 7):
        if not (RELEASES_DIR / f"week{n}.parquet").is_file():
            continue
        entry = manifest_weeks.get(str(n))
        datasets = entry.get("datasets") if isinstance(entry, dict) else None
        weeks.append({"week": n, "datasets": datasets if isinstance(datasets, list) else None})
    return {"weeks": weeks, "latest": weeks[-1]["week"] if weeks else None}


@lru_cache(maxsize=8)
def load_gaps(week: int) -> gpd.GeoDataFrame:
    """Weekly gap file (data/processed/gaps/week{N}.parquet)."""
    path = GAPS_DIR / f"week{week}.parquet"
    if not path.exists():
        raise DataNotBuilt(f"{path} not found - {HINT_GAPS}")
    return gpd.read_parquet(path)


def newest_gap_week() -> int:
    """Highest week 1-6 with a gap file."""
    for n in range(6, 0, -1):
        if (GAPS_DIR / f"week{n}.parquet").is_file():
            return n
    raise DataNotBuilt(f"no gap files in {GAPS_DIR} - {HINT_GAPS}")


@lru_cache(maxsize=2)
def load_well_protected(week: int) -> gpd.GeoDataFrame:
    """Well protected important areas of a week (data/processed/gaps/well_protected_week{N}.parquet,
    written by scripts/build_gaps.py next to the gap file). IMMA-derived for IMMA rows."""
    path = GAPS_DIR / f"well_protected_week{week}.parquet"
    if not path.exists():
        raise DataNotBuilt(f"{path} not found - {HINT_GAPS}")
    return gpd.read_parquet(path)


def newest_well_protected_week() -> int:
    for n in range(6, 0, -1):
        if (GAPS_DIR / f"well_protected_week{n}.parquet").is_file():
            return n
    raise DataNotBuilt(f"no well_protected files in {GAPS_DIR} - {HINT_GAPS}")


@lru_cache(maxsize=1)
def load_country_stats() -> dict:
    """data/processed/country_stats.json as built by scripts/build_stats.py."""
    if not STATS_PATH.exists():
        raise DataNotBuilt(f"{STATS_PATH} not found - {HINT_STATS}")
    return json.loads(STATS_PATH.read_text(encoding="utf-8"))
