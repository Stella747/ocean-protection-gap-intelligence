"""Country statistics Tools (knowledge-and-agent task 1.3).

All figures come from data/processed/country_stats.json (built by
scripts/build_stats.py); nothing is computed from geometry here, and every
number a Tool returns is a value from that file or a plain sum, difference or
count of such values. Percentages run 0-100. A country with no important-area
data has null for those figures: null is never turned into zero.

Metric names (shared with the chat entity finder):
  pct_protected, pct_highly_protected, pct_important_protected   from the file
  pct_important_unprotected = 100 - pct_important_protected      derived
  unprotected_important_km2 = important_km2 - important_protected_km2 derived
`flags.imma_derived` is true when a result includes an important-area figure,
because IMMA is one of the important datasets (data-licensing.md).

Exception: `protection_timeline` reads data/processed/timeline.json (scripts/build_timeline.py),
the same method counted by designation year, and returns protected-share figures only.
"""
from __future__ import annotations

from backend.services.query_engine import ontology
from backend.services.query_engine.registry import ToolError, ToolResult, ToolSpec, register
from backend.services.query_engine.resolve import (
    load_stats, resolve_countries, resolve_country, stats_source, territory_note,
)

# Enums come from the ontology (backend/config/ontology.json), the one place the
# project's terms are defined; scripts/check_ontology.py keeps it consistent.
PCT_METRICS = ontology.metrics(scope="country", unit="percent")
RANK_METRICS = PCT_METRICS + ontology.metrics(scope="country", unit="km2")
IMPORTANT_METRICS = ontology.imma_derived_metrics()
OPS = ["<", "<=", ">", ">=", "="]
CATEGORIES = ontology.ids("category")
PRESSURE_NOTE = "Pressure levels are not available until Global Fishing Watch data is loaded (due 5 December 2026)."
MAX_LIMIT = 20

_OP_FUNCS = {
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b, "=": lambda a, b: a == b,
}


def metric_value(entry: dict, metric: str):
    """One metric of a country entry, or None when it is not available."""
    if metric == "pct_important_unprotected":
        p = entry.get("pct_important_protected")
        return None if p is None else round(100 - p, 2)
    if metric == "unprotected_important_km2":
        imp, prot = entry.get("important_km2"), entry.get("important_protected_km2")
        return None if imp is None or prot is None else round(imp - prot, 1)
    return entry.get(metric)


def _flags(metrics) -> dict:
    return {"imma_derived": any(m in IMPORTANT_METRICS for m in metrics)}


def _summary(iso3: str, entry: dict) -> dict:
    out = {
        "iso3": iso3,
        "name": entry.get("name"),
        "eez_km2": entry.get("eez_km2"),
        "protected_km2": entry.get("protected_km2"),
        "pct_protected": entry.get("pct_protected"),
        "highly_protected_km2": entry.get("highly_protected_km2"),
        "pct_highly_protected": entry.get("pct_highly_protected"),
        "important_km2": entry.get("important_km2"),
        "important_protected_km2": entry.get("important_protected_km2"),
        "pct_important_protected": entry.get("pct_important_protected"),
        "pct_important_unprotected": metric_value(entry, "pct_important_unprotected"),
        "unprotected_important_km2": metric_value(entry, "unprotected_important_km2"),
        "pressure_level": entry.get("pressure_level"),
        "datasets": entry.get("datasets") or {},
    }
    if out["pressure_level"] is None:
        out["pressure_note"] = PRESSURE_NOTE
    else:  # filled by scripts/build_pressure.py (Global Fishing Watch, backend/services/pressure.py)
        out["fishing_hours"] = entry.get("fishing_hours")
        out["fishing_hours_per_1000km2"] = entry.get("fishing_hours_per_1000km2")
        out["pressure_year"] = entry.get("pressure_year")
    return out


