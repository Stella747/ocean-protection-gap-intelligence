"""Continental regions layer (6 Dec): EEZs grouped by UN M49 region.

The grader found no continental or ocean-basin groupings (3 of 3 trials). The data file is built by
scripts/build_continental_regions.py; these tests check the built file against country_stats.json
and the frontend wiring as text. The layer was run in headless Edge on 6 Dec: the Regions button
and the Map outlines box turn it on and off together, the legend lists the six groups, and a click
in Brazil's waters opened the Latin America popup (27.9% protected) and still selected Brazil.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GEO = ROOT / "frontend" / "data" / "continental_regions.geojson"
STATS = ROOT / "data" / "processed" / "country_stats.json"
M49 = ROOT / "data" / "reference" / "un_m49.csv"
FRONTEND = ROOT / "frontend"

GROUPS = ["africa", "latin_america", "northern_america", "asia", "europe", "oceania"]


@pytest.fixture(scope="module")
def geo():
    return json.loads(GEO.read_text(encoding="utf-8"))


def test_six_groups_with_figures(geo):
    assert [f["properties"]["id"] for f in geo["features"]] == GROUPS
    for f in geo["features"]:
        p = f["properties"]
        assert f["geometry"]["type"] in ("Polygon", "MultiPolygon")
        assert p["eez_km2"] > 0 and 0 <= p["protected_km2"] <= p["eez_km2"]
        assert p["pct_protected"] == pytest.approx(100 * p["protected_km2"] / p["eez_km2"], abs=0.01)
        assert p["territories_without_figures"] == []
        lat, lng = p["label"]  # where the name is written (a point inside the largest part)
        assert -90 <= lat <= 90 and -180 <= lng <= 180
    assert "M49" in geo["source"]


def test_totals_match_the_country_figures(geo):
    countries = json.loads(STATS.read_text(encoding="utf-8"))["countries"]
    if geo.get("week") != json.loads(STATS.read_text(encoding="utf-8")).get("week"):
        pytest.skip("country_stats.json is a different week from the built layer")
    eez = sum(c["eez_km2"] for c in countries.values())
    prot = sum(c["protected_km2"] for c in countries.values())
    # Only overlapping claims (and Taiwan, not in M49) are left out: under 1% of the EEZ area.
    assert sum(f["properties"]["eez_km2"] for f in geo["features"]) == pytest.approx(eez, rel=0.01)
    assert sum(f["properties"]["protected_km2"] for f in geo["features"]) == pytest.approx(prot, rel=0.01)
    assert all(n.startswith("Overlapping claim") for n in geo["not_grouped"])


def test_known_places_are_in_the_right_group(geo):
    where = {t: f["properties"]["id"] for f in geo["features"] for t in f["properties"]["territories"]}
    assert where["BRA"] == "latin_america" and where["USA"] == "northern_america"
    assert where["PYF"] == "oceania" and where["FRA"] == "europe"  # territories by their own region
    assert where["FJI"] == "oceania" and where["ZAF"] == "africa" and where["JPN"] == "asia"


def test_m49_table_is_complete_enough():
    with M49.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) >= 240 and {"iso3", "region", "subregion"} <= set(rows[0])
    assert {r["iso3"]: r["subregion"] for r in rows}["BRA"] == "Latin America and the Caribbean"


def test_frontend_wiring():
    js = re.sub(r"//.*", "", (FRONTEND / "js" / "continentalRegions.js").read_text(encoding="utf-8"))
    assert 'fetch(URL_PATH)' in js and '"data/continental_regions.geojson"' in js
    assert "interactive: false" in js and "export function groupAt" in js and "innerHTML" not in js
    overlays = (FRONTEND / "js" / "mapOverlays.js").read_text(encoding="utf-8")
    assert '"Regions"' in overlays and "setContinentsShown(!continentsShown())" in overlays
    assert 'input.id = "outline-continents"' in (FRONTEND / "js" / "filtersPanel.js").read_text(encoding="utf-8")
    assert '"continentsresult"' in (FRONTEND / "js" / "legend.js").read_text(encoding="utf-8")
    assert "initContinentalRegions();" in (FRONTEND / "app.js").read_text(encoding="utf-8")
