"""Notices that travel with every Report (spec reports, task 1.2).

    build_notices(stats, important=True, gaps=True) -> dict

The banner message is the standing banner of docs/contracts.md section 1 and
frontend/index.html (a test keeps the three equal). Method notes and the
highly-protected definition are read from country_stats.json; sources, licences
and citations from backend/config/sources.json through backend.services.sources.
The EEZ boundaries are not in sources.json, so their citation and licence are
constants here (a test keeps them equal to frontend/js/citations.js).

Only the sources behind the Report's figures are listed. A source whose licence or
citation is not recorded is named in `not_recorded` instead of being skipped.
"""
from __future__ import annotations

from backend.services import sources as sources_service

BANNER = ("Indicative findings only. An area with no protection status may still be ecologically important, "
          "and nothing on this map is a recommendation to protect an area.")
CONTAINS = "Derived statistics only: no geometry and no source records."
PRESSURE_NOTE = "Pressure levels are not available until Global Fishing Watch data is loaded (due 5 December 2026)."


def _pressure_note(stats: dict) -> str:
    """How pressure_level was set, once scripts/build_pressure.py has filled it; else the
    'not available' sentence."""
    years = {c.get("pressure_year") for c in (stats.get("countries") or {}).values() if c.get("pressure_level")}
    if not years:
        return PRESSURE_NOTE
    from backend.services.pressure import CITATION

    return (f"Pressure level: Global Fishing Watch AIS apparent fishing hours per 1,000 km2 of EEZ in "
            f"{', '.join(str(y) for y in sorted(y for y in years if y))}, split into thirds across countries "
            "(low / medium / high). Indicative only: AIS under-represents small-scale fisheries. Source: " + CITATION)
GAP_NOTE = ("Gap counts and sums count overlapping important areas twice and include water outside EEZs; "
            "they are not a country gap total.")
HIGHLY_PROTECTED_FALLBACK = "Highly protected follows the definition in the statistics configuration; it is not stated in this file."
IMMA_NOTE = "Important-area and gap figures are derived in part from IUCN-IMMA data (non-commercial use only; cite the source)."

EEZ = {
    "id": "EEZ",
    "label": "Exclusive Economic Zone boundaries",
    "licence": "CC-BY 4.0",
    "citation": ("Flanders Marine Institute (2024). The intersect of the Exclusive Economic Zones and IHO sea areas, "
                 "version 5. https://doi.org/10.14284/699"),
}


def _source_ids(stats: dict, important: bool) -> list[str]:
    """Source ids behind the figures: EEZ, protected datasets, and released important datasets."""
    config = stats.get("config") or {}
    ids = ["EEZ"]
    ids += [d for d in (config.get("protected") or {}).get("datasets", ["WDPA", "MPATLAS"])]
    if important:
        week = stats.get("week") or 0
        schedule = {row.id: row for row in sources_service.load_schedule()}
        for ds in (config.get("important") or {}).get("datasets", ["EBSA", "IMMA"]):
            row = schedule.get(ds)
            if row is None or (row.release_week is not None and row.release_week <= week):
                ids.append(ds)
    return list(dict.fromkeys(ids))


def _highly_protected(stats: dict) -> str:
    cfg = (stats.get("config") or {}).get("highly_protected") or {}
    levels = cfg.get("levels")
    if not levels:
        return HIGHLY_PROTECTED_FALLBACK
    text = (f"Highly protected means {cfg.get('source_dataset', 'MPAtlas')} zones at the protection levels "
            f"{', '.join(levels)} ({cfg.get('level_field', 'protection level')}).")
    if "Proposed" in str(cfg.get("notes", "")):
        text += " This is a proposed definition that has not been confirmed with the organisers."
    return text


def build_notices(stats: dict, important: bool = True, gaps: bool = True) -> dict:
    schedule = {row.id: row for row in sources_service.load_schedule()}
    listed, not_recorded = [], []
    for sid in _source_ids(stats, important):
        if sid == "EEZ":
            row = EEZ
            licence, citation, label = row["licence"], row["citation"], row["label"]
        else:
            r = schedule.get(sid)
            licence, citation, label = (r.licence, r.citation, r.label) if r else (None, None, sid)
        listed.append({"id": sid, "label": label, "licence": licence, "citation": citation})
        if not licence or not citation:
            not_recorded.append(sid)
    imma = any(s["id"] == "IMMA" for s in listed) and (important or gaps)
    return {
        "banner": BANNER,
        "contains": CONTAINS,
        "method": list(stats.get("notes") or []),
        "highly_protected_definition": _highly_protected(stats),
        "pressure": _pressure_note(stats),
        "gap_note": GAP_NOTE if gaps else None,
        "sources": listed,
        "imma_derived": imma,
        "imma_note": IMMA_NOTE if imma else None,
        "not_recorded": not_recorded,
    }