def _entry(stats: dict, iso3: str) -> dict:
    entry = stats.get("countries", {}).get(iso3)
    if entry is None:
        raise ToolError("not_found", f"No statistics for {iso3}.")
    return entry


# ---------------------------------------------------------------- country_summary

def country_summary(args: dict) -> ToolResult:
    stats = load_stats()
    r = resolve_country(args["country"], stats)
    data = _summary(r.iso3, _entry(stats, r.iso3))
    data["week"] = stats.get("week")
    note = territory_note(r)
    if note:
        data["territory"] = {"iso3": r.territory, "name": r.territory_name}
        data["note"] = note
        ter = _entry(stats, r.iso3).get("territories", {}).get(r.territory)
        if ter:
            data["territory"].update({k: ter.get(k) for k in ("eez_km2", "protected_km2", "pct_protected")})
    return ToolResult(data, stats_source(stats), _flags(IMPORTANT_METRICS))


# ---------------------------------------------------------------- compare_countries

_COMPARE_FIELDS = ["pct_protected", "pct_highly_protected", "pct_important_protected", "unprotected_important_km2"]


def compare_countries(args: dict) -> ToolResult:
    stats = load_stats()
    names = args["countries"]
    if not 2 <= len(names) <= 4:
        raise ToolError("invalid_input", "Give between 2 and 4 countries to compare.")
    resolved = resolve_countries(names, stats)
    rows = []
    for r in resolved:
        entry = _entry(stats, r.iso3)
        row = {"iso3": r.iso3, "name": r.name}
        row.update({m: metric_value(entry, m) for m in _COMPARE_FIELDS})
        rows.append(row)
    differences = []
    for metric in ("pct_protected", "pct_highly_protected", "pct_important_protected"):
        known = [(row[metric], row["iso3"]) for row in rows if row[metric] is not None]
        if len(known) >= 2:
            high, low = max(known), min(known)
            differences.append({
                "metric": metric, "highest": high[1], "lowest": low[1],
                "gap_points": round(high[0] - low[0], 2),
            })
    return ToolResult({"countries": rows, "differences": differences, "week": stats.get("week")},
                      stats_source(stats), _flags(IMPORTANT_METRICS))


# ---------------------------------------------------------------- filter and rank

def _check_conditions(conditions: list) -> None:
    if not 1 <= len(conditions) <= 4:
        raise ToolError("invalid_input", "Give between 1 and 4 conditions.")


def _sorted(rows: list[dict], key: str, descending: bool) -> list[dict]:
    """Sort by `key`, then by iso3, so equal values always come in the same order."""
    rows = sorted(rows, key=lambda r: r["iso3"])
    return sorted(rows, key=lambda r: r[key], reverse=descending)


def filter_countries(args: dict) -> ToolResult:
    stats = load_stats()
    conditions = args["conditions"]
    _check_conditions(conditions)
    limit = args.get("limit", 10)
    sort = args.get("sort") or {}
    first = conditions[0]
    metric = sort.get("metric") or first["field"]
    descending = (sort["order"] == "desc") if sort.get("order") else first["op"] in (">", ">=")
    metrics = list(dict.fromkeys([c["field"] for c in conditions] + [metric]))

    matched, excluded = [], 0
    for iso3, entry in stats.get("countries", {}).items():
        values = {m: metric_value(entry, m) for m in metrics}
        if any(values[c["field"]] is None for c in conditions):
            excluded += 1
            continue
        if all(_OP_FUNCS[c["op"]](values[c["field"]], c["value"]) for c in conditions):
            if values[metric] is None:
                continue
            matched.append({"iso3": iso3, "name": entry.get("name"), **values})
    rows = _sorted(matched, metric, descending)
    return ToolResult(
        {"conditions": conditions, "sorted_by": metric, "order": "desc" if descending else "asc",
         "total": len(rows), "returned": min(limit, len(rows)), "excluded_null": excluded,
         "rows": rows[:limit], "week": stats.get("week")},
        stats_source(stats), _flags(metrics),
    )


