"""
Chosen storage format: **GeoParquet** (one file per source under
data/processed/common/<dataset>.parquet, plus a combined
data/processed/common/all_regions.parquet). Rationale:
- Keeps geometry + CRS natively (unlike CSV/JSON) and loads straight back
  into a GeoDataFrame with `geopandas.read_parquet` - no re-parsing.
- Avoids the shapefile limitations WWF itself flagged for WDPCA distribution
  (10-char field-name limit, 2GB cap, multi-file split).
- Columnar + compressed: far smaller and faster to load than GeoJSON for
  ~307k WDPA polygons, while still being a single portable file (easy to share with
  participants weekly, or drop into an S3 bucket later with zero format change).
- No server/database setup required locally, but trivially portable to
  AWS (S3 + Athena/DuckDB, or loaded into RDS/DynamoDB later) if needed -
  matches "whatever is easiest to do, reuse and share" from the task brief.

Region-type mapping:
- WDPA (WD-PCA, includes WD-OECM sites in the same layer) -> "protected_area"
- EBSA, IMMA (and later KBA, ISRA)                        -> "important_area"
- Pressure layers (e.g. future Global Fishing Watch data)  -> "pressure"
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import geopandas as gpd
else:
    try:
        import geopandas as gpd
    except ImportError:
        gpd = None


# ---------------------------------------------------------------------------
# Enums (plain string constants, not enum.Enum, so they serialize directly to
# JSON/parquet without extra encoding logic).
# ---------------------------------------------------------------------------

class RegionType:
    PROTECTED_AREA: Final = "protected_area"
    IMPORTANT_AREA: Final = "important_area"
    PRESSURE: Final = "pressure"

    ALL: Final = (PROTECTED_AREA, IMPORTANT_AREA, PRESSURE)

    # Not produced by scripts/build_data.py (proposed WDPA sites stay
    # protected_area with STATUS "Proposed" in metadata). Kept so the agents,
    # display copies and country stats can label proposed sites apart; not in ALL.
    PROPOSED_PROTECTED_AREA: Final = "proposed_protected_area"


class Dataset:
    """Source dataset identifiers. Add new entries here as new datasets land
    (KBA, ISRA, GFW are expected later per the WWF briefing)."""

    WDPA: Final = "WDPA"
    EBSA: Final = "EBSA"
    IMMA: Final = "IMMA"
    KBA: Final = "KBA"      # not yet available in data/raw/ - reserved
    ISRA: Final = "ISRA"    # not yet available in data/raw/ - reserved
    GFW: Final = "GFW"      # pressure layer - reserved
    MPATLAS: Final = "MPATLAS"  # MPAtlas (Marine Conservation Institute) MPA zones

    ALL: Final = (WDPA, EBSA, IMMA, KBA, ISRA, GFW, MPATLAS)

    # Map-layer ids for the two WDPA site types (GET /layers/wdpa/site-types).
    # Not stored datasets, so not in ALL; WDPA stays one dataset in the data.
    MPA: Final = "MPA"
    OECM: Final = "OECM"

    # Which region_type each dataset maps to.
    REGION_TYPE: Final = {
        WDPA: RegionType.PROTECTED_AREA,
        EBSA: RegionType.IMPORTANT_AREA,
        IMMA: RegionType.IMPORTANT_AREA,
        KBA: RegionType.IMPORTANT_AREA,
        ISRA: RegionType.IMPORTANT_AREA,
        GFW: RegionType.PRESSURE,
        MPATLAS: RegionType.PROTECTED_AREA,
    }


# ---------------------------------------------------------------------------
# Canonical schema
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ColumnSpec:
    name: str
    dtype: str
    nullable: bool
    description: str


CANONICAL_COLUMNS: Final[tuple[ColumnSpec, ...]] = (
    ColumnSpec(
        "region_id", "string", False,
        "Globally unique ID we assign: f'{dataset}:{source_id}', e.g. "
        "'WDPA:555563556', 'EBSA:NEA_9'. Stable across re-ingestion runs "
        "as long as source_id doesn't change.",
    ),
    ColumnSpec(
        "source_id", "string", True,
        "The dataset's own identifier for the region, verbatim (WDPA: "
        "SITE_ID; EBSA: GLOBAL_ID; IMMA: Code). Null only if a source "
        "genuinely has no unique identifier for a given record.",
    ),
    ColumnSpec("name", "string", True, "Human-readable site/region name."),
    ColumnSpec(
        "region_type", "string", False,
        f"One of {RegionType.ALL} - see Dataset.REGION_TYPE mapping.",
    ),
    ColumnSpec(
        "dataset", "string", False,
        f"Source dataset identifier, one of {Dataset.ALL}.",
    ),
    ColumnSpec(
        "iso3", "string", True,
        "Semicolon-separated ISO3 country codes if the region falls "
        "within one or more countries' jurisdiction (e.g. 'FRA' or "
        "'FRA;GBR'). Null for high-seas/ABNJ regions with no national "
        "jurisdiction (common for EBSA).",
    ),
    ColumnSpec(
        "area_km2", "float64", True,
        "Area in square kilometers. Prefer the source's own reported "
        "area if present and trustworthy; otherwise computed geodesically "
        "(see backend/utils/geo_utils.py - WGS84 ellipsoid, not a flat "
        "projection, so results are comparable across latitudes).",
    ),
    ColumnSpec(
        "geometry", "geometry", False,
        "Shapely Polygon/MultiPolygon (or Point, for WDPA point records), "
        "2D only (X/Y = longitude/latitude), CRS = EPSG:4326. Any Z "
        "(height/elevation) coordinate present in the source must be "
        "dropped, not preserved.",
    ),
    ColumnSpec(
        "metadata", "string", True,
        "JSON-encoded object holding every other source-specific field "
        "not promoted to its own column (e.g. WDPA's IUCN_CAT/DESIG_TYPE/"
        "STATUS/REALM; IMMA's Criteria/Qualifying Sp/Region; EBSA's "
        "Workshop). Use json.dumps(...)/json.loads(...) - see "
        "make_metadata() below. Free-form by design: each source keeps "
        "whatever extra fields are useful for region-detail display "
        "without forcing a shared column for things only one source has.",
    ),
)

CANONICAL_COLUMN_NAMES: Final[tuple[str, ...]] = tuple(c.name for c in CANONICAL_COLUMNS)


def make_region_id(dataset: str, source_id: str | None, fallback_index: int) -> str:
    """Build a stable region_id. Falls back to a positional index if a
    source record genuinely has no usable source_id, so every row still
    gets a unique, deterministic id."""
    key = source_id if source_id not in (None, "") else f"row{fallback_index}"
    return f"{dataset}:{key}"


def make_metadata(fields: dict[str, Any]) -> str:
    """Serialize a dict of source-specific extra fields to the `metadata`
    column's JSON string, dropping keys with None values to keep it compact."""
    clean = {k: v for k, v in fields.items() if v is not None}
    return json.dumps(clean, default=str, ensure_ascii=False)


