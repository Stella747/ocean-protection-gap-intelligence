"""Report file formats (spec reports, task 2.1): CSV and the file name.

    to_csv(report) -> bytes        one table, one row per country, UTF-8 with a byte order mark
    file_name(report, ext) -> str  ocean-protection-report-week{N}-{YYYY-MM-DD}.{ext}

The CSV is a single valid table: the metadata and the notice are repeated in columns on
every row instead of a second section. Missing values are empty cells (never 0). Numbers
stay numbers; a text cell that starts with = + - @ tab or carriage return gets a leading
apostrophe so a spreadsheet cannot run it as a formula (Requirement 5.4).
"""
from __future__ import annotations

import csv
import io

BOM = "\ufeff"
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
COLUMNS = (
    "iso3", "name", "data_week", "generated_at", "eez_km2", "protected_km2", "pct_protected",
    "highly_protected_km2", "pct_highly_protected", "important_km2", "important_protected_km2",
    "pct_important_protected", "unprotected_important_km2", "pct_important_unprotected", "pressure_level",
    "rank_pct_protected", "rank_pct_protected_of", "rank_pct_protected_tied",
    "rank_pct_important_protected", "rank_pct_important_protected_of", "rank_pct_important_protected_tied",
    "gap_features", "gap_fully_unprotected", "gap_week", "gap_note", "territory_note", "important_note",
    "missing_fields", "notice",
)
_DIRECT = (
    "iso3", "name", "eez_km2", "protected_km2", "pct_protected", "highly_protected_km2", "pct_highly_protected",
    "important_km2", "important_protected_km2", "pct_important_protected", "unprotected_important_km2",
    "pct_important_unprotected", "pressure_level", "territory_note", "important_note",
)


def safe_cell(value):
    """Numbers and empty values pass through; text is made safe against spreadsheet formulas."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def notice_text(report: dict) -> str:
    n = report["notices"]
    parts = [n["banner"], n["contains"], "Sources: " + ", ".join(s["id"] for s in n["sources"]) + ".",
             "Method, definitions and full citations are in the JSON report."]
    if n.get("imma_note"):
        parts.append(n["imma_note"])
    if n.get("not_recorded"):
        parts.append("Licence or citation not recorded for: " + ", ".join(n["not_recorded"]) + ".")
    return " ".join(parts)


def _row(report: dict, section: dict, notice: str) -> list:
    meta = report["metadata"]
    row = {k: section.get(k) for k in _DIRECT}
    row["data_week"] = meta["data_week"]
    row["generated_at"] = meta["generated_at"]
    for metric in ("pct_protected", "pct_important_protected"):
        r = section["rank"].get(metric) or {}
        row[f"rank_{metric}"] = r.get("rank")
        row[f"rank_{metric}_of"] = r.get("of")
        row[f"rank_{metric}_tied"] = r.get("tied")
    gaps = section["gaps"]
    row["gap_features"] = gaps.get("gap_features") if gaps.get("available") else None
    row["gap_fully_unprotected"] = gaps.get("fully_unprotected") if gaps.get("available") else None
    row["gap_week"] = gaps.get("week") if gaps.get("available") else None
    row["gap_note"] = gaps.get("note") if gaps.get("available") else None
    row["missing_fields"] = ";".join(section["missing"])
    row["notice"] = notice
    return [safe_cell(row.get(c)) for c in COLUMNS]


def to_csv(report: dict) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(COLUMNS)
    notice = notice_text(report)
    for section in report["countries"]:
        writer.writerow(_row(report, section, notice))
    return (BOM + buffer.getvalue()).encode("utf-8")


def file_name(report: dict, ext: str) -> str:
    meta = report["metadata"]
    return f"ocean-protection-report-week{meta['data_week']}-{meta['generated_at'][:10]}.{ext}"