def rank_countries(args: dict) -> ToolResult:
    stats = load_stats()
    metric = args["metric"]
    descending = args.get("order", "desc") == "desc"
    limit = args.get("limit", 10)
    known, excluded = [], 0
    for iso3, entry in stats.get("countries", {}).items():
        value = metric_value(entry, metric)
        if value is None:
            excluded += 1
        else:
            known.append({"iso3": iso3, "name": entry.get("name"), "value": value})
    ranked = _sorted(known, "value", descending)[:limit]
    for i, row in enumerate(ranked, start=1):
        row["rank"] = i
    return ToolResult(
        {"metric": metric, "order": "desc" if descending else "asc", "total": len(known),
         "excluded_null": excluded, "rows": ranked, "week": stats.get("week")},
        stats_source(stats), _flags([metric]),
    )


# ---------------------------------------------------------------- category_summary

def category_summary(args: dict) -> ToolResult:
    stats = load_stats()
    category = args["category"]
    countries = stats.get("countries", {}).values()
    base = {"category": category, "week": stats.get("week"), "countries_in_scope": len(stats.get("countries", {})),
            "scope": "Sum over the sovereign countries' exclusive economic zones; the high seas are not included."}
    if category == "pressure":
        rated = [(iso, c) for iso, c in stats.get("countries", {}).items() if c.get("pressure_level")]
        if not rated:
            data = {**base, "available": False, "note": PRESSURE_NOTE}
            return ToolResult(data, stats_source(stats), {"imma_derived": False})
        from backend.services.pressure import CITATION, LEVELS

        counts = {lv: sum(1 for _, c in rated if c["pressure_level"] == lv) for lv in LEVELS}
        top = sorted(rated, key=lambda x: -(x[1].get("fishing_hours_per_1000km2") or 0))[:5]
        data = {**base, "available": True, "countries_rated": len(rated), "by_level": counts,
                "year": rated[0][1].get("pressure_year"),
                "highest_density": [{"iso3": iso, "name": c.get("name"), "pressure_level": c["pressure_level"],
                                     "fishing_hours_per_1000km2": c.get("fishing_hours_per_1000km2")} for iso, c in top],
                "note": ("Fishing pressure: AIS apparent fishing hours per 1,000 km2 of EEZ, split into thirds across "
                         "countries. Indicative: AIS under-represents small-scale fisheries. Source: " + CITATION)}
        return ToolResult(data, stats_source(stats), {"imma_derived": False})
    if category == "already_protected":
        eez = sum(c.get("eez_km2") or 0 for c in countries)
        prot = sum(c.get("protected_km2") or 0 for c in countries)
        high = sum(c.get("highly_protected_km2") or 0 for c in countries)
        data = {**base, "available": True, "total_eez_km2": round(eez, 1), "protected_km2": round(prot, 1),
                "pct_protected": round(100 * prot / eez, 2) if eez else None,
                "highly_protected_km2": round(high, 1),
                "pct_highly_protected": round(100 * high / eez, 2) if eez else None}
        return ToolResult(data, stats_source(stats), {"imma_derived": False})
    with_data = [c for c in countries if c.get("important_km2") is not None and c.get("important_protected_km2") is not None]
    imp = sum(c["important_km2"] for c in with_data)
    ip = sum(c["important_protected_km2"] for c in with_data)
    data = {**base, "available": True, "countries_with_important_areas": len(with_data),
            "important_km2": round(imp, 1), "important_protected_km2": round(ip, 1),
            "unprotected_important_km2": round(imp - ip, 1),
            "pct_important_protected": round(100 * ip / imp, 2) if imp else None}
    return ToolResult(data, stats_source(stats), {"imma_derived": True})


# ---------------------------------------------------------------- country_rank

RANKED_METRICS = ("pct_protected", "pct_important_protected")


