"""Tests for the Report builder (spec reports, task 1.3).

Validates: Requirements 1.1, 1.5, 2.1-2.7, 3.1-3.3, 4.1, 9.1-9.3 of spec reports.
Tests that need data files skip when the files are absent.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from unittest import mock

import pytest

from backend.api.routes import country_stats as stats_route
from backend.services.query_engine import data_access as da
from backend.services.reports import builder
from backend.services.reports.builder import ReportError, build_report

ROOT = Path(__file__).resolve().parents[2]
STATS_FILE = ROOT / "data" / "processed" / "country_stats.json"
GAPS_FILE = ROOT / "data" / "processed" / "gaps" / "week3.parquet"
needs_stats = pytest.mark.skipif(not STATS_FILE.is_file(), reason="country_stats.json not built")
needs_gaps = pytest.mark.skipif(not GAPS_FILE.is_file(), reason="gap files not present (not in git)")

SECTION_KEYS = {
    "iso3", "name", *builder.FIGURE_FIELDS, "dataset_region_counts", "rank", "gaps", "territory_note", "important_note", "missing",
}
TOP_KEYS = {"metadata", "countries", "totals", "notices"}
META_KEYS = {"report_version", "generated_at", "data_week", "statistics_built_at", "selection", "contains"}


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def stats() -> dict:
    return json.loads(STATS_FILE.read_text(encoding="utf-8"))


@needs_stats
@pytest.mark.parametrize("iso3", ["FJI", "AUS", "FRA"])
def test_figures_equal_the_stats_route(iso3):
    route = stats_route.get_country_stats(iso3)
    section = build_report([iso3], gaps=False)["countries"][0]
    for key in ("eez_km2", "protected_km2", "pct_protected", "highly_protected_km2", "pct_highly_protected",
                "important_km2", "important_protected_km2", "pct_important_protected", "pressure_level"):
        assert section[key] == route[key], key
    assert section["dataset_region_counts"] == route["datasets"]
    assert section["unprotected_important_km2"] == pytest.approx(route["important_km2"] - route["important_protected_km2"], abs=0.1)
    assert section["pct_important_unprotected"] == pytest.approx(100 - route["pct_important_protected"], abs=0.01)


@needs_stats
def test_unprotected_important_area_equals_the_stats_file_difference():
    # Week 3 gave Fiji 327,244 and Australia 1,241,231 km2; week 4 (with KBA) gives 345,246 and 1,243,702.
    countries = stats()["countries"]
    for name, iso3 in (("Fiji", "FJI"), ("AUS", "AUS")):
        got = build_report([name], gaps=False)["countries"][0]["unprotected_important_km2"]
        c = countries[iso3]
        assert round(got) == round(c["important_km2"] - c["important_protected_km2"])


@needs_stats
def test_shape_and_metadata():
    r = build_report(["FJI", "TON"], gaps=False)
    assert set(r) == TOP_KEYS and set(r["metadata"]) == META_KEYS
    assert all(set(s) == SECTION_KEYS for s in r["countries"])
    m = r["metadata"]
    assert m["report_version"] == 1 and m["data_week"] == stats()["week"] and m["selection"] == ["FJI", "TON"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", m["generated_at"])
    assert m["statistics_built_at"] == stats()["generated_at"]
    assert r["notices"]["banner"] and r["notices"]["sources"]


@needs_stats
def test_order_is_kept_and_duplicates_are_removed_after_resolving():
    r = build_report(["Tonga", "FJI", "tonga", "TON", "Fiji"], gaps=False)
    assert [s["iso3"] for s in r["countries"]] == ["TON", "FJI"]


def zero_important() -> list[str]:
    """Countries with 0.0 km2 of important area in the loaded datasets (week 3: six, for example
    Nigeria; week 4, with KBA: Jordan and Nauru). Their share is undefined while the area is a real 0."""
    found = [k for k, v in stats()["countries"].items() if v.get("important_km2") == 0]
    if not found:
        pytest.skip("every country has important area in this build")
    return found


@needs_stats
def test_missing_figures_stay_missing_not_zero():
    # The share is undefined (null), the area is a real 0.
    s = build_report([zero_important()[0]], gaps=False)["countries"][0]
    assert s["pct_important_protected"] is None and s["pct_important_unprotected"] is None
    assert s["important_km2"] == 0 and s["unprotected_important_km2"] == 0
    assert "does not mean none exist" in s["important_note"]
    assert build_report(["FJI"], gaps=False)["countries"][0]["important_note"] is None
    assert "pct_important_protected" in s["missing"]
    # pressure_level is missing only while scripts/build_pressure.py has not filled it (30 Nov)
    assert ("pressure_level" in s["missing"]) == (s["pressure_level"] is None)
    assert s["rank"]["pct_important_protected"]["rank"] is None
    assert s["pct_protected"] is not None and "pct_protected" not in s["missing"]


@needs_stats
def test_ranks_are_attached_with_ties_counted():
    s = build_report(["FJI"], gaps=False)["countries"][0]
    r = s["rank"]["pct_protected"]
    assert 1 <= r["rank"] <= r["of"] and r["tied"] >= 1


@needs_stats
def test_set_totals_are_sums_and_shares_of_sums():
    r = build_report(["FJI", "TON", "AUS"], gaps=False)
    t, secs = r["totals"], r["countries"]
    assert t["countries"] == 3
    assert t["eez_km2"] == pytest.approx(sum(s["eez_km2"] for s in secs), abs=0.2)
    assert t["protected_km2"] == pytest.approx(sum(s["protected_km2"] for s in secs), abs=0.2)
    assert t["pct_protected"] == pytest.approx(100 * t["protected_km2"] / t["eez_km2"], abs=0.01)
    assert t["unprotected_important_km2"] == pytest.approx(t["important_km2"] - t["important_protected_km2"], abs=0.2)
    assert t["left_out"] == {"eez": [], "protected": [], "highly_protected": [], "important": []} and t["no_important_area"] == []


@needs_stats
def test_totals_name_the_countries_with_no_important_area():
    zeros = zero_important()[:2]
    r = build_report(["FJI", *zeros], gaps=False)
    t = r["totals"]
    assert t["no_important_area"] == zeros and t["left_out"]["important"] == []
    fiji = r["countries"][0]
    assert t["important_km2"] == pytest.approx(fiji["important_km2"], abs=0.1)
    assert abs(t["pct_important_protected"] - fiji["pct_important_protected"]) < 0.01  # zeros add nothing to either sum
    assert t["pct_protected"] is not None  # the other sums still cover all three


@needs_stats
def test_one_country_has_no_totals():
    assert build_report(["FJI"], gaps=False)["totals"] is None


@needs_stats
def test_territory_name_gives_the_sovereign_and_the_note():
    s = build_report(["New Caledonia"], gaps=False)["countries"][0]
    assert s["iso3"] == "FRA" and "territory of France" in s["territory_note"]


@needs_stats
@needs_gaps
def test_gap_figures_when_requested():
    s = build_report(["AUS"], gaps=True)["countries"][0]["gaps"]
    assert s["included"] and s["available"] and s["gap_features"] >= s["fully_unprotected"] >= 0
    assert all(set(v) == {"gap_features"} for v in s["by_dataset"].values())
    assert s["week"] == da.newest_gap_week()  # the newest gap file (week 3 today)
    off = build_report(["AUS"], gaps=False)["countries"][0]["gaps"]
    assert off["included"] is False and off["available"] is False


@needs_stats
def test_gap_data_not_built_still_gives_the_report():
    with mock.patch.object(da, "newest_gap_week", side_effect=da.DataNotBuilt("missing")):
        r = build_report(["FJI", "TON"], gaps=True)
    assert all(s["gaps"] == {"included": True, "available": False, "week": None, "note": builder.GAPS_NOT_BUILT}
               for s in r["countries"])
    assert r["countries"][0]["pct_protected"] is not None


def test_stats_not_built_raises_not_built():
    with mock.patch.object(da, "load_country_stats", side_effect=da.DataNotBuilt("missing")):
        with pytest.raises(ReportError) as err:
            build_report(["FJI"])
    assert err.value.code == "not_built" and "built" in err.value.message


@needs_stats
def test_bad_selections_raise_with_fixed_sentences():
    for bad in ([], [""], ["   "], None, "FJI", ["FJI"] * 0):
        with pytest.raises(ReportError) as err:
            build_report(bad)
        assert err.value.code == "invalid_input" and "between 1 and 25" in err.value.message
    codes = [i for i in stats()["countries"]][:26]
    with pytest.raises(ReportError):
        build_report(codes)
    assert len(build_report(codes[:25], gaps=False)["countries"]) == 25


@needs_stats
def test_unknown_and_ambiguous_countries():
    with pytest.raises(ReportError) as err:
        build_report(["FJI", "Atlantis"])
    assert err.value.code == "not_found" and "Atlantis" in err.value.message
    with pytest.raises(ReportError) as err:
        build_report(["Congo"])
    assert err.value.code == "ambiguous" and {c["iso3"] for c in err.value.candidates} == {"COD", "COG"}


@needs_stats
def test_country_text_is_never_used_as_a_path_or_expression():
    for text in ("../../etc/passwd", "FJI; DROP TABLE", "__import__('os')", "C:\\Windows\\win.ini"):
        with pytest.raises(ReportError) as err:
            build_report([text])
        assert err.value.code in ("not_found", "invalid_input")
        assert "C:\\Users" not in err.value.message and ".json" not in err.value.message


@needs_stats
def test_licence_guard_only_defined_keys_and_no_source_records():
    r = build_report(["FJI", "TON"], gaps=True)
    def keys(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield k
                yield from keys(v)
        elif isinstance(node, list):
            for v in node:
                yield from keys(v)

    # Keys, not text: the notices say "no geometry" in words.
    assert not {"geometry", "region_id", "source_id", "features", "rows", "metadata_json"} & set(keys(r["countries"]))
    assert not {"geometry", "region_id", "source_id", "features"} & set(keys(r))
    assert set(r) == TOP_KEYS and all(set(s) == SECTION_KEYS for s in r["countries"])
    for s in r["countries"]:
        assert all(isinstance(v, int) for v in s["dataset_region_counts"].values())  # counts, not lists
        assert set(s["gaps"]) <= {"included", "available", "week", "gap_features", "fully_unprotected", "by_dataset", "note"}


@needs_stats
def test_building_a_report_does_not_write_files():
    before = {p: p.stat().st_mtime_ns for p in (ROOT / "data" / "processed").glob("*.json")}
    build_report(["FJI", "TON", "AUS"], gaps=True)
    assert before == {p: p.stat().st_mtime_ns for p in (ROOT / "data" / "processed").glob("*.json")}


# ------------------------------------------------------------------ the week of the gap figures

def test_gap_week_note_only_when_the_weeks_differ():
    assert builder.gap_week_note(3, 3) is None
    assert builder.gap_week_note(None, 4) is None and builder.gap_week_note(3, None) is None
    note = builder.gap_week_note(3, 4)
    assert "week 3 gap build" in note and "statistics are week 4" in note


@needs_stats
@needs_gaps
def test_report_states_the_gap_week_and_notes_a_mismatch_with_the_statistics():
    r = build_report(["FJI"], gaps=True)
    gaps = r["countries"][0]["gaps"]
    assert gaps["week"] == da.newest_gap_week()
    if r["metadata"]["data_week"] != gaps["week"]:
        assert gaps["note"] == builder.gap_week_note(gaps["week"], r["metadata"]["data_week"])
    else:
        assert gaps["note"] is None
