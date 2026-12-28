"""Well protected important areas and the MPAtlas map layer (26 Nov; optional requirement "shows which
important areas are already well protected, using MPAtlas protection-level data").

Covers: the 50% definition in metrics.json, GET /well-protected (synthetic file in a temp folder),
GET /layers/mpatlas (503 without the file), the build scripts on the real data if built (read
only), and the frontend wiring (static checks; node is not installed).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import geopandas as gpd
import pytest
from fastapi import HTTPException
from shapely.geometry import box

from backend.api.routes import gaps as gaps_route
from backend.api.routes import layers as layers_route
from backend.services.query_engine import data_access as da

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "frontend" / "js"
METRICS = json.loads((ROOT / "backend" / "config" / "metrics.json").read_text(encoding="utf-8"))


def test_definition_lives_in_metrics_json():
    hp = METRICS["highly_protected"]
    assert hp["well_protected_min_pct"] == 50 and hp["levels"] == ["full", "high"]
    build = (ROOT / "scripts" / "build_gaps.py").read_text(encoding="utf-8")
    assert 'cfg["highly_protected"]["well_protected_min_pct"]' in build and "50" not in build.split("well_min =")[1][:60]


@pytest.fixture
def well_file(in_tmp_cwd):
    da.load_well_protected.cache_clear()
    da.territories_by_sovereign.cache_clear()
    rows = [("IMMA:1", "IMMA", "A", "AUS", 100.0, 80.0, 80.0, box(140, -20, 141, -19)),
            ("KBA:1", "KBA", "B", "USA", 50.0, 50.0, 100.0, box(-170, 20, -169, 21)),
            ("EBSA:1", "EBSA", "C", "FJI;TON", 10.0, 5.5, 55.0, box(178, -18, 179, -17))]
    gdf = gpd.GeoDataFrame({
        "region_id": [r[0] for r in rows], "dataset": [r[1] for r in rows], "name": [r[2] for r in rows],
        "iso3": [r[3] for r in rows], "source_iso3": [r[3] for r in rows], "area_km2": [r[4] for r in rows],
        "highly_protected_km2": [r[5] for r in rows], "pct_highly_protected": [r[6] for r in rows],
    }, geometry=[r[7] for r in rows], crs="EPSG:4326")
    folder = in_tmp_cwd / "data" / "processed" / "gaps"
    folder.mkdir(parents=True)
    gdf.to_parquet(folder / "well_protected_week6.parquet")
    yield in_tmp_cwd
    da.load_well_protected.cache_clear()
    da.territories_by_sovereign.cache_clear()


def test_route_returns_the_file_with_filters_and_the_definition(well_file):
    r = gaps_route.get_well_protected(None, None, None)
    assert r["matched"] == 3 and r["min_pct"] == 50 and r["levels"] == ["full", "high"]
    props = r["features"][0]["properties"]
    assert set(props) == set(gaps_route.WELL_PROPERTIES) and "source_iso3" not in props
    assert gaps_route.get_well_protected("imma,kba", None, None)["matched"] == 2
    assert [f["properties"]["region_id"] for f in gaps_route.get_well_protected(None, "TON", None)["features"]] == ["EBSA:1"]
    assert gaps_route.get_well_protected("ISRA", None, None)["matched"] == 0
    json.dumps(r)


def test_route_503_without_a_file(in_tmp_cwd):
    da.load_well_protected.cache_clear()
    with pytest.raises(HTTPException) as e:
        gaps_route.get_well_protected(None, None, None)
    assert e.value.status_code == 503 and "build_gaps.py" in e.value.detail


def test_mpatlas_layer_route_503_without_the_file(in_tmp_cwd):
    with pytest.raises(HTTPException) as e:
        layers_route.get_mpatlas_layer()
    assert e.value.status_code == 503 and "build_mpatlas_layer.py" in e.value.detail


def test_routes_registered():
    paths = {getattr(r, "path", None) for r in gaps_route.router.routes} | {getattr(r, "path", None) for r in layers_route.router.routes}
    assert {"/well-protected", "/layers/mpatlas"} <= paths


@pytest.mark.skipif(not (ROOT / "data" / "processed" / "gaps" / "well_protected_week4.parquet").is_file(), reason="not built")
def test_real_build_outputs_are_consistent(monkeypatch):
    monkeypatch.chdir(ROOT)
    well = gpd.read_parquet(ROOT / "data" / "processed" / "gaps" / "well_protected_week4.parquet")
    manifest = json.loads((ROOT / "data" / "processed" / "gaps" / "manifest.json").read_text(encoding="utf-8"))
    wp = manifest["well_protected"]
    assert wp["features"] == len(well) and wp["min_pct_highly_protected"] == METRICS["highly_protected"]["well_protected_min_pct"]
    assert (well["pct_highly_protected"] >= wp["min_pct_highly_protected"]).all() and (well["pct_highly_protected"] <= 100).all()
    assert (well["highly_protected_km2"] <= well["area_km2"] + 1e-6).all() and well.is_valid.all()
    assert not well["region_id"].duplicated().any() and set(well["dataset"]) <= set(METRICS["important"]["datasets"])


@pytest.mark.skipif(not (ROOT / "data" / "processed" / "layers" / "mpatlas.geojson").is_file(), reason="not built")
def test_real_mpatlas_layer_matches_its_manifest():
    layer = json.loads((ROOT / "data" / "processed" / "layers" / "mpatlas.geojson").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "data" / "processed" / "layers" / "mpatlas_manifest.json").read_text(encoding="utf-8"))
    assert len(layer["features"]) == manifest["feature_count"] == sum(manifest["by_level"].values())
    assert {f["properties"]["level"] for f in layer["features"]} <= {"full", "high", "light", "minimal", "incompatible", "unknown"}
    # status_yr (designation year, 7 Dec protection timeline) is in layers built since then; older ones lack it
    assert set(layer["features"][0]["properties"]) - {"status_yr"} == {"region_id", "name", "iso3", "area_km2", "level", "stage"}
    # the WDPA layer's manifest is a different file and was not overwritten
    wdpa_manifest = json.loads((ROOT / "data" / "processed" / "layers" / "manifest.json").read_text(encoding="utf-8"))
    assert wdpa_manifest["dataset"] == "WDPA"


# ------------------------------------------------------------------ frontend (static)

def code(name):
    return re.sub(r"//.*", "", (JS / name).read_text(encoding="utf-8"))


def test_frontend_layers_cards_and_citation():
    mp, well, legend, regions, panel, cites = (code(n) for n in ("mpatlasLayer.js", "wellProtected.js", "legend.js",
                                                                 "regions.js", "filtersPanel.js", "citations.js"))
    assert re.findall(r"fetch\(`([^`]*)`", mp) == ["${API_BASE}/layers/mpatlas"] and "interactive: false" in mp
    assert "/well-protected" in well and well.count("fetch(") == 1 and "bindTooltip(tip" in well
    # GFW: fishingLayer.js, UPLOADED: upload.js (30 Nov); neither is asked of /regions
    assert '"MPATLAS", "ISRA", "GFW", "UPLOADED"]' in regions and '["MPATLAS", "ISRA", "GFW", "UPLOADED"].includes(id)' in panel
    assert "MPATLAS_CITATION" in legend and 'link.rel = "noopener noreferrer"' in legend and "MPATLAS_LINK" in legend
    for text in (mp, well, legend):
        assert "innerHTML" not in text
    sources = json.loads((ROOT / "backend" / "config" / "sources.json").read_text(encoding="utf-8"))
    mpatlas = next(s for s in sources["sources"] if s["id"] == "MPATLAS")
    assert re.search(r'MPATLAS_CITATION = "([^"]+)"', (JS / "citations.js").read_text(encoding="utf-8")).group(1) == mpatlas["citation"]
    app = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert app.count("initMpatlasLayer();") == 1 and app.count("initWellProtected();") == 1
    assert html.count('id="well-protected-panel"') == 1