def country_rank(args: dict) -> ToolResult:
    """Where one country stands on each ranked share, among the countries that have the figure.

    Rank 1 is the highest share. Equal values share the lowest rank number (1, 1, 3) and
    `tied` counts every country with that value, including this one. A country without
    the figure gets rank, of and tied as null for it, never 0.
    """
    stats = load_stats()
    r = resolve_country(args["country"], stats)
    entry = _entry(stats, r.iso3)
    countries = stats.get("countries", {})
    ranks = {}
    for metric in RANKED_METRICS:
        values = [c.get(metric) for c in countries.values() if c.get(metric) is not None]
        mine = entry.get(metric)
        if mine is None:
            ranks[metric] = {"rank": None, "of": len(values), "tied": None}
            continue
        ranks[metric] = {"rank": 1 + sum(1 for v in values if v > mine), "of": len(values),
                         "tied": sum(1 for v in values if v == mine)}
    data = {"iso3": r.iso3, "name": entry.get("name") or r.name, "week": stats.get("week"), "ranks": ranks,
            "note": "Rank 1 is the highest share; equal shares share a rank. Only sovereign countries with the figure are ranked."}
    return ToolResult(data, stats_source(stats), _flags(RANKED_METRICS))


# ---------------------------------------------------------------- protection_timeline

TIMELINE_NOTE = (
    "Years are designation years, not the years protection began to be enforced. The figures use today's "
    "boundaries filtered by year, not a historical map, and cover national waters only (no high seas)."
)


def protection_timeline(args: dict) -> ToolResult:
    """How the share of national waters that is protected changed over the years (from timeline.json)."""
    from backend.services import timeline_stats as ts

    try:
        data = ts.load_timeline()
    except ts.TimelineNotBuilt:
        raise ToolError("not_built", "The protection timeline has not been built yet.") from None
    country = args.get("country")
    since = args.get("since_year")
    if ts.is_world(country):
        code, name, record = "WORLD", "All national waters (EEZs)", data["world"]
    else:
        r = resolve_country(country)
        record = data["countries"].get(r.iso3)
        if record is None:
            raise ToolError("not_found", f"There are no timeline figures for {r.name}.")
        code, name = r.iso3, r.name
    change = ts.change_since(data, record, since)
    out = {
        "iso3": code, "name": name, "week": data["week"],
        **{k: change[k] for k in ("from_year", "to_year", "from_pct", "to_pct", "from_km2", "to_km2",
                                  "change_points", "undated_km2", "before_first_year")},
        "note": TIMELINE_NOTE,
    }
    source = {"file": ts.FILE_NAME, "week": data["week"], "generated_at": data["generated_at"]}
    return ToolResult(out, source, {"imma_derived": False})


# ---------------------------------------------------------------- registration

_COUNTRY = {"type": "string", "minLength": 2, "maxLength": 80,
            "description": "A country name or a 3-letter ISO3 code, e.g. Fiji or FJI."}
_CONDITION = {
    "type": "object",
    "properties": {
        "field": {"type": "string", "enum": PCT_METRICS},
        "op": {"type": "string", "enum": OPS},
        "value": {"type": "number", "minimum": 0, "maximum": 100, "description": "A percentage from 0 to 100."},
    },
    "required": ["field", "op", "value"],
    "additionalProperties": False,
}

