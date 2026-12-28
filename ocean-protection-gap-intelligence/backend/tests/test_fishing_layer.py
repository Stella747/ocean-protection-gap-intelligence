"""Fishing pressure map layer (30 Nov): GET /layers/fishing and frontend/js/fishingLayer.js.

Route tests use a small synthetic grid in a temporary folder (no GFW access). The frontend
checks read the JavaScript as text (node is not installed), like the other contract tests.
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.api.routes import fishing as route
from backend.services import fishing_grid as fg

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "frontend" / "js"


def code(name: str) -> str:
    return re.sub(r"//.*", "", (JS / name).read_text(encoding="utf-8"))


@pytest.fixture()
def grid(tmp_path, monkeypatch):
    # 100 cells along the equator, 0.1 degree apart, hours 1..100; one cell east of the 180th meridian.
    rows = [{"lat": 0.0, "lon": round(10 + i * 0.1, 1), "hours": float(i + 1), "top_gear": "trawlers"} for i in range(100)]
    rows.append({"lat": -18.0, "lon": -179.9, "hours": 500.0, "top_gear": "drifting_longlines"})
    folder = tmp_path / "pressure"
    folder.mkdir()
    pd.DataFrame(rows).to_parquet(folder / "fishing_grid_2024.parquet", index=False)
    monkeypatch.setattr(fg, "PRESSURE_DIR", folder)
    fg._base.cache_clear()
    fg._at.cache_clear()
    yield folder
    fg._base.cache_clear()
    fg._at.cache_clear()


def test_world_view_is_one_degree_and_only_pressured_cells(grid):
    body = route.get_fishing_layer(bbox=None, zoom=2, include_low=False)
    assert body["year"] == 2024 and body["resolution_deg"] == 1.0
    levels = {c[4] for c in body["cells"]}
    assert levels <= {"medium", "high"} and "low" not in levels
    assert all(len(c) == 6 for c in body["cells"]) and "Global Fishing Watch" in body["source"]


def test_zoomed_in_uses_the_native_grid_inside_the_view(grid):
    quiet = route.get_fishing_layer(bbox="10,-1,12,1", zoom=7, include_low=True)
    assert quiet["resolution_deg"] == 0.1 and quiet["total"] == 20  # lon 10.0..11.9
    assert all(10 - 0.1 < c[0] < 12 for c in quiet["cells"])
    # Thresholds are global: the busiest cell of a quiet view is still "low", not re-scaled to "high".
    assert {c[4] for c in quiet["cells"]} == {"low"}
    busy = route.get_fishing_layer(bbox="19,-1,21,1", zoom=7, include_low=False)  # hours 91..100
    assert busy["cells"] and {c[4] for c in busy["cells"]} == {"high"}


def test_view_across_the_180th_meridian(grid):
    body = route.get_fishing_layer(bbox="170,-25,190,-10", zoom=5, include_low=True)
    assert [c[0] for c in body["cells"]] == [-180.0]  # the cell at -179.9 rolls into the -180 half-degree cell


def test_bad_input_is_422_and_missing_data_503(grid, tmp_path, monkeypatch):
    for bad in ("1,2,3", "0,10,5,5", "a,b,c,d"):
        with pytest.raises(HTTPException) as err:
            route.get_fishing_layer(bbox=bad, zoom=6, include_low=False)
        assert err.value.status_code == 422
    with pytest.raises(HTTPException) as err:
        route.get_fishing_layer(bbox=None, zoom=7, include_low=False)  # no bbox above zoom 3
    assert err.value.status_code == 422
    monkeypatch.setattr(fg, "PRESSURE_DIR", tmp_path / "none")
    with pytest.raises(HTTPException) as err:
        route.get_fishing_layer(bbox=None, zoom=2, include_low=False)
    assert err.value.status_code == 503


def test_frontend_layer_is_wired_and_follows_the_filters():
    js = code("fishingLayer.js")
    assert 'const DATASET = "GFW"' in js and 'const CATEGORY = "pressure"' in js
    assert "/layers/fishing?" in js and 'new CustomEvent("fishinglayer"' in js
    assert 'filters.overlap !== "off"' in js  # hidden by the overlap view
    app = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    assert 'from "./js/fishingLayer.js"' in app and "initFishingLayer();" in app
    legend = code("legend.js")
    assert '"fishinglayer"' in legend and "GFW_CITATION" in legend and "globalfishingwatch.org" in legend
    assert '["MPATLAS", "ISRA", "GFW", "UPLOADED"].includes(id)' in code("filtersPanel.js")  # not asked of /regions
    assert 'id === "GFW"' in code("dataSources.js") and "/layers/fishing?zoom=2" in code("dataSources.js")