def validate_common_gdf(gdf: "gpd.GeoDataFrame") -> list[str]:
    """Check a GeoDataFrame against the canonical schema. Returns a list of
    human-readable problems (empty list = valid). Does not raise, so callers
    (loaders, tests, CI) can decide whether a given violation is fatal."""
    problems: list[str] = []

    missing = [c for c in CANONICAL_COLUMN_NAMES if c not in gdf.columns]
    if missing:
        problems.append(f"missing required columns: {missing}")

    if "dataset" in gdf.columns:
        bad = set(gdf["dataset"].dropna().unique()) - set(Dataset.ALL)
        if bad:
            problems.append(f"unknown dataset value(s): {sorted(bad)}")

    if "region_type" in gdf.columns:
        bad = set(gdf["region_type"].dropna().unique()) - set(RegionType.ALL)
        if bad:
            problems.append(f"unknown region_type value(s): {sorted(bad)}")

    if "region_id" in gdf.columns and gdf["region_id"].duplicated().any():
        dupes = gdf.loc[gdf["region_id"].duplicated(), "region_id"].unique().tolist()
        problems.append(f"duplicate region_id value(s): {dupes[:10]}{' ...' if len(dupes) > 10 else ''}")

    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        problems.append(f"unexpected CRS {gdf.crs!r}, expected EPSG:4326")

    if "geometry" in gdf.columns and gdf.geometry.has_z.any():
        problems.append("geometry has Z coordinates - must be flattened to 2D")

    return problems
