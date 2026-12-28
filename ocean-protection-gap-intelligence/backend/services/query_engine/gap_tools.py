"""Gap and region Tools (knowledge-and-agent task 1.3).

Gaps are the unprotected parts of important areas, built by scripts/build_gaps.py
into data/processed/gaps/week{N}.parquet (newest week used). They are derived
from IMMA geometry, so every result carries flags.imma_derived = true
(data-licensing.md). `list_regions` reads the newest weekly snapshot and returns
attribute rows only: no geometry leaves these Tools.

Sums over gaps are plain sums of the per-feature values: overlapping important
areas count twice and water outside EEZs is included, so they are NOT a country
gap total. For a country use unprotected_important_km2 from country_summary.
"""
from __future__ import annotations

import pandas as pd

from backend.services.query_engine import data_access as da
from backend.services.query_engine import ontology
from backend.services.query_engine.map_tools import validate_commands
from backend.services.query_engine.registry import ToolError, ToolResult, ToolSpec, register
from backend.services.query_engine.resolve import (
    NOT_BUILT_GAPS, NOT_BUILT_REGIONS, iso3_mask, load_stats, resolve_country,
)
from backend.services.query_engine.stats_tools import OPS, _OP_FUNCS, metric_value

GAP_DATASETS = ontology.datasets_of_region_type("important_area")
ALL_DATASETS = ontology.ids("dataset")
GAP_FIELDS = ontology.metrics(scope="gap")
MAX_LIMIT = 20
GAP_SUM_NOTE = ("Sums count overlapping important areas twice and include water outside EEZs; "
                "they are not a country gap total.")


def _stats_or_empty() -> dict:
    try:
        return load_stats()
    except ToolError:
        return {"countries": {}}


def _gap_frame() -> tuple[pd.DataFrame, int]:
    try:
        week = da.newest_gap_week()
        gdf = da.load_gaps(week)
    except da.DataNotBuilt:
        raise ToolError("not_built", NOT_BUILT_GAPS) from None
    return gdf.drop(columns="geometry"), week


def _gap_source(week: int) -> dict:
    return {"file": f"data/processed/gaps/week{week}.parquet", "week": week, "generated_at": None}


def _scope(df: pd.DataFrame, args: dict) -> tuple[pd.DataFrame, dict]:
    """Apply the optional country and dataset filters; return the rows and what was applied."""
    applied: dict = {}
    if args.get("country") is not None:
        r = resolve_country(args["country"], _stats_or_empty())
        df = df[iso3_mask(df["iso3"], r.iso3)]
        applied["country"] = {"iso3": r.iso3, "name": r.name}
    if args.get("datasets"):
        wanted = [d.upper() for d in args["datasets"]]
        df = df[df["dataset"].str.upper().isin(wanted)]
        applied["datasets"] = wanted
    return df, applied


# ------------------------------------------------------------------ gap_summary

def gap_summary(args: dict) -> ToolResult:
    df, week = _gap_frame()
    df, applied = _scope(df, args)
    by_dataset = {}
    for ds, part in df.groupby("dataset"):
        by_dataset[str(ds)] = {
            "gap_features": int(len(part)),
            "area_km2": round(float(part["area_km2"].sum()), 1),
            "gap_km2": round(float(part["gap_km2"].sum()), 1),
        }
    data = {
        "week": week,
        "filters": applied,
        "gap_features": int(len(df)),
        "fully_unprotected_features": int((df["pct_unprotected"] >= 99.995).sum()),
        "gap_km2_sum": round(float(df["gap_km2"].sum()), 1),
        "by_dataset": by_dataset,
        "note": GAP_SUM_NOTE,
    }
    if "country" in applied:
        entry = _stats_or_empty().get("countries", {}).get(applied["country"]["iso3"])
        if entry is not None:
            data["country_unprotected_important_km2"] = metric_value(entry, "unprotected_important_km2")
    return ToolResult(data, _gap_source(week), {"imma_derived": True})


# ------------------------------------------------------------------ filter_gaps

_GAP_CONDITION = {
    "type": "object",
    "properties": {
        "field": {"type": "string", "enum": GAP_FIELDS},
        "op": {"type": "string", "enum": OPS},
        "value": {"type": "number", "minimum": 0},
    },
    "required": ["field", "op", "value"],
    "additionalProperties": False,
}
_GAP_COLUMNS = ["region_id", "name", "dataset", "iso3", "area_km2", "gap_km2", "pct_unprotected"]


def _rows(df: pd.DataFrame, columns: list[str]) -> list[dict]:
    """Attribute rows as plain Python values; missing values become None."""
    part = df[columns].astype(object)
    return part.where(part.notna(), None).to_dict("records")


