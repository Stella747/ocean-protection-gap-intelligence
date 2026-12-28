"""Map Tools (knowledge-and-agent task 1.4): return map Commands, never touch the map.

Each Tool returns `data.commands`, a list of Commands in the format of
docs/contracts.md section 5, executed by the frontend with
window.executeMapCommand. `validate_commands` mirrors the rules of
frontend/js/commands.js so a Command that would fail in the browser is
rejected here, before it is sent. If commands.js changes, change both (a test
reads the JavaScript and checks the action list and the main rules).

Country inputs accept a name or an ISO3 code and are resolved to the sovereign's
ISO3, the code the map commands use. Nothing here reads the data except the
country lookup and, for a named territory ("zoom to New Caledonia"), the box of
that territory's EEZ from data/processed/eez.parquet (territory_bounds).
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

from backend.services.query_engine import ontology
from backend.services.query_engine.registry import ToolError, ToolResult, ToolSpec, register
from backend.services.query_engine.resolve import load_stats, resolve_country

ACTIONS = ("selectCountry", "setFilters", "showLayers", "zoomTo", "setGapMode", "zoomBy", "panBy")
DIRECTIONS = ("north", "south", "east", "west")
DATASET_IDS = ontology.ids("dataset")
# Map layer ids that are not datasets: the WDPA layer is shown as MPA (site type PA) and OECM
# (docs/contracts.md section 4). The browser also accepts "WDPA" and turns it into both.
WDPA_LAYERS = ["MPA", "OECM"]
FILTER_DATASET_IDS = DATASET_IDS + WDPA_LAYERS
CATEGORY_VALUES = ontology.ids("region_type")
FILTER_KEYS = ("datasets", "categories", "country", "nameQuery", "gapsMode", "gapTypes", "countries", "regionName")
MAX_REGION_COUNTRIES = 25  # the report endpoint's limit, used for the combined figures
_ISO3 = re.compile(r"^[A-Za-z]{3}$")


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _string_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def validate_command(cmd) -> list[str]:
    """Problems with one Command (empty list when the browser would accept it)."""
    if not isinstance(cmd, dict):
        return ["command must be an object"]
    action = cmd.get("action")
    if action not in ACTIONS:
        return [f"unknown action {action!r}"]
    if action == "selectCountry":
        c = cmd.get("country")
        if c is not None and not (isinstance(c, str) and _ISO3.match(c.strip())) and c != "":
            return ["selectCountry: country must be a 3-letter ISO3 code or null"]
    elif action == "zoomTo":
        b = cmd.get("bounds")
        if b is not None:
            ok = isinstance(b, list) and len(b) == 4 and all(_is_number(v) for v in b)
            if not (ok and b[0] < b[2] and b[1] < b[3] and b[1] >= -90 and b[3] <= 90):
                return ["zoomTo: bounds must be [west, south, east, north] with west < east, south < north, latitudes within -90..90"]
        else:
            c = cmd.get("country")
            if not (isinstance(c, str) and _ISO3.match(c.strip())):
                return ["zoomTo: needs bounds or a country ISO3 code"]
    elif action == "zoomBy":
        d = cmd.get("delta")
        if isinstance(d, bool) or not isinstance(d, int) or d == 0 or abs(d) > 3:
            return ["zoomBy: delta must be a whole number from -3 to 3, not 0"]
    elif action == "panBy":
        d = cmd.get("direction")
        if not (isinstance(d, str) and d.strip().lower() in DIRECTIONS):
            return ["panBy: direction must be north, south, east or west"]
    elif action == "setGapMode":
        if not isinstance(cmd.get("enabled"), bool):
            return ["setGapMode: enabled must be true or false"]
        if "types" in cmd and not _string_list(cmd["types"]):
            return ["setGapMode: types must be an array of strings"]
    elif action == "showLayers":
        if not _string_list(cmd.get("datasets")):
            return ["showLayers: datasets must be an array of strings"]
    elif action == "setFilters":
        f = cmd.get("filters")
        if not isinstance(f, dict):
            return ["setFilters: filters must be an object"]
        valid = 0
        for key, value in f.items():
            if key in ("datasets", "categories", "gapTypes"):
                valid += _string_list(value)
            elif key == "countries":
                ok = _string_list(value) and len(value) <= MAX_REGION_COUNTRIES and all(_ISO3.match(str(v).strip()) for v in value)
                if not ok:
                    return [f"setFilters: countries must be up to {MAX_REGION_COUNTRIES} ISO3 codes"]
                valid += 1
            elif key == "regionName":
                if not (isinstance(value, str) and len(value) <= 60):
                    return ["setFilters: regionName must be a text of at most 60 characters"]
                valid += 1
            elif key == "country":
                valid += value is None or (isinstance(value, str) and (value == "" or bool(_ISO3.match(value.strip()))))
            elif key == "nameQuery":
                valid += isinstance(value, str)
            elif key == "gapsMode":
                valid += isinstance(value, bool)
        if not valid:
            return ["setFilters: no valid filters"]
        bad = [k for k in f if k not in FILTER_KEYS]
        if bad:
            return [f"setFilters: unknown filter key {bad[0]!r}"]
    return []


def validate_commands(commands) -> list[str]:
    if not isinstance(commands, list):
        return ["commands must be an array"]
    out: list[str] = []
    for i, cmd in enumerate(commands):
        out.extend(f"commands[{i}] {p}" for p in validate_command(cmd))
    return out


def _result(commands: list[dict], extra: dict | None = None) -> ToolResult:
    problems = validate_commands(commands)
    if problems:  # never send a Command the browser would reject
        raise ToolError("invalid_input", "; ".join(problems))
    return ToolResult({"commands": commands, **(extra or {})}, None, {"imma_derived": False})


def _country_code(value) -> tuple[str, str]:
    r = resolve_country(value, _stats_or_none())
    return r.iso3, r.name


def _territory_of(value) -> tuple[str, str] | None:
    """(territory ISO3, territory name) when the input names a territory ("New Caledonia", "NCL"), else None."""
    try:
        r = resolve_country(value, _stats_or_none())
    except ToolError:
        return None
    return (r.territory, r.territory_name or r.territory) if r.territory else None


def _stats_or_none():
    try:
        return load_stats()
    except ToolError:
        return {"countries": {}}  # names still resolve through the EEZ file


EEZ_PATH = Path("data/processed/eez.parquet")


@lru_cache(maxsize=2)
def _territory_boxes(path: str, mtime: float) -> dict[str, list[float]]:
    """{territory ISO3: [west, south, east, north]} for every EEZ piece whose territory differs from
    its sovereign. Boxes across the 180th meridian hug the shape (east may exceed 180)."""
    import geopandas as gpd

    return territory_boxes_from(gpd.read_parquet(path, columns=["ISO_SOV1", "ISO_TER1", "geometry"]))


def territory_boxes_from(eez) -> dict[str, list[float]]:
    """The work of _territory_boxes on a GeoDataFrame with ISO_SOV1, ISO_TER1 and geometry (pure)."""
    import shapely

    from backend.services.query_engine.data_access import geometry_bounds

    eez = eez[eez["ISO_TER1"].notna() & (eez["ISO_TER1"] != eez["ISO_SOV1"])]
    boxes: dict[str, list[float]] = {}
    for code, part in eez.groupby("ISO_TER1"):
        box = geometry_bounds(shapely.union_all(list(part.geometry)))
        if box:
            boxes[str(code)] = box
    return boxes


def territory_bounds(code: str) -> list[float] | None:
    """Box of a territory's EEZ, or None when the EEZ file or the territory is missing."""
    if not EEZ_PATH.exists():
        return None
    try:
        return _territory_boxes(str(EEZ_PATH), EEZ_PATH.stat().st_mtime).get(str(code).upper())
    except Exception:  # noqa: BLE001 - an unreadable file must not break the zoom; the sovereign is used
        return None


