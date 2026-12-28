"""Report builder (spec reports, task 1.3).

    build_report(countries, gaps=True) -> dict

Every figure comes from a Query_Engine Tool (country_summary, country_rank,
gap_summary), so a Report agrees with GET /stats/country/{iso3} and the chat. The
only numbers computed here are the Set_Totals: sums of the Country_Sections and the
shares of those sums. Nothing is written to disk and no geometry or source record
is read: a Report holds derived statistics only (Requirement 9).

Expected failures raise ReportError(code, message, candidates); the route turns
them into 422 or 503. Messages are fixed sentences (no path, no exception text).
"""
from __future__ import annotations

from datetime import datetime, timezone

from backend.services.query_engine import call
from backend.services.query_engine.registry import ToolError
from backend.services.query_engine.resolve import load_stats
from backend.services.reports.notices import build_notices

REPORT_VERSION = 1
MAX_COUNTRIES = 25
FIGURE_FIELDS = (
    "eez_km2", "protected_km2", "pct_protected", "highly_protected_km2", "pct_highly_protected",
    "important_km2", "important_protected_km2", "pct_important_protected",
    "unprotected_important_km2", "pct_important_unprotected", "pressure_level",
)
GAPS_NOT_REQUESTED = "Gap figures were not requested."
GAPS_NOT_BUILT = "Gap figures are not available yet."
NO_IMPORTANT_NOTE = ("No important areas are recorded for this country in the datasets loaded so far, so the share of important "
                     "areas protected is not defined. This does not mean none exist: more datasets arrive in later weeks.")


