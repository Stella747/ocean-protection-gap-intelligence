"""Per-source loaders that transform each raw dataset (WDPA, EBSA, IMMA) into
the canonical schema defined in backend/core/schema.py

Each `load_*()` function returns a GeoDataFrame with exactly the columns in
`CANONICAL_COLUMN_NAMES`, EPSG:4326, 2D-only geometry. `load_all()` combines
them. Column names below were confirmed against the real files in
`data/raw/`.

Area handling : WDPA and IMMA already report an area in
their source data (`REP_AREA`, `Area Sqkm`), so we use that directly. EBSA
reports no area at all, so `area_km2` is computed geodesically here via
backend/utils/geo_utils.compute_area_km2() (WGS84 ellipsoid, accounts for
Earth's curvature .
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import shapely
from shapely.geometry import shape

from backend.core.schema import CANONICAL_COLUMN_NAMES, Dataset, make_metadata, make_region_id
from backend.utils.geo_utils import compute_area_km2

RAW_DIR = Path("data/raw")

def find_wdpa_gdb(raw_dir: Path = RAW_DIR) -> Path:
    """Locate the WDPA geodatabase. The organizers' original layout was
    data/raw/WPDA/database.gdb; if that is absent, use the release geodatabase
    (WDPA_WDOECM_<date>_Public_marine.gdb) found anywhere under data/raw/."""
    legacy = raw_dir / "WPDA" / "database.gdb"
    if legacy.exists():
        return legacy
    matches = sorted(raw_dir.rglob("WDPA_WDOECM_*.gdb"))
    return matches[-1] if matches else legacy


def find_wdpa_layers(gdb_path: Path) -> tuple[str, str]:
    """Return (polygon_layer, point_layer). WDPA layer names encode the
    release date and scope (e.g. WDPA_WDOECM_poly_Nov2026_marine) and change on
    every drop, so they are discovered from the geodatabase, not hardcoded."""
    names = [str(name) for name, _ in pyogrio.list_layers(str(gdb_path))]
    poly = next((n for n in names if "_poly_" in n), None)
    point = next((n for n in names if "_point_" in n), None)
    if poly is None or point is None:
        raise ValueError(f"No WDPA polygon/point layers in {gdb_path}; found {names}")
    return poly, point

# Only the fields we actually promote to `metadata` - confirmed against the
# real layer schema via `pyogrio.read_info(...)['fields']`.
#
# NOTE: SITE_ID is a *site-level* identifier shared by every disjoint polygon
# part of the same protected area (e.g. a park split into several parcels),
# so it is NOT unique per row. SITE_PID is the per-parcel/point identifier
# and IS unique across poly+point combined, so that's what we use as
# `source_id`/`region_id`. SITE_ID is still promoted to metadata since it's
# useful for grouping multi-part sites later. (Exact row/uniqueness counts
# depend on which WDPA release is in data/raw/ - was ~307k polygons/~7.6k
# points for the Jun2026 full-global drop, now ~17.2k/~485 for the Sep2026
# marine-only drop.)
WDPA_COLUMNS = [
    "SITE_ID", "SITE_PID", "SITE_TYPE", "NAME", "ISO3", "STATUS", "STATUS_YR", "DESIG",
    "DESIG_TYPE", "IUCN_CAT", "REALM", "GOV_TYPE", "OWN_TYPE", "MANG_AUTH",
    "NO_TAKE", "OECM_ASMT", "REP_AREA", "GIS_AREA",
]


def _force_2d(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Strip any Z coordinate (some sources use a sentinel Z like
    -1.798e+308 for 'no data' rather than omitting it outright - either
    way, our schema requires 2D-only geometry)."""
    gdf = gdf.copy()
    gdf["geometry"] = gpd.GeoSeries(shapely.force_2d(gdf.geometry.values), crs=gdf.crs)
    return gdf


