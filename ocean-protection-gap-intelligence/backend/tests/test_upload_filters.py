"""Filters apply to uploaded data (week 5 optional requirement, 30 Nov).

frontend/js/upload.js keeps the uploaded features and redraws them on every filter change
(dataset row "UPLOADED", category = region_type, country = iso3 or the country's outlines,
name, overlap view). The JavaScript is read as text (node is not installed); the logic was
run in headless Edge on 30 Nov (13 filter cases and an upload -> filter flow, all as expected).
The route test checks what the server gives each uploaded feature, which the filters rely on.
"""
from __future__ import annotations

import asyncio
import io
import json
import re
from pathlib import Path

from fastapi import UploadFile

from backend.api.routes import upload as route

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "frontend" / "js"


def code(name: str) -> str:
    return re.sub(r"//.*", "", (JS / name).read_text(encoding="utf-8"))


def test_server_tags_uploaded_features_for_the_filters():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "A", "iso3": "FJI"}, "geometry": {"type": "Point", "coordinates": [178, -17]}},
        {"type": "Feature", "properties": {"name": "B", "region_type": "protected_area"},
         "geometry": {"type": "Point", "coordinates": [2, 43]}},
    ]}
    file = UploadFile(filename="t.geojson", file=io.BytesIO(json.dumps(fc).encode()))
    before = len(route._uploaded_features)
    try:
        body = json.loads(asyncio.run(route.upload_dataset(file)).body)
        props = [f["properties"] for f in body["geojson"]["features"]]
        assert all(p["dataset"] == "UPLOADED" for p in props)  # the "UPLOADED" dataset row
        assert [p["region_type"] for p in props] == ["important_area", "protected_area"]  # default kept, own kept
        assert props[0]["iso3"] == "FJI" and "iso3" not in props[1]  # country filter: iso3, else geometry
    finally:
        del route._uploaded_features[before:]


def test_upload_layer_follows_every_filter():
    js = code("upload.js")
    assert 'export const DATASET = "UPLOADED"' in js and "export function uploadedFeatureVisible" in js
    for check in ("filters.datasets.includes(DATASET)", "filters.categories.includes(props.region_type)",
                  "featureMatches(props, codes, query)", 'filters.overlap !== "off"', "getCountryLayers(filters.country)"):
        assert check in js, check
    assert "subscribe(" in js and "redraw()" in js  # redrawn on every filter change
    assert "setFilters({ datasets: [...filters.datasets, DATASET] })" in js  # an upload ticks UPLOADED
    assert "innerHTML" not in js  # file content goes in through textContent only
    assert 'new CustomEvent("uploadlayer"' in js


def test_filters_panel_legend_and_regions_know_the_uploaded_dataset():
    panel = code("filtersPanel.js")
    assert '{ id: "UPLOADED", label: "UPLOADED: your uploaded data"' in panel
    assert '["MPATLAS", "ISRA", "GFW", "UPLOADED"].includes(id)' in panel  # never asked of /regions
    assert '"UPLOADED"]' in code("regions.js")
    legend = code("legend.js")
    assert '"uploadlayer"' in legend and "Your uploaded data (UPLOADED)" in legend