class ReportError(Exception):
    """An expected failure. `code` is one of not_built, invalid_input, not_found, ambiguous."""

    def __init__(self, code: str, message: str, candidates: list | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.candidates = candidates


def _clean(countries) -> list[str]:
    if not isinstance(countries, (list, tuple)):
        raise ReportError("invalid_input", f"Give between 1 and {MAX_COUNTRIES} countries.")
    names = [c.strip() for c in countries if isinstance(c, str) and c.strip()]
    if not 1 <= len(names) <= MAX_COUNTRIES:
        raise ReportError("invalid_input", f"Give between 1 and {MAX_COUNTRIES} countries.")
    return names


def _tool(name: str, args: dict) -> dict:
    """Run a Tool and return its envelope; map the errors a Report must report."""
    env = call(name, args)
    if env["ok"]:
        return env
    err = env["error"] or {}
    code = err.get("code")
    if code in ("not_built", "invalid_input", "not_found", "ambiguous"):
        raise ReportError(code, err.get("message", "The request could not be answered."), err.get("candidates"))
    raise ReportError("internal", "The report could not be built.")


def _section(summary: dict, ranks: dict, gaps: dict) -> dict:
    section = {"iso3": summary["iso3"], "name": summary["name"]}
    for field in FIGURE_FIELDS:
        section[field] = summary.get(field)
    section.update({
        "dataset_region_counts": dict(summary.get("datasets") or {}),
        "rank": ranks,
        "gaps": gaps,
        "territory_note": summary.get("note"),
        "important_note": NO_IMPORTANT_NOTE if summary.get("important_km2") == 0 else None,
    })
    section["missing"] = [f for f in FIGURE_FIELDS if section[f] is None]
    return section


def gap_week_note(gap_week, stats_week) -> str | None:
    """A note when the gap figures come from a different week than the statistics."""
    if gap_week is None or stats_week is None or gap_week == stats_week:
        return None
    return (f"The gap figures come from the week {gap_week} gap build; the statistics are week {stats_week}. "
            "Gaps are rebuilt separately, so the two can differ in the datasets they cover.")


def _gaps_for(iso3: str, requested: bool, gaps_built: list, stats_week=None) -> dict:
    """Gap counts for one country. `gaps_built` is a one-item list shared by all countries (False after not_built).

    `week` is the week of the gap file the counts come from (null when there are no gap figures).
    """
    if not requested:
        return {"included": False, "available": False, "week": None, "note": GAPS_NOT_REQUESTED}
    if not gaps_built[0]:
        return {"included": True, "available": False, "week": None, "note": GAPS_NOT_BUILT}
    env = call("gap_summary", {"country": iso3})
    if not env["ok"]:
        if (env["error"] or {}).get("code") == "not_built":
            gaps_built[0] = False
        return {"included": True, "available": False, "week": None, "note": GAPS_NOT_BUILT}
    d = env["data"]
    return {
        "included": True, "available": True, "week": d.get("week"), "gap_features": d["gap_features"],
        "fully_unprotected": d["fully_unprotected_features"],
        "by_dataset": {k: {"gap_features": v["gap_features"]} for k, v in d["by_dataset"].items()},
        "note": gap_week_note(d.get("week"), stats_week),
    }


def _share(num: float, den: float):
    return round(100 * num / den, 2) if den else None


def _totals(sections: list[dict]) -> dict | None:
    """Set_Totals: sums of the sections and the shares of those sums (never averages of shares)."""
    if len(sections) < 2:
        return None

    def usable(*fields):
        have = [s for s in sections if all(s[f] is not None for f in fields)]
        left = [s["iso3"] for s in sections if s not in have]
        return have, left

    eez, left_eez = usable("eez_km2")
    prot, left_prot = usable("eez_km2", "protected_km2")
    high, left_high = usable("eez_km2", "highly_protected_km2")
    imp, left_imp = usable("important_km2", "important_protected_km2")

    def total(rows, field):
        return round(sum(r[field] for r in rows), 1)

    prot_eez, high_eez = total(prot, "eez_km2"), total(high, "eez_km2")
    imp_km2, imp_prot = total(imp, "important_km2"), total(imp, "important_protected_km2")
    return {
        "countries": len(sections),
        "eez_km2": total(eez, "eez_km2"),
        "protected_km2": total(prot, "protected_km2"),
        "pct_protected": _share(total(prot, "protected_km2"), prot_eez),
        "highly_protected_km2": total(high, "highly_protected_km2"),
        "pct_highly_protected": _share(total(high, "highly_protected_km2"), high_eez),
        "important_km2": imp_km2,
        "important_protected_km2": imp_prot,
        "pct_important_protected": _share(imp_prot, imp_km2),
        "unprotected_important_km2": round(imp_km2 - imp_prot, 1),
        "pct_important_unprotected": _share(imp_km2 - imp_prot, imp_km2),
        "left_out": {"eez": left_eez, "protected": left_prot, "highly_protected": left_high, "important": left_imp},
        "no_important_area": [s["iso3"] for s in sections if s["important_km2"] == 0],
    }


def build_report(countries, gaps: bool = True) -> dict:
    names = _clean(countries)
    try:
        stats = load_stats()
    except ToolError as exc:
        raise ReportError(exc.code, exc.message) from None

    sections: list[dict] = []
    seen: set[str] = set()
    gaps_built = [True]
    source: dict = {}
    for text in names:
        env = _tool("country_summary", {"country": text})
        summary = env["data"]
        source = env["source"] or source
        if summary["iso3"] in seen:
            continue
        seen.add(summary["iso3"])
        ranks = _tool("country_rank", {"country": summary["iso3"]})["data"]["ranks"]
        sections.append(_section(summary, ranks, _gaps_for(summary["iso3"], gaps, gaps_built, stats.get("week"))))

    notices = build_notices(stats, important=True, gaps=gaps)
    return {
        "metadata": {
            "report_version": REPORT_VERSION,
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "data_week": stats.get("week"),
            "statistics_built_at": source.get("generated_at") or stats.get("generated_at"),
            "selection": [s["iso3"] for s in sections],
            "contains": notices["contains"],
        },
        "countries": sections,
        "totals": _totals(sections),
        "notices": notices,
    }
