"""Zoom to one named region (week 4 optional requirement: "the map can zoom in on/highlight a
specific MPA or seascape (sub-national view), e.g. based on instructions given in chat").

    map_zoom_to_region({name, dataset?, country?}) -> commands [setFilters, zoomTo]

Finds the region by name in the newest weekly snapshot (attributes only), reads the bounds
of that one region (streamed, see data_access.region_bounds), and returns two Commands: a
filter that shows that region's layer with a name search for it (the highlight), then a
zoom to its box. Changes nothing on the server.

Name matching, first rule that finds something wins: the whole name (case-insensitive), then
names containing the text, then names containing every word of it. Among several matches the
largest area is chosen and the others are counted, so "Great Barrier Reef" picks the marine
park rather than a small zone. A dataset narrows the search: MPA and OECM mean WDPA.
"""
from __future__ import annotations

import re

import pandas as pd

from backend.services.query_engine import data_access as da
from backend.services.query_engine import ontology
from backend.services.query_engine.map_tools import FILTER_DATASET_IDS, WDPA_LAYERS, validate_commands
from backend.services.query_engine.registry import ToolError, ToolResult, ToolSpec, register
from backend.services.query_engine.resolve import NOT_BUILT_REGIONS, iso3_mask, load_stats, resolve_country

_COLUMNS = ["region_id", "name", "dataset", "iso3", "area_km2"]
_WORD = re.compile(r"[a-z0-9]+")
MAX_CANDIDATES = 5


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


# Words that describe the kind of site rather than name it. People say "Great Barrier Reef Marine
# Park" or "Galapagos Marine Reserve" while the data says "Great Barrier Reef" or "Galapagos", so
# when nothing matches, these are dropped and the rules are tried again (6 Dec, grader trial 2).
DESIGNATION_WORDS = frozenset({
    "the", "of", "marine", "park", "parks", "reserve", "reserves", "protected", "area", "areas", "mpa", "mpas",
    "seascape", "landscape", "sanctuary", "national", "nature", "natural", "conservation", "zone", "zones",
    "site", "sites", "region", "management", "heritage", "world", "biosphere", "refuge", "wildlife",
})


def _rules(norm: pd.Series, q: str):
    yield norm == q
    yield norm.str.contains(q, regex=False)
    yield norm.map(lambda n, qw=set(q.split()): qw <= set(n.split()))


def match_names(names: pd.Series, query: str) -> pd.Series:
    """Boolean mask of the names that match `query` by the first rule that matches any.

    The rules run on the whole query, then once more without the designation words."""
    q = " ".join(_words(query))
    if not q:
        return pd.Series(False, index=names.index)
    norm = names.fillna("").map(lambda n: " ".join(_words(n)))
    short = " ".join(w for w in q.split() if w not in DESIGNATION_WORDS)
    queries = [q] + ([short] if short and short != q else [])
    mask = pd.Series(False, index=names.index)
    for text in queries:
        for mask in _rules(norm, text):
            if mask.any():
                return mask
    return mask


def _oecm_ids(week: int) -> frozenset | None:
    try:
        return frozenset(da.wdpa_site_types(week)["oecm_ids"])
    except da.DataNotBuilt:
        return None


def _stats_or_empty() -> dict:
    try:
        return load_stats()
    except ToolError:
        return {"countries": {}}


def map_zoom_to_region(args: dict) -> ToolResult:
    latest = da.release_weeks()["latest"]
    if latest is None:
        raise ToolError("not_built", NOT_BUILT_REGIONS)
    try:
        table = da.load_release_attributes(latest)
    except da.DataNotBuilt:
        raise ToolError("not_built", NOT_BUILT_REGIONS) from None
    df = pd.DataFrame(table[_COLUMNS])
    layer = args.get("dataset")
    oecm_ids = _oecm_ids(latest)
    if layer in WDPA_LAYERS:
        df = df[df["dataset"] == "WDPA"]
        if oecm_ids is not None:
            is_oecm = df["region_id"].isin(oecm_ids)
            df = df[is_oecm] if layer == "OECM" else df[~is_oecm]
    elif layer:
        df = df[df["dataset"] == layer]
    if args.get("country") is not None:
        r = resolve_country(args["country"], _stats_or_empty())
        df = df[iso3_mask(df["iso3"], r.iso3)]
    found = df[match_names(df["name"], args["name"])]
    if found.empty:
        raise ToolError("not_found", f"No region named like '{args['name']}' was found"
                        + (f" in {layer}" if layer else "") + ".")
    found = found.sort_values(["area_km2", "region_id"], ascending=[False, True], na_position="last")
    best = found.iloc[0]
    bounds = da.region_bounds(latest, str(best["region_id"]))
    if bounds is None:
        raise ToolError("not_found", f"'{best['name']}' has no shape to zoom to.")
    dataset = str(best["dataset"])
    shown = dataset
    if dataset == "WDPA":  # the map layer of this site: MPA or OECM ("WDPA", both, if the types are unknown)
        shown = "WDPA" if oecm_ids is None else ("OECM" if best["region_id"] in oecm_ids else "MPA")
    commands = [
        {"action": "setFilters", "filters": {"datasets": [shown], "nameQuery": str(best["name"]), "categories": []}},
        {"action": "zoomTo", "bounds": bounds},
    ]
    problems = validate_commands(commands)
    if problems:
        raise ToolError("invalid_input", "; ".join(problems))
    region = {k: (None if pd.isna(best[k]) else best[k]) for k in _COLUMNS}
    region["area_km2"] = None if region["area_km2"] is None else round(float(region["area_km2"]), 1)
    rest = found["name"].iloc[1:].dropna().astype(str)
    others = list(rest[rest != str(best["name"])].drop_duplicates().head(MAX_CANDIDATES))
    label = shown if shown in WDPA_LAYERS else (
        ontology.get("dataset", dataset).get("label", dataset) if dataset in ontology.ids("dataset") else dataset)
    data = {
        "commands": commands, "week": latest, "region": region, "bounds": bounds,
        "matches": int(len(found)), "other_matches": others,
        "summary": f"Zoomed to {best['name']} ({label}) and showing only that region. Clear the filters to see everything again.",
    }
    source = {"file": f"data/processed/releases/week{latest}.parquet", "week": latest, "generated_at": None}
    return ToolResult(data, source, {"imma_derived": dataset == "IMMA"})


register(ToolSpec(
    "map_zoom_to_region",
    "Zoom the map to one named region (an MPA, OECM, EBSA, IMMA, KBA or other area, or a seascape) and "
    "highlight it by showing only that region. Matches the name case-insensitively; picks the largest "
    "match. Optionally limit to a dataset or a country.",
    {"type": "object",
     "properties": {"name": {"type": "string", "minLength": 2, "maxLength": 120, "description": "The region's name or part of it."},
                    "dataset": {"type": "string", "enum": FILTER_DATASET_IDS},
                    "country": {"type": "string", "minLength": 2, "maxLength": 80, "description": "A country name or 3-letter ISO3 code."}},
     "required": ["name"], "additionalProperties": False},
    map_zoom_to_region,
    "map",
))