# --------------------------------------------------------------------- handlers

def map_select_country(args: dict) -> ToolResult:
    iso3, name = _country_code(args["country"])
    return _result([{"action": "selectCountry", "country": iso3}], {"summary": f"Selected {name}."})


def map_zoom_to(args: dict) -> ToolResult:
    has_country, has_bounds = args.get("country") is not None, args.get("bounds") is not None
    if has_country == has_bounds:
        raise ToolError("invalid_input", "Give either a country or bounds, not both and not neither.")
    if has_country:
        iso3, name = _country_code(args["country"])
        territory = _territory_of(args["country"])
        if territory:
            # "Zoom to New Caledonia": frame the territory's own EEZ and name it (eval 3 Dec: the reply said
            # "Zoomed to France" and the map showed metropolitan France). The statistics stay the sovereign's,
            # so its waters are highlighted too. Fall back to the sovereign when the EEZ file has no shape.
            code, label = territory
            bounds = territory_bounds(code)
            if bounds:
                # Frame the territory first, then highlight the sovereign without moving the map
                # (keepView; commands.js and nationalView.js), so its own fit cannot undo the zoom.
                return _result([{"action": "zoomTo", "bounds": bounds},
                                {"action": "selectCountry", "country": iso3, "keepView": True}],
                               {"summary": f"Zoomed to {label} ({name}) and highlighted it. {label} is a territory "
                                           f"of {name}, so the figures shown are for {name}'s whole EEZ."})
        # Zoom, then select: the page's zoomTo only fits the view, while selecting the country highlights it
        # and its waters (week 2 requirement). Order as the agent used to produce by calling two tools.
        return _result([{"action": "zoomTo", "country": iso3}, {"action": "selectCountry", "country": iso3}],
                       {"summary": f"Zoomed to {name} and highlighted it."})
    return _result([{"action": "zoomTo", "bounds": list(args["bounds"])}], {"summary": "Zoomed to the area."})


def map_zoom_by(args: dict) -> ToolResult:
    delta = args["delta"]
    return _result([{"action": "zoomBy", "delta": delta}], {"summary": f"Zoomed {'in' if delta > 0 else 'out'}."})


def map_pan(args: dict) -> ToolResult:
    d = args["direction"]
    return _result([{"action": "panBy", "direction": d}], {"summary": f"Moved the map {d}."})