def filter_gaps(args: dict) -> ToolResult:
    df, week = _gap_frame()
    df, applied = _scope(df, args)
    conditions = args.get("conditions") or []
    if len(conditions) > 4:
        raise ToolError("invalid_input", "Give at most 4 conditions.")
    for c in conditions:
        if c["field"] == "pct_unprotected" and c["value"] > 100:
            raise ToolError("invalid_input", "pct_unprotected is a percentage from 0 to 100.")
        df = df[_OP_FUNCS[c["op"]](df[c["field"]], c["value"])]
    limit = args.get("limit", 10)
    df = df.sort_values(["gap_km2", "region_id"], ascending=[False, True])
    commands: list[dict] = []
    if "country" in applied:
        commands.append({"action": "selectCountry", "country": applied["country"]["iso3"]})
    types = applied.get("datasets") or []
    commands.append({"action": "setGapMode", "enabled": True, **({"types": types} if types else {})})
    if validate_commands(commands):
        commands = []
    data = {
        "week": week, "filters": applied, "conditions": conditions, "total": int(len(df)),
        "returned": min(limit, int(len(df))), "rows": _rows(df.head(limit), _GAP_COLUMNS),
        "sorted_by": "gap_km2 (largest first)", "offer_commands": commands, "note": GAP_SUM_NOTE,
    }
    return ToolResult(data, _gap_source(week), {"imma_derived": True})


# ----------------------------------------------------------------- list_regions

_REGION_COLUMNS = ["region_id", "name", "dataset", "region_type", "iso3", "area_km2"]
_ORDERS = {"area_desc": ("area_km2", False), "area_asc": ("area_km2", True), "name": ("name", True)}


def list_regions(args: dict) -> ToolResult:
    latest = da.release_weeks()["latest"]
    if latest is None:
        raise ToolError("not_built", NOT_BUILT_REGIONS)
    try:
        table = da.load_release_attributes(latest)  # attributes only: never the whole snapshot (512 MB task)
    except da.DataNotBuilt:
        raise ToolError("not_built", NOT_BUILT_REGIONS) from None
    dataset = args["dataset"].upper()
    df = pd.DataFrame(table[_REGION_COLUMNS])
    loaded = bool((df["dataset"] == dataset).any())
    df = df[df["dataset"] == dataset]
    applied: dict = {"dataset": dataset}
    if args.get("country") is not None:
        r = resolve_country(args["country"], _stats_or_empty())
        df = df[iso3_mask(df["iso3"], r.iso3)]
        applied["country"] = {"iso3": r.iso3, "name": r.name}
    column, ascending = _ORDERS[args.get("order", "area_desc")]
    df = df.sort_values([column, "region_id"], ascending=[ascending, True], na_position="last")
    limit = args.get("limit", 10)
    data = {
        "week": latest, "filters": applied, "dataset_in_latest_snapshot": loaded,
        "total": int(len(df)), "returned": min(limit, int(len(df))),
        "rows": _rows(df.head(limit), _REGION_COLUMNS),
    }
    source = {"file": f"data/processed/releases/week{latest}.parquet", "week": latest, "generated_at": None}
    return ToolResult(data, source, {"imma_derived": dataset == "IMMA"})


# ---------------------------------------------------------------- registration

_COUNTRY = {"type": "string", "minLength": 2, "maxLength": 80, "description": "A country name or 3-letter ISO3 code."}
_GAP_DS = {"type": "array", "items": {"type": "string", "enum": GAP_DATASETS},
           "description": "Important-area datasets to include; omit for all."}

register(ToolSpec(
    "gap_summary",
    "How much of the important areas is unprotected: the number of gap features, how many are fully "
    "unprotected, and per-dataset totals, optionally for one country and some datasets. Newest gap data.",
    {"type": "object", "properties": {"country": _COUNTRY, "datasets": _GAP_DS}, "additionalProperties": False},
    gap_summary,
))
register(ToolSpec(
    "filter_gaps",
    "List the largest gaps (unprotected parts of important areas), optionally for one country and datasets, "
    "with conditions on pct_unprotected (0-100), gap_km2 or area_km2. Offers map commands to show them.",
    {"type": "object",
     "properties": {"country": _COUNTRY, "datasets": _GAP_DS,
                    "conditions": {"type": "array", "items": _GAP_CONDITION},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT}},
     "additionalProperties": False},
    filter_gaps,
))
register(ToolSpec(
    "list_regions",
    "List regions of one dataset in the newest weekly snapshot (name, area, countries), largest first by default.",
    {"type": "object",
     "properties": {"dataset": {"type": "string", "enum": ALL_DATASETS}, "country": _COUNTRY,
                    "order": {"type": "string", "enum": list(_ORDERS)},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT}},
     "required": ["dataset"], "additionalProperties": False},
    list_regions,
))