def _to_common_crs(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    if gdf.crs is None:
        return gdf.set_crs("EPSG:4326")
    if str(gdf.crs).upper() != "EPSG:4326":
        return gdf.to_crs("EPSG:4326")
    return gdf


def load_wdpa(gdb_path: Path | None = None) -> gpd.GeoDataFrame:
    """Load WDPA (+ WD-OECM, same layers) polygons and points, combined into
    one canonical GeoDataFrame, region_type='protected_area'."""
    gdb_path = Path(gdb_path) if gdb_path else find_wdpa_gdb()
    poly_layer, point_layer = find_wdpa_layers(gdb_path)
    frames = []
    # Metadata fields to promote - not all fields exist on both layers (e.g.
    # the point layer has no GIS_AREA, since that's derived from polygon
    # geometry). Use dict-records + reindex rather than itertuples so a
    # column missing from one layer's schema just becomes null instead of
    # raising an AttributeError.
    metadata_fields = [
        "SITE_ID", "SITE_TYPE", "STATUS", "STATUS_YR", "DESIG", "DESIG_TYPE", "IUCN_CAT", "REALM",
        "GOV_TYPE", "OWN_TYPE", "MANG_AUTH", "NO_TAKE", "OECM_ASMT", "GIS_AREA",
    ]

    for layer in (poly_layer, point_layer):
        df = pyogrio.read_dataframe(str(gdb_path), layer=layer, columns=WDPA_COLUMNS)
        df = _to_common_crs(df)
        df = _force_2d(df)

        metadata_records = df.reindex(columns=metadata_fields).to_dict("records")

        out = gpd.GeoDataFrame(
            {
                "region_id": [
                    make_region_id(Dataset.WDPA, sid, i) for i, sid in enumerate(df["SITE_PID"])
                ],
                "source_id": df["SITE_PID"].astype(str),
                "name": df["NAME"],
                "region_type": Dataset.REGION_TYPE[Dataset.WDPA],
                "dataset": Dataset.WDPA,
                "iso3": df["ISO3"],
                "area_km2": pd.to_numeric(df["REP_AREA"], errors="coerce"),
                "geometry": df.geometry,
                "metadata": [make_metadata(rec) for rec in metadata_records],
            },
            geometry="geometry",
            crs="EPSG:4326",
        )
        frames.append(out)

    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")[
        list(CANONICAL_COLUMN_NAMES)
    ]


def _ebsa_regional_sources(raw_dir: Path) -> list[Path]:
    """Regional EBSA batches, one per CBD workshop region. Prefers unzipped
    folders (data/raw/EBSA/<region>/*.shp, the original layout); otherwise
    reads the regional zips in data/raw/EBSA_Workshop/ in place, as they are
    distributed inside Datasets.zip."""
    ebsa_dir = raw_dir / "EBSA"
    if ebsa_dir.is_dir():
        shapefiles = []
        for subdir in sorted(p for p in ebsa_dir.iterdir() if p.is_dir()):
            found = sorted(subdir.glob("*.shp"))
            if found:
                shapefiles.append(found[0])
        if shapefiles:
            return shapefiles
    return sorted((raw_dir / "EBSA_Workshop").glob("*.zip"))


