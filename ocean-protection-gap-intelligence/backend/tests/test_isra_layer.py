"""ISRA map layer (7 Dec): the build, the route, the page and the licence guards.

Synthetic shapes only: the real ISRA data is licence-restricted and never goes into the repository. The
user decided on 7 Dec to show the layer on the challenge map as an accepted risk
(.kiro/steering/data-licensing.md); these tests keep the obligations that remain.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import geopandas as gpd
import pytest
from fastapi import HTTPException
from shapely.geometry import Polygon

from backend.api.main import app
from backend.api.routes import layers as route
from backend.services.chat import responder
import scripts.build_isra_layer as bil

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def _square(x, y, s=1.0):
    return Polygon([(x, y), (x + s, y), (x + s, y + s), (x, y + s)])


@pytest.fixture
def shapefile(tmp_path):
    gdf = gpd.GeoDataFrame(
        {
            "isra_code": ["ISRA1", "ISRA1", "ISRA2", "ISRA3"],
            "Status": ["ISRA"] * 4,
            "Name": ["Alpha Bay", "Alpha Bay", "Beta Sound", "recommended buffer"],
            "Jurisdicti": ["Fiji", "Fiji", "Tanzania (United Republic of)", "Fiji"],
            "Region": ["R"] * 4, "Criteria": ["C"] * 4, "Subcriteri": ["C1"] * 4,
            "MinDepth": [1] * 4, "MaxDepth": [5] * 4, "Order": ["X"] * 4,
            "URL": ["https://sharkrayareas.org/portfolio-item/alpha-bay", "https://sharkrayareas.org/portfolio-item/alpha-bay",
                    "https://evil.example/phish", None],
        },
        geometry=[_square(0, 0), _square(3, 3), _square(6, 6), _square(9, 9)],
        crs="EPSG:4326",
    )
    path = tmp_path / "isra_all.shp"
    gdf.to_file(path, engine="pyogrio")
    return path


# ------------------------------------------------------------------ the build

def test_build_keeps_every_area_polygon_with_unique_ids_and_a_small_property_set(shapefile):
    layer, manifest = bil.build(0.01, 3, shapefile)
    assert len(layer) == 3  # the buffer is gone, both polygons of ISRA1 are kept
    assert layer["region_id"].is_unique
    assert sorted(layer["region_id"]) == ["ISRA:ISRA1", "ISRA:ISRA1#2", "ISRA:ISRA2"]
    assert set(layer.columns) == {"region_id", "name", "iso3", "area_km2", "code", "url", "geometry"}
    assert manifest["feature_count"] == 3 and manifest["duplicate_region_ids"] == 0 and manifest["invalid_after_rounding"] == 0


def test_only_links_to_the_isra_site_are_kept(shapefile):
    layer, _ = bil.build(0.01, 3, shapefile)
    urls = dict(zip(layer["code"], layer["url"]))
    assert urls["ISRA1"] == "https://sharkrayareas.org/portfolio-item/alpha-bay"
    assert urls["ISRA2"] is None  # a link to any other site is dropped
    assert bil.only_https_eatlas("http://sharkrayareas.org/x") is None and bil.only_https_eatlas(None) is None


def test_the_manifest_records_the_licence_decision_and_the_citation(shapefile):
    _, manifest = bil.build(0.01, 3, shapefile)
    record = manifest["licence_record"]
    assert "terms 6 and 11" in record and "accepted risk" in record and "logo" in record and "term 10" in record
    assert manifest["citation"] == bil.CITATION and manifest["release"] == "February 2026"


# ------------------------------------------------------------------ the route

def test_route_is_registered():
    assert any(getattr(r, "path", None) == "/layers/isra" for r in app.routes)


def test_missing_layer_is_503(tmp_path, monkeypatch):
    monkeypatch.setattr(route, "ISRA_PATH", tmp_path / "isra.geojson")
    with pytest.raises(HTTPException) as err:
        route.get_isra_layer()
    assert err.value.status_code == 503 and "build_isra_layer.py" in err.value.detail


def test_built_layer_is_served_as_geojson(tmp_path, monkeypatch):
    path = tmp_path / "isra.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")
    monkeypatch.setattr(route, "ISRA_PATH", path)
    response = route.get_isra_layer()
    assert response.media_type == "application/geo+json" and Path(response.path) == path


# ------------------------------------------------------------------ licence guards

def test_the_shapes_cannot_enter_git():
    ignore = read(".gitignore")
    assert re.search(r"^data/raw/\s*$", ignore, re.M) and re.search(r"^data/processed/layers/\s*$", ignore, re.M)


def test_the_loader_is_still_outside_the_published_pipeline():
    import inspect

    from backend.core.loaders import load_all

    assert "load_isra" not in inspect.getsource(load_all)  # snapshots, stats and gaps do not include ISRA


def test_the_citation_is_one_text_everywhere():
    js = re.search(r'ISRA_CITATION = "([^"]+)"', read("frontend", "js", "citations.js")).group(1)
    sources = {s["id"]: s for s in json.loads(read("backend", "config", "sources.json"))["sources"]}
    assert js == sources["ISRA"]["citation"] == bil.CITATION
    assert "IUCN SSC Shark Specialist Group. 2026." in js and "https://sharkrayareas.org/e-atlas/" in js


def test_the_logo_is_never_used():
    """Term 8: the ISRA logo must not be used. No image or style in the frontend refers to one."""
    assert not [p.name for p in FRONTEND.rglob("*") if p.is_file() and "isra" in p.name.lower() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp"}]
    css = read("frontend", "styles.css").lower()
    assert "isra-logo" not in css and "isra_logo" not in css


# ------------------------------------------------------------------ the page

def test_the_layer_module_follows_the_other_full_layers():
    js = re.sub(r"//.*", "", read("frontend", "js", "israLayer.js"))
    assert "/layers/isra" in js and "interactive: false" in js and "L.canvas" in js
    assert 'CATEGORY = "important_area"' in js and "countryCodes" in js and "featureMatches" in js
    assert '"isralayer"' in js and "innerHTML" not in js
    assert "not built yet" in js and "failed to load" in js


def test_the_legend_shows_the_citation_and_the_source_link_whenever_the_layer_is_on():
    legend = re.sub(r"//.*", "", read("frontend", "js", "legend.js"))
    assert 'window.addEventListener("isralayer"' in legend
    block = legend[legend.index("if (isra.on) {"):legend.index("mount.replaceChildren")]
    assert "ISRA_CITATION" in block and "ISRA_LINK" in block and 'link.rel = "noopener noreferrer"' in block


def test_it_is_wired_into_the_page_once():
    app_js = read("frontend", "app.js")
    assert app_js.count("initIsraLayer();") == 1 and 'from "./js/israLayer.js"' in app_js


# ------------------------------------------------------------------ chat

def test_chat_says_isra_has_data_only_when_the_layer_is_built(tmp_path, monkeypatch):
    from backend.services import chat

    monkeypatch.setattr(responder, "ISRA_LAYER", tmp_path / "isra.geojson")
    without = chat.answer("show only ISRA")["reply"]
    assert "ISRA has no data yet" in without
    (tmp_path / "isra.geojson").write_text("{}", encoding="utf-8")
    with_layer = chat.answer("show only ISRA")["reply"]
    assert "no data yet" not in with_layer
