"""Tests for the Report CSV writer and file name (spec reports, task 2.1).

Validates: Requirements 5.2, 5.3, 5.4, 5.5, 5.6 of spec reports.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from backend.services.reports import formats
from backend.services.reports.builder import build_report

ROOT = Path(__file__).resolve().parents[2]
STATS_FILE = ROOT / "data" / "processed" / "country_stats.json"
needs_stats = pytest.mark.skipif(not STATS_FILE.is_file(), reason="country_stats.json not built")


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def parse(data: bytes) -> list[dict]:
    text = data.decode("utf-8")
    assert text.startswith("\ufeff")
    return list(csv.DictReader(io.StringIO(text[1:], newline="")))


@needs_stats
def test_columns_bom_line_ends_and_one_row_per_country_in_order():
    report = build_report(["Tonga", "Fiji", "Australia"], gaps=False)
    data = formats.to_csv(report)
    assert data[:3] == b"\xef\xbb\xbf"  # UTF-8 byte order mark
    text = data.decode("utf-8")
    assert "\r\n" in text and "\n" not in text.replace("\r\n", "")
    rows = parse(data)
    assert list(rows[0].keys()) == list(formats.COLUMNS)
    assert [r["iso3"] for r in rows] == ["TON", "FJI", "AUS"]


@needs_stats
def test_csv_figures_equal_the_json_report():
    report = build_report(["FJI", "TON", "NGA"], gaps=False)
    rows = parse(formats.to_csv(report))
    for row, s in zip(rows, report["countries"]):
        for key in ("eez_km2", "protected_km2", "pct_protected", "highly_protected_km2", "pct_highly_protected",
                    "important_km2", "important_protected_km2", "pct_important_protected",
                    "unprotected_important_km2", "pct_important_unprotected"):
            if s[key] is None:
                assert row[key] == "", key
            else:
                assert float(row[key]) == pytest.approx(s[key]), key
        assert row["data_week"] == str(report["metadata"]["data_week"])
        assert row["rank_pct_protected"] == str(s["rank"]["pct_protected"]["rank"])
        assert row["missing_fields"] == ";".join(s["missing"])


@needs_stats
def test_missing_values_are_empty_not_zero():
    # a country with 0.0 km2 of important area (week 3: six, for example Nigeria; week 4: Jordan and Nauru)
    stats = json.loads(STATS_FILE.read_text(encoding="utf-8"))["countries"]
    zeros = [k for k, v in stats.items() if v.get("important_km2") == 0]
    if not zeros:
        pytest.skip("every country has important area in this build")
    row = parse(formats.to_csv(build_report([zeros[0]], gaps=False)))[0]
    assert row["pct_important_protected"] == "" and row["rank_pct_important_protected"] == ""
    # empty while not built, else the level (scripts/build_pressure.py, 30 Nov) - never "0" or "None"
    assert row["pressure_level"] in ("", "low", "medium", "high") and (row["pressure_level"] == "") == (stats[zeros[0]].get("pressure_level") is None)
    assert row["important_km2"] == "0.0"  # a real zero stays zero
    assert "pct_important_protected" in row["missing_fields"] and "does not mean none exist" in row["important_note"]


@needs_stats
def test_every_row_repeats_the_banner_and_notice():
    report = build_report(["FJI", "TON"], gaps=False)
    notices = report["notices"]
    sources = ", ".join(s["id"] for s in notices["sources"])  # week 3: ... EBSA, IMMA; week 4 adds KBA
    rows = parse(formats.to_csv(report))
    for row in rows:
        assert row["notice"].startswith("Indicative findings only.")
        assert "Derived statistics only" in row["notice"] and f"Sources: {sources}." in row["notice"]
        assert "IUCN-IMMA" in row["notice"]
        assert f"not recorded for: {', '.join(notices['not_recorded'])}." in row["notice"]
        assert "EBSA" in notices["not_recorded"]


@needs_stats
def test_gap_columns_empty_when_gaps_not_included():
    row = parse(formats.to_csv(build_report(["FJI"], gaps=False)))[0]
    assert row["gap_features"] == "" and row["gap_fully_unprotected"] == "" and row["gap_week"] == "" and row["gap_note"] == ""


@pytest.mark.parametrize("text", ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\t=x", "\r=x"])
def test_formula_starts_get_an_apostrophe(text):
    assert formats.safe_cell(text) == "'" + text


def test_numbers_and_ordinary_text_are_untouched():
    assert formats.safe_cell(-5.5) == -5.5 and formats.safe_cell(0) == 0 and formats.safe_cell(None) == ""
    assert formats.safe_cell("Fiji") == "Fiji" and formats.safe_cell("a=b") == "a=b" and formats.safe_cell(True) == "true"


@needs_stats
def test_name_starting_with_equals_is_escaped_and_quoting_works():
    report = build_report(["FJI"], gaps=False)
    report["countries"][0]["name"] = '=HYPERLINK("x"), "q"\nline'
    row = parse(formats.to_csv(report))[0]
    assert row["name"] == '\'=HYPERLINK("x"), "q"\nline'


@needs_stats
def test_negative_numbers_keep_their_minus_sign_as_numbers():
    report = build_report(["FJI"], gaps=False)
    report["countries"][0]["eez_km2"] = -12.5
    assert parse(formats.to_csv(report))[0]["eez_km2"] == "-12.5"


@settings(max_examples=60, deadline=None)
@given(st.text(min_size=0, max_size=40))
def test_no_text_cell_starts_with_a_formula_character(text):
    cell = formats.safe_cell(text)
    assert not (isinstance(cell, str) and cell.startswith(formats.FORMULA_STARTS))


@needs_stats
def test_file_name_pattern():
    report = build_report(["FJI"], gaps=False)
    name = formats.file_name(report, "csv")
    week = report["metadata"]["data_week"]
    assert name == f"ocean-protection-report-week{week}-{report['metadata']['generated_at'][:10]}.csv"
    assert formats.file_name(report, "json").endswith(".json")


@needs_stats
def test_same_selection_and_data_give_the_same_bytes_except_generated_at():
    a, b = build_report(["FJI", "TON"], gaps=False), build_report(["FJI", "TON"], gaps=False)
    b["metadata"]["generated_at"] = a["metadata"]["generated_at"]
    assert formats.to_csv(a) == formats.to_csv(b)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


@needs_stats
def test_gap_week_and_note_are_in_the_csv_when_gaps_are_included():
    gaps_file = ROOT / "data" / "processed" / "gaps" / "week3.parquet"
    if not gaps_file.is_file():
        pytest.skip("gap files not present (not in git)")
    report = build_report(["FJI"], gaps=True)
    row = parse(formats.to_csv(report))[0]
    gaps = report["countries"][0]["gaps"]
    assert row["gap_week"] == str(gaps["week"]) and row["gap_features"] == str(gaps["gap_features"])
    assert row["gap_note"] == (gaps["note"] or "")