def load_ebsa(raw_dir: Path = RAW_DIR) -> gpd.GeoDataFrame:
    """Load every EBSA feature: the regional Shapefile batches WWF added
    later (one per CBD workshop region, e.g. `EBSA/Arctic_EBSAs/*.shp`,
    336 features as of 2026-09) plus the original standalone `*.geojson`
    files (1 feature each, 14 of them) - but the standalone files turned
    out to be a strict subset of the North-East Atlantic regional batch
    (confirmed: all 14 standalone GLOBAL_IDs also appear in
    North-East_Atlantic_EBSAs.shp, which has 3 more on top), so they're now
    redundant duplicates rather than additions. To stay correct even if a
    future drop adds a standalone file for a region with no regional batch
    yet, we load regional batches first and only add a standalone feature
    if its GLOBAL_ID hasn't already been seen, so nothing is silently
    dropped, but confirmed duplicates aren't double-counted either. Net
    result: 336 unique features, not 350. Both formats share a compatible
    schema (NAME/EBSA_ID/GLOBAL_ID/Workshop/geometry).
    """
    rows = []
    seen_global_ids = set()
    i = 0

    def _add_feature(source_id, name, ebsa_id, workshop, geometry):
        nonlocal i
        rows.append(
            {
                "region_id": make_region_id(Dataset.EBSA, source_id, i),
                "source_id": source_id,
                "name": name,
                "region_type": Dataset.REGION_TYPE[Dataset.EBSA],
                "dataset": Dataset.EBSA,
                "iso3": None,
                "area_km2": compute_area_km2(geometry),
                "geometry": geometry,
                "metadata": make_metadata({"EBSA_ID": ebsa_id, "Workshop": workshop}),
            }
        )
        i += 1

    ebsa_dir = raw_dir / "EBSA"

    for regional_source in _ebsa_regional_sources(raw_dir):
        regional_gdf = gpd.read_file(regional_source, engine="pyogrio")
        for _, feature_row in regional_gdf.iterrows():
            global_id = feature_row.get("GLOBAL_ID")
            seen_global_ids.add(global_id)
            _add_feature(
                global_id, feature_row.get("NAME"), feature_row.get("EBSA_ID"),
                feature_row.get("Workshop"), feature_row.geometry,
            )

    for f in sorted(ebsa_dir.glob("*.geojson")):
        with open(f, encoding="utf-8") as fh:
            gj = json.load(fh)
        for feature in gj.get("features", []):
            props = feature.get("properties", {})
            global_id = props.get("GLOBAL_ID")
            if global_id in seen_global_ids:
                continue
            _add_feature(
                global_id, props.get("NAME"), props.get("EBSA_ID"),
                props.get("Workshop"), shape(feature["geometry"]),
            )

    gdf = gpd.GeoDataFrame(pd.DataFrame(rows), geometry="geometry", crs="EPSG:4326")
    gdf = _force_2d(gdf)
    return gdf[list(CANONICAL_COLUMN_NAMES)]


def load_imma(path: Path = RAW_DIR / "IMMA" / "iucn-imma.geojson") -> gpd.GeoDataFrame:
    """Load IMMA polygons, region_type='important_area'. Source reports its
    own area ('Area Sqkm') and a comma-separated jurisdiction code list
    (including non-ISO3 tokens like 'ABNJ' for areas beyond national
    jurisdiction) - normalized here to our semicolon-separated convention."""
    df = gpd.read_file(path, engine="pyogrio")
    df = _to_common_crs(df)
    df = _force_2d(df)

    def _normalize_iso3(value: str | None) -> str | None:
        if not value or (isinstance(value, float) and pd.isna(value)):
            return None
        codes = [c.strip() for c in str(value).split(",") if c.strip()]
        return ";".join(codes) if codes else None

    metadata_fields = [
        "Status", "Criteria cat", "Criteria", "Qualifying Sp", "Region",
        "Jurisdiction", "year_classified",
    ]
    metadata_records = df[metadata_fields].to_dict("records")

    out = gpd.GeoDataFrame(
        {
            "region_id": [
                make_region_id(Dataset.IMMA, code, i) for i, code in enumerate(df["Ident Code"])
            ],
            "source_id": df["Ident Code"],
            "name": df["Title"],
            "region_type": Dataset.REGION_TYPE[Dataset.IMMA],
            "dataset": Dataset.IMMA,
            "iso3": df["Jurisdiction Code"].map(_normalize_iso3),
            "area_km2": pd.to_numeric(df["Area Sqkm"], errors="coerce"),
            "geometry": df.geometry,
            "metadata": [make_metadata(rec) for rec in metadata_records],
        },
        geometry="geometry",
        crs="EPSG:4326",
    )
    return out[list(CANONICAL_COLUMN_NAMES)]