def map_set_filters(args: dict) -> ToolResult:
    filters: dict = {}
    if "datasets" in args:
        filters["datasets"] = [d.upper() for d in args["datasets"]]
    if "categories" in args:
        filters["categories"] = list(args["categories"])
    if "name_query" in args:
        filters["nameQuery"] = args["name_query"].strip()
    if "country" in args:
        filters["country"] = _country_code(args["country"])[0] if args["country"] else None
    if not filters:
        raise ToolError("invalid_input", "Give at least one filter to set.")
    return _result([{"action": "setFilters", "filters": filters}], {"summary": "Updated the map filters."})


def map_define_region(args: dict) -> ToolResult:
    """A custom, non-official region: a name for 2 to 25 countries, selected and highlighted together."""
    name = " ".join(args["name"].split())
    if len(args["countries"]) > MAX_REGION_COUNTRIES:
        raise ToolError("invalid_input", f"A region can have at most {MAX_REGION_COUNTRIES} countries.")
    codes, names = [], []
    for value in args["countries"]:
        iso3, label = _country_code(value)  # not_found / ambiguous come back as a ToolError
        if iso3 not in codes:
            codes.append(iso3)
            names.append(label)
    if len(codes) < 2:
        raise ToolError("invalid_input", "A region needs at least two different countries.")
    commands = [{"action": "setFilters", "filters": {"countries": codes, "country": codes[-1], "regionName": name}}]
    return _result(commands, {"name": name, "countries": [{"iso3": c, "name": n} for c, n in zip(codes, names)],
                              "summary": f"Defined {name}: {', '.join(names)}."})


def map_set_gap_mode(args: dict) -> ToolResult:
    cmd: dict = {"action": "setGapMode", "enabled": args["enabled"]}
    if "types" in args:
        cmd["types"] = [t.upper() for t in args["types"]]
    return _result([cmd], {"summary": "Gap mode on." if args["enabled"] else "Gap mode off."})


def map_clear(args: dict) -> ToolResult:
    cleared = {"datasets": [], "categories": [], "country": None, "nameQuery": "", "gapsMode": False, "gapTypes": []}
    return _result([{"action": "setFilters", "filters": cleared}], {"summary": "Cleared all filters and gap mode."})


# ----------------------------------------------------------------- registration

_COUNTRY = {"type": "string", "minLength": 2, "maxLength": 80, "description": "A country name or 3-letter ISO3 code."}
_DATASET = {"type": "string", "enum": DATASET_IDS}
_FILTER_DATASET = {"type": "string", "enum": FILTER_DATASET_IDS,
                   "description": "A dataset id, or MPA (marine protected areas) or OECM (other effective "
                                  "area-based conservation measures): the two parts of WDPA on the map."}


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


register(ToolSpec("map_select_country", "Highlight a country and its EEZ on the map (selects it as the country filter).",
                  _obj({"country": _COUNTRY}, ["country"]), map_select_country, "map"))
register(ToolSpec("map_zoom_to", "Move and zoom the map to a country, or to bounds [west, south, east, north] in degrees.",
                  _obj({"country": _COUNTRY,
                        "bounds": {"type": "array", "items": {"type": "number"}}}), map_zoom_to, "map"))
register(ToolSpec("map_zoom_by", "Zoom the map in (positive) or out (negative) by 1 to 3 levels.",
                  _obj({"delta": {"type": "integer", "minimum": -3, "maximum": 3}}, ["delta"]), map_zoom_by, "map"))
register(ToolSpec("map_pan", "Move the map a third of its size north, south, east or west.",
                  _obj({"direction": {"type": "string", "enum": list(DIRECTIONS)}}, ["direction"]), map_pan, "map"))
register(ToolSpec("map_set_filters", "Set map filters: datasets to show, categories, a country, or a name search.",
                  _obj({"datasets": {"type": "array", "items": _FILTER_DATASET},
                        "categories": {"type": "array", "items": {"type": "string", "enum": CATEGORY_VALUES}},
                        "country": {"type": "string", "maxLength": 80},
                        "name_query": {"type": "string", "maxLength": 100}}), map_set_filters, "map"))
register(ToolSpec("map_set_gap_mode", "Turn the gaps layer (unprotected parts of important areas) on or off.",
                  _obj({"enabled": {"type": "boolean"},
                        "types": {"type": "array", "items": _DATASET}}, ["enabled"]), map_set_gap_mode, "map"))
register(ToolSpec("map_clear", "Clear every filter and turn gap mode off.", _obj({}), map_clear, "map"))
register(ToolSpec("map_define_region",
                  "Define a custom, non-official region as a named group of 2 to 25 countries (their EEZs), for "
                  "example 'the Pacific region covers Fiji, Papua New Guinea and the Solomon Islands'. The map "
                  "highlights them together and shows their combined figures.",
                  _obj({"name": {"type": "string", "minLength": 2, "maxLength": 60, "description": "The region's name."},
                        "countries": {"type": "array", "items": _COUNTRY}}, ["name", "countries"]),
                  map_define_region, "map"))