register(ToolSpec(
    "country_summary",
    "Protection figures for one country: share of its EEZ that is protected and highly protected, important "
    "areas and how much of them is unprotected, and the week of the data. Accepts a name or ISO3 code.",
    {"type": "object", "properties": {"country": _COUNTRY}, "required": ["country"], "additionalProperties": False},
    country_summary,
))
register(ToolSpec(
    "protection_timeline",
    "How the share of a country's national waters that is protected changed over the years, from a start year "
    "(default 1950) to the latest. Omit the country for all national waters. Years are designation years, not "
    "enforcement years; sites with no recorded year are reported as an extra area.",
    {"type": "object",
     "properties": {"country": _COUNTRY,
                    "since_year": {"type": "integer", "minimum": 1800, "maximum": 2026,
                                   "description": "Start year, e.g. 2000."}},
     "additionalProperties": False},
    protection_timeline,
))
register(ToolSpec(
    "compare_countries",
    "Compare 2 to 4 countries on protection figures and report the gap in percentage points.",
    {"type": "object",
     "properties": {"countries": {"type": "array", "items": _COUNTRY}},
     "required": ["countries"], "additionalProperties": False},
    compare_countries,
))
register(ToolSpec(
    "filter_countries",
    "Countries that meet 1 to 4 percentage conditions, for example pct_protected below 10. Returns matching "
    "countries (most relevant first), the total, and how many were left out because the figure is missing.",
    {"type": "object",
     "properties": {
         "conditions": {"type": "array", "items": _CONDITION},
         "sort": {"type": "object",
                  "properties": {"metric": {"type": "string", "enum": RANK_METRICS},
                                 "order": {"type": "string", "enum": ["asc", "desc"]}},
                  "required": ["metric", "order"], "additionalProperties": False},
         "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "description": "Rows to return, default 10."},
     },
     "required": ["conditions"], "additionalProperties": False},
    filter_countries,
))
register(ToolSpec(
    "rank_countries",
    "Rank countries by one metric, highest or lowest first (default highest first, 10 rows).",
    {"type": "object",
     "properties": {
         "metric": {"type": "string", "enum": RANK_METRICS},
         "order": {"type": "string", "enum": ["asc", "desc"]},
         "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
     },
     "required": ["metric"], "additionalProperties": False},
    rank_countries,
))
register(ToolSpec(
    "country_rank",
    "Where one country ranks by share protected and by share of its important areas protected, among the "
    "countries that have the figure (rank 1 is the highest; equal shares share a rank).",
    {"type": "object", "properties": {"country": _COUNTRY}, "required": ["country"], "additionalProperties": False},
    country_rank,
))
register(ToolSpec(
    "category_summary",
    "Totals across all countries for one category: already_protected, should_be_protected (important areas) "
    "or pressure (not available until fishing data is loaded).",
    {"type": "object", "properties": {"category": {"type": "string", "enum": CATEGORIES}},
     "required": ["category"], "additionalProperties": False},
    category_summary,
))


# ------------------------------------------------------------------ group_summary (26 Nov)

def group_summary(args: dict) -> ToolResult:
    """Combined figures of 2 to 25 countries (a custom region): the report's totals, so the chat, the
    Compare countries card and the downloaded report give the same numbers (sums of the countries'
    areas, percentages as shares of those sums, never averages)."""
    from backend.services.reports import builder  # noqa: PLC0415 - lazy: the builder calls these tools

    try:
        report = builder.build_report(list(args["countries"]), gaps=False)
    except builder.ReportError as exc:
        raise ToolError(exc.code, exc.message, exc.candidates) from None
    totals = report.get("totals")
    if not totals:
        raise ToolError("invalid_input", "Give at least two different countries.")
    data = {
        "name": args.get("name") or None,
        "countries": [{"iso3": c["iso3"], "name": c["name"]} for c in report["countries"]],
        "totals": totals,
        "week": report["metadata"]["data_week"],
    }
    stats = load_stats()
    return ToolResult(data, stats_source(stats), {"imma_derived": True})


register(ToolSpec(
    "group_summary",
    "Combined protection figures of a group of 2 to 25 countries, for example a custom region: total EEZ area, "
    "share protected, highly protected and share of important areas protected (sums, not averages).",
    {"type": "object",
     "properties": {"countries": {"type": "array", "items": {"type": "string", "minLength": 2, "maxLength": 80}},
                    "name": {"type": "string", "maxLength": 60, "description": "Optional name of the group."}},
     "required": ["countries"], "additionalProperties": False},
    group_summary,
))