def _kba_iso3(value) -> str | None:
    """KBA ISO3 field -> canonical iso3: "MOZ; MWI" -> "MOZ;MWI"; "---", blank
    or missing -> None. Only 3-letter alphabetic codes are kept."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    codes = [c.strip().upper() for c in str(value).split(";")]
    codes = [c for c in codes if len(c) == 3 and c.isalpha()]
    return ";".join(codes) if codes else None


def load_kba(raw_dir: Path = RAW_DIR) -> gpd.GeoDataFrame:
    """Load KBA features into canonical schema (region_type='important_area')."""
    kba_dir = raw_dir / "KBA"
    if not kba_dir.exists():
        return gpd.GeoDataFrame(columns=list(CANONICAL_COLUMN_NAMES), geometry="geometry", crs="EPSG:4326")

    # Prefer polygon files if both points and polygons exist.
    candidates = sorted(kba_dir.rglob("*.gpkg")) + sorted(kba_dir.rglob("*.shp")) + sorted(kba_dir.rglob("*.geojson"))
    if not candidates:
        return gpd.GeoDataFrame(columns=list(CANONICAL_COLUMN_NAMES), geometry="geometry", crs="EPSG:4326")

    # Pick the polygon file: "poly"/"polygon" in the name, or a "_POL" suffix as in
    # the March 2026 release (KBAsGlobal_2026_March_01_POL.shp; its 287 point sites
    # are in a separate "_PNT" file and are not loaded). Else the first file.
    def _is_polygon_file(p: Path) -> bool:
        stem = p.stem.lower()
        return "poly" in stem or stem.endswith("_pol") or "_pol_" in stem

    preferred = next((p for p in candidates if _is_polygon_file(p)), candidates[0])

    df = gpd.read_file(preferred, engine="pyogrio")
    df = _to_common_crs(df)
    df = _force_2d(df)

    # Flexible field mapping across KBA variants.
    id_candidates = ["KBA_ID", "KBAsID", "SitRecID", "SITE_ID", "OBJECTID", "id"]
    name_candidates = ["IntName", "NatName", "KBAName", "SITENAME", "Name", "NAME", "SiteName", "name"]
    area_candidates = ["RepAreaKM2", "SitAreaKM2", "AREA_KM2", "AreaSqKm"]

    def pick_col(cols, options):
        for c in options:
            if c in cols:
                return c
        return None

    id_col = pick_col(df.columns, id_candidates)
    name_col = pick_col(df.columns, name_candidates)
    area_col = pick_col(df.columns, area_candidates)

    source_ids = df[id_col].astype(str) if id_col else pd.Series([None] * len(df))
    names = df[name_col] if name_col else pd.Series([None] * len(df))

    if area_col:
        area_values = pd.to_numeric(df[area_col], errors="coerce")
    else:
        area_values = df.geometry.apply(compute_area_km2)

    metadata_fields = [
        c for c in [
            "RepAreaKM2", "SitAreaKM2", "Trigger", "Country", "Region", "ISO3", "NatName",
            "KbaStatus", "KbaClass", "IbaStatus", "AzeStatus", "LastUpdate", "Source",
        ] if c in df.columns
    ]
    metadata_records = df.reindex(columns=metadata_fields).to_dict("records") if metadata_fields else [{} for _ in range(len(df))]

    out = gpd.GeoDataFrame(
        {
            "region_id": [make_region_id(Dataset.KBA, sid, i) for i, sid in enumerate(source_ids)],
            "source_id": source_ids,
            "name": names,
            "region_type": Dataset.REGION_TYPE[Dataset.KBA],
            "dataset": Dataset.KBA,
            "iso3": df["ISO3"].map(_kba_iso3) if "ISO3" in df.columns else None,
            "area_km2": area_values,
            "geometry": df.geometry,
            "metadata": [make_metadata(rec) for rec in metadata_records],
        },
        geometry="geometry",
        crs="EPSG:4326",
    )
    return out[list(CANONICAL_COLUMN_NAMES)]


# ---------------------------------------------------------------------------
# MPAtlas (Marine Conservation Institute): marine protected area zones.
# Layer names carry no release date, so they are stable across drops.
# ---------------------------------------------------------------------------
MPATLAS_DESIGNATED_LAYER = "MPA_zone_designated_implemented_poly"
MPATLAS_PROPOSED_LAYERS = ("MPA_zone_proposed_poly", "MPA_zone_proposed_point")
MPATLAS_COLUMNS = [
    "zone_id", "site_id", "wdpa_id", "wdpa_pid", "site_name", "designation", "name",
    "country", "sovereign", "zone_area", "zone_area_calc", "status", "pa_type",
    "unprotected_water_column", "formally_recognized", "regulations_in_force",
    "establishment_stage", "proposed_date", "designated_date", "implemented_date",
    "degazetted_date", "protection_mpaguide_level",
]
MPATLAS_METADATA_FIELDS = [
    c for c in MPATLAS_COLUMNS
    if c not in ("zone_id", "site_name", "country", "zone_area", "zone_area_calc")
]


def find_mpatlas_gdb(raw_dir: Path = RAW_DIR) -> Path:
    """Locate the MPAtlas file geodatabase: the folder holding a `gdb` marker
    file, found anywhere under data/raw/."""
    matches = [
        g for g in sorted(raw_dir.rglob("mpatlas*.gdb")) if g.is_dir() and (g / "gdb").exists()
    ]
    return matches[-1] if matches else raw_dir / "mpatlas.gdb"


def load_mpatlas(gdb_path: Path | None = None, include_proposed: bool = False) -> gpd.GeoDataFrame:
    """Load MPAtlas zones, region_type='protected_area'.

    By default only designated/implemented zones are loaded. Proposed zones
    are opt-in: MPAtlas states their boundaries are estimates that must not be
    presented as official, and a proposed site is not yet protected. The
    `protection_mpaguide_level` (full/high/light/minimal/incompatible/unknown),
    `wdpa_pid` link to WDPA and `establishment_stage` are kept in `metadata`.
    """
    gdb_path = Path(gdb_path) if gdb_path else find_mpatlas_gdb()
    layers = [MPATLAS_DESIGNATED_LAYER]
    if include_proposed:
        layers.extend(MPATLAS_PROPOSED_LAYERS)

    def _clean_text(value):
        return value.strip() if isinstance(value, str) and value.strip() else None

    frames = []
    for layer in layers:
        df = pyogrio.read_dataframe(str(gdb_path), layer=layer, columns=MPATLAS_COLUMNS)
        df = _to_common_crs(df)
        df = _force_2d(df)

        meta = df.reindex(columns=MPATLAS_METADATA_FIELDS)
        meta = meta.astype(object).where(meta.notna(), None)  # NaN/NaT -> null, valid JSON
        metadata_records = meta.to_dict("records")

        area = pd.to_numeric(df["zone_area"], errors="coerce").fillna(
            pd.to_numeric(df["zone_area_calc"], errors="coerce")
        )
        # MPAtlas leaves both area fields empty for many zones; fall back to a
        # geodesic area from the geometry (stays null for points).
        missing_area = area.isna()
        if missing_area.any():
            area = area.copy()
            area[missing_area] = df.geometry[missing_area].map(compute_area_km2)
        out = gpd.GeoDataFrame(
            {
                "region_id": [
                    make_region_id(Dataset.MPATLAS, zid, i) for i, zid in enumerate(df["zone_id"])
                ],
                "source_id": df["zone_id"].astype(str),
                "name": df["site_name"].fillna(df["name"]),
                "region_type": Dataset.REGION_TYPE[Dataset.MPATLAS],
                "dataset": Dataset.MPATLAS,
                "iso3": df["country"].map(_clean_text),
                "area_km2": area,
                "geometry": df.geometry,
                "metadata": [make_metadata(rec) for rec in metadata_records],
            },
            geometry="geometry",
            crs="EPSG:4326",
        )
        frames.append(out)

    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")[
        list(CANONICAL_COLUMN_NAMES)
    ]


# ---------------------------------------------------------------------------
# ISRA (IUCN SSC Shark Specialist Group): Important Shark and Ray Areas.
#
# LICENCE: the ISRA User Agreement (Feb 2026) forbids publishing or hosting
# the spatial data, original or modified, on any web map, API or dashboard
# (terms 6 and 11), and forbids passing it to third parties (term 5). So this
# loader is for LOCAL analysis only. It is deliberately NOT part of load_all(),
# and its geometry must never be written to the app's published data, S3 or
# the Docker image. Only aggregate figures (see scripts/build_isra_figures.py)
# may leave the machine, unless written permission is obtained.
# ---------------------------------------------------------------------------
ISRA_BUFFER_NAME = "recommended buffer"

# ISRA jurisdiction name -> ISO3 (explicit, so no extra dependency is needed).
ISRA_JURISDICTION_ISO3: dict[str, str | None] = {
    "Areas Beyond National Jurisdiction": "ABNJ",
    "Antarctica": "ATA",
    "American Samoa": "ASM",
    "Baker Island": "UMI",
    "Howland Island": "UMI",
    "Jarvis Island": "UMI",
    "Johnston Atoll": "UMI",
    "Kingman Reef": "UMI",
    "Palmyra Atoll": "UMI",
    "Wake Island": "UMI",
    "Cabo Verde": "CPV",
    "Chagos Archipelago": "IOT",
    "Chinese Taipei": "TWN",
    "Christmas Island - Australia": "CXR",
    "Cocos (Keeling) Islands - Australia": "CCK",
    "Falkland Islands (Malvinas)": "FLK",
    "French Guiana": "GUF",
    "French Polynesia": "PYF",
    "Gibraltar - United Kingdom": "GIB",
    "Hawaii": "USA",
    "Iran (Islamic Republic of)": "IRN",
    "Joint regime area Japan-Korea": "JPN;KOR",
    "Micronesia (Federated States of)": "FSM",
    "Palestine-Gaza Strip": "PSE",
    "Russian Federation": "RUS",
    "South Georgia and the South Sandwich Islands": "SGS",
    "Sudan (Republic of)": "SDN",
    "Syrian Arab Republic": "SYR",
    "Tanzania (United Republic of)": "TZA",
    "Türkiye": "TUR",
    "United Kingdom of Great Britain and Northern Ireland": "GBR",
    "United States of America": "USA",
    "Venezuela (Bolivarian Republic of)": "VEN",
    "Albania": "ALB",
    "Algeria": "DZA",
    "Argentina": "ARG",
    "Australia": "AUS",
    "Bahrain": "BHR",
    "Bangladesh": "BGD",
    "Belgium": "BEL",
    "Brazil": "BRA",
    "Cambodia": "KHM",
    "Canada": "CAN",
    "Chile": "CHL",
    "Colombia": "COL",
    "Comoros": "COM",
    "Cook Islands": "COK",
    "Costa Rica": "CRI",
    "Croatia": "HRV",
    "Cyprus": "CYP",
    "Denmark": "DNK",
    "Djibouti": "DJI",
    "Ecuador": "ECU",
    "Egypt": "EGY",
    "El Salvador": "SLV",
    "Eritrea": "ERI",
    "Faroe Islands": "FRO",
    "Fiji": "FJI",
    "France": "FRA",
    "Germany": "DEU",
    "Greece": "GRC",
    "Greenland": "GRL",
    "Guam": "GUM",
    "Guatemala": "GTM",
    "Guyana": "GUY",
    "Honduras": "HND",
    "Iceland": "ISL",
    "India": "IND",
    "Indonesia": "IDN",
    "Iraq": "IRQ",
    "Ireland": "IRL",
    "Isle of Man": "IMN",
    "Israel": "ISR",
    "Italy": "ITA",
    "Jamaica": "JAM",
    "Japan": "JPN",
    "Kenya": "KEN",
    "Kiribati": "KIR",
    "Kuwait": "KWT",
    "Libya": "LBY",
    "Madagascar": "MDG",
    "Malaysia": "MYS",
    "Maldives": "MDV",
    "Malta": "MLT",
    "Marshall Islands": "MHL",
    "Mauritius": "MUS",
    "Mexico": "MEX",
    "Montenegro": "MNE",
    "Morocco": "MAR",
    "Mozambique": "MOZ",
    "Myanmar": "MMR",
    "Netherlands": "NLD",
    "New Caledonia": "NCL",
    "New Zealand": "NZL",
    "Nicaragua": "NIC",
    "Niue": "NIU",
    "Northern Mariana Islands": "MNP",
    "Norway": "NOR",
    "Oman": "OMN",
    "Pakistan": "PAK",
    "Palau": "PLW",
    "Panama": "PAN",
    "Papua New Guinea": "PNG",
    "Peru": "PER",
    "Philippines": "PHL",
    "Pitcairn Islands": "PCN",
    "Portugal": "PRT",
    "Qatar": "QAT",
    "Romania": "ROU",
    "Saudi Arabia": "SAU",
    "Seychelles": "SYC",
    "Solomon Islands": "SLB",
    "Somalia": "SOM",
    "South Africa": "ZAF",
    "Spain": "ESP",
    "Sri Lanka": "LKA",
    "Suriname": "SUR",
    "Sweden": "SWE",
    "Thailand": "THA",
    "Tonga": "TON",
    "Tunisia": "TUN",
    "United Arab Emirates": "ARE",
    "Uruguay": "URY",
    "Vanuatu": "VUT",
    "Yemen": "YEM",
}


def _isra_iso3(value) -> str | None:
    """'Antarctica, Areas Beyond National Jurisdiction' -> 'ATA;ABNJ'.
    Names are split on commas; unknown names are dropped, not guessed."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    codes: list[str] = []
    for raw in str(value).split(","):
        name = raw.strip()
        if not name:
            continue
        code = ISRA_JURISDICTION_ISO3.get(name)
        if code is None:
            continue  # unknown name: dropped, never guessed
        for c in code.split(";"):
            if c not in codes:
                codes.append(c)
    return ";".join(codes) if codes else None


