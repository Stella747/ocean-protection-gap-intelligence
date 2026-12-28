"""Shared helpers for the Tools: country resolution, stats access, the ISO3 mask.

A Tool takes a country as an ISO3 code or a name. `resolve_country` turns it into
one sovereign ISO3 (plus the territory when the user named one, e.g. "New
Caledonia" gives FRA with territory NCL), or raises a ToolError with candidates:
`ambiguous` for names like "Congo", `not_found` with close matches otherwise.

The chat entity finder is imported inside the function: the chat package will
import the Query_Engine, so a top-level import here would be circular.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from backend.services.query_engine import data_access as da
from backend.services.query_engine.registry import ToolError, ToolResult

STATS_FILE = "data/processed/country_stats.json"
NOT_BUILT_STATS = "Country statistics have not been built yet."
NOT_BUILT_GAPS = "Gap data has not been built yet."
NOT_BUILT_REGIONS = "Region snapshots have not been built yet."


@dataclass(frozen=True)
class Resolved:
    iso3: str  # the sovereign
    name: str
    territory: str | None = None  # territory code when the user named a territory
    territory_name: str | None = None


def load_stats() -> dict:
    """country_stats.json, or a not_built ToolError (fixed text, no path)."""
    try:
        return da.load_country_stats()
    except da.DataNotBuilt:
        raise ToolError("not_built", NOT_BUILT_STATS) from None


def stats_source(stats: dict) -> dict:
    return {"file": STATS_FILE, "week": stats.get("week"), "generated_at": stats.get("generated_at")}


def _candidates(codes: list[str], names: dict[str, str]) -> list[dict]:
    return [{"iso3": c, "name": names.get(c, c)} for c in codes]


def resolve_country(text: object, stats: dict | None = None) -> Resolved:
    """Resolve an ISO3 code or a country name. Raises ToolError, never guesses."""
    from backend.services.chat import entities  # lazy: see module docstring

    if not isinstance(text, str) or not text.strip():
        raise ToolError("invalid_input", "A country name or ISO3 code is required.")
    raw = text.strip()
    stats = stats if stats is not None else load_stats()
    countries = stats.get("countries", {})
    idx = entities.country_index()

    if re.fullmatch(r"[A-Za-z]{3}", raw):
        code = raw.upper()
        if code in countries:
            return Resolved(code, countries[code].get("name") or idx.names.get(code, code))
        if code in idx.territory_of:
            sov = idx.territory_of[code]
            return Resolved(sov, countries.get(sov, {}).get("name") or idx.names.get(sov, sov),
                            code, idx.territory_names.get(code))

    matches = entities.find_countries(raw)
    if matches:
        first = matches[0]
        if first.ambiguous:
            raise ToolError("ambiguous", f"'{raw}' could mean several countries.",
                            _candidates(first.codes, {**idx.names, **{c: v.get("name", c) for c, v in countries.items()}}))
        code = first.codes[0]
        name = countries.get(code, {}).get("name") or idx.names.get(code, code)
        if first.territory:
            return Resolved(code, name, first.territory, idx.territory_names.get(first.territory))
        return Resolved(code, name)

    close = [{"iso3": c, "name": n} for c, n in entities.close_countries(raw)]
    raise ToolError("not_found", f"No country matches '{raw}'.", close)


def resolve_countries(texts: list[str], stats: dict) -> list[Resolved]:
    """Resolve several countries; the first ambiguous or unknown one raises. No duplicates."""
    out: list[Resolved] = []
    for t in texts:
        r = resolve_country(t, stats)
        if any(o.iso3 == r.iso3 for o in out):
            raise ToolError("invalid_input", f"{r.name} is listed twice.")
        out.append(r)
    return out


def iso3_mask(series, code: str):
    """Boolean mask: the semicolon-separated iso3 of a row contains `code` or one of
    its territory codes (iso3=FRA includes NCL, PYF), as GET /regions and /gaps do."""
    code = code.strip().upper()
    wanted = {code} | set(da.territories_by_sovereign().get(code, ()))
    return series.fillna("").map(lambda s: not wanted.isdisjoint(t.strip().upper() for t in s.split(";"))).astype(bool)


def territory_note(r: Resolved) -> str | None:
    if r.territory:
        label = r.territory_name or r.territory
        return f"{label} is a territory of {r.name}; the figures are for {r.name}'s whole EEZ."
    return None


__all__ = [
    "NOT_BUILT_GAPS", "NOT_BUILT_REGIONS", "NOT_BUILT_STATS", "Resolved", "ToolResult", "iso3_mask",
    "load_stats", "resolve_countries", "resolve_country", "stats_source", "territory_note",
]