ISRA_DIR_ENV = "ISRA_DIR"
ISRA_HOME_DEFAULT = Path.home() / "isra-private" / "ISRA"


def isra_dir(raw_dir: Path | None = None) -> Path:
    """Where the ISRA files are kept. The ISRA User Agreement forbids passing the original files on
    (term 5), so they live OUTSIDE the project folder, which may be zipped, synced or uploaded as a whole:
      1. raw_dir/ISRA when a raw_dir is given (tests);
      2. the folder named by the ISRA_DIR environment variable;
      3. ~/isra-private/ISRA when it exists;
      4. data/raw/ISRA (the old place, still found, but keep it out of the project folder)."""
    if raw_dir is not None:
        return Path(raw_dir) / "ISRA"
    named = os.environ.get(ISRA_DIR_ENV)
    if named:
        return Path(named)
    if ISRA_HOME_DEFAULT.exists():
        return ISRA_HOME_DEFAULT
    return RAW_DIR / "ISRA"


def find_isra_shapefile(raw_dir: Path | None = None) -> Path | None:
    folder = isra_dir(raw_dir)
    matches = sorted(folder.rglob("isra_all.shp")) if folder.exists() else []
    return matches[-1] if matches else None


def load_isra(path: Path | None = None, raw_dir: Path | None = None) -> gpd.GeoDataFrame:
    """Load ISRA areas into the canonical schema (region_type='important_area').

    The file holds each area plus a 'recommended buffer' polygon per area;
    buffers are dropped (they are advice, not areas). Invalid polygons are
    repaired; rows without geometry are dropped. LOCAL USE ONLY, see the
    licence note above.
    """
    path = Path(path) if path else find_isra_shapefile(raw_dir)
    if path is None or not Path(path).exists():
        return gpd.GeoDataFrame(columns=list(CANONICAL_COLUMN_NAMES), geometry="geometry", crs="EPSG:4326")

    df = gpd.read_file(path, engine="pyogrio")
    df = _to_common_crs(df)
    df = _force_2d(df)
    df = df[df["Name"].astype(str).str.strip().str.lower() != ISRA_BUFFER_NAME]
    df = df[df.geometry.notna() & ~df.geometry.is_empty].copy()
    df["geometry"] = df.geometry.map(lambda g: g if g.is_valid else shapely.make_valid(g))
    df = df.reset_index(drop=True)

    metadata_fields = [
        c for c in ["Status", "Region", "Criteria", "Subcriteri", "MinDepth", "MaxDepth", "Order", "URL"]
        if c in df.columns
    ]
    meta = df[metadata_fields].astype(object)
    meta = meta.where(meta.notna(), None)
    metadata_records = meta.to_dict("records")

    out = gpd.GeoDataFrame(
        {
            "region_id": [make_region_id(Dataset.ISRA, c, i) for i, c in enumerate(df["isra_code"])],
            "source_id": df["isra_code"].astype(str),
            "name": df["Name"],
            "region_type": Dataset.REGION_TYPE[Dataset.ISRA],
            "dataset": Dataset.ISRA,
            "iso3": df["Jurisdicti"].map(_isra_iso3),
            "area_km2": df.geometry.map(compute_area_km2),
            "geometry": df.geometry,
            "metadata": [make_metadata(rec) for rec in metadata_records],
        },
        geometry="geometry",
        crs="EPSG:4326",
    )
    return out[list(CANONICAL_COLUMN_NAMES)]


def load_all() -> gpd.GeoDataFrame:
    """Load and combine every available source into one canonical
    GeoDataFrame. KBA landed in data/raw/ as of 2026-09. ISRA/GFW still not in data/raw/ at all."""
    frames = [load_wdpa(), load_ebsa(), load_imma(), load_kba()]
    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")
