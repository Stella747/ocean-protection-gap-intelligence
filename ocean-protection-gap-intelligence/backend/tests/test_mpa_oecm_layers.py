"""MPA and OECM as separate map layers (26 Nov; week 2 requirement "each dataset (MPA, OECM, ...) is an
independent layer").

WDPA stays one dataset in the data, the statistics and the graded endpoints. The map splits it into
two layers by SITE_TYPE: GET /layers/wdpa/site-types lists the OECM region_ids, the browser draws
the rest as MPA. Chat and map tools accept MPA and OECM; "WDPA" means both.
The frontend checks read the JavaScript as text (node is not installed).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pytest
from fastapi import HTTPException
from hypothesis import given, settings, strategies as st

from backend.api.routes import layers
from backend.services import chat
from backend.services.chat import entities, responder
from backend.services.query_engine import call, data_access as da

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "frontend" / "js"


def code(name: str) -> str:
    return re.sub(r"//.*", "", (JS / name).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ GET /layers/wdpa/site-types

def _snapshot(folder: Path, week: int, rows: list[tuple[str, str, object]]) -> None:
    rel = folder / "data" / "processed" / "releases"
    rel.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame({
        "region_id": [r[0] for r in rows], "dataset": [r[1] for r in rows],
        "metadata": [json.dumps(r[2]) if isinstance(r[2], dict) else r[2] for r in rows],
    })
    df.to_parquet(rel / f"week{week}.parquet")


@pytest.fixture
def clean_cache():
    da._site_types.cache_clear()
    yield
    da._site_types.cache_clear()


def test_site_types_lists_oecm_ids_of_the_newest_week(in_tmp_cwd, clean_cache):
    _snapshot(in_tmp_cwd, 1, [("WDPA:9", "WDPA", {"SITE_TYPE": "OECM"})])
    _snapshot(in_tmp_cwd, 2, [
        ("WDPA:3", "WDPA", {"SITE_TYPE": "OECM"}), ("WDPA:1", "WDPA", {"SITE_TYPE": "PA"}),
        ("WDPA:2", "WDPA", {"SITE_TYPE": "OECM"}), ("WDPA:4", "WDPA", "not json"),
        ("EBSA:1", "EBSA", {"SITE_TYPE": "OECM"}),  # other datasets are never read as WDPA
    ])
    body = layers.get_wdpa_site_types()
    assert body == {"week": 2, "oecm_ids": ["WDPA:2", "WDPA:3"], "counts": {"PA": 1, "OECM": 2, "unknown": 1}}
    json.dumps(body)


def test_site_types_503_without_a_snapshot(in_tmp_cwd, clean_cache):
    with pytest.raises(HTTPException) as e:
        layers.get_wdpa_site_types()
    assert e.value.status_code == 503 and "build_data.py" in e.value.detail and str(in_tmp_cwd) not in e.value.detail


def test_site_types_route_is_registered_as_get():
    from backend.api.main import app
    paths = {getattr(r, "path", None) for r in app.routes}
    paths |= {getattr(r, "path", None) for router in [layers.router] for r in router.routes}
    assert "/layers/wdpa/site-types" in paths


def test_site_types_on_real_data_if_built(monkeypatch, clean_cache):
    monkeypatch.chdir(ROOT)
    if da.release_weeks()["latest"] is None:
        pytest.skip("no snapshot built")
    body = layers.get_wdpa_site_types()
    assert body["counts"]["OECM"] == len(body["oecm_ids"]) and body["counts"]["PA"] > body["counts"]["OECM"]
    assert all(i.startswith("WDPA:") for i in body["oecm_ids"])


# ------------------------------------------------------------------ chat and map tools

@pytest.mark.parametrize("message,expected", [
    ("Show only OECMs", ["OECM"]),
    ("show only marine protected areas", ["MPA"]),
    ("show only MPAs", ["MPA"]),
    ("show only WDPA", ["MPA", "OECM"]),
    ("show only OECM and EBSA", ["OECM", "EBSA"]),
])
def test_chat_filters_can_name_mpa_or_oecm(message, expected):
    r = chat.answer(message, {})
    assert r["commands"] == [{"action": "setFilters", "filters": {"datasets": expected}}], r["reply"]


def test_chat_removes_one_part_of_wdpa():
    r = chat.answer("remove OECMs", {"datasets": ["MPA", "OECM", "EBSA"]})
    assert r["commands"][0]["filters"]["datasets"] == ["MPA", "EBSA"] and "Hiding OECM" in r["reply"]


def test_map_set_filters_accepts_mpa_and_oecm_but_not_for_gaps():
    ok = call("map_set_filters", {"datasets": ["MPA", "OECM"]})
    assert ok["ok"] and ok["data"]["commands"][0]["filters"]["datasets"] == ["MPA", "OECM"]
    assert call("map_set_gap_mode", {"enabled": True, "types": ["OECM"]})["ok"] is False
    assert call("map_set_filters", {"datasets": ["PA"]})["ok"] is False


def test_find_wdpa_layers():
    tok = lambda s: entities.extract(s).tokens
    assert entities.find_wdpa_layers(tok("only oecms")) == ["OECM"]
    assert entities.find_wdpa_layers(tok("marine protected areas and other effective measures")) == ["MPA", "OECM"]
    assert entities.find_wdpa_layers(tok("wdpa")) == []


@settings(max_examples=200, deadline=None)
@given(st.lists(st.sampled_from(["WDPA", "MPA", "OECM", "EBSA", "IMMA", "KBA", "PA", "NOPE"]), max_size=10),
       st.lists(st.sampled_from(["MPA", "OECM"]), max_size=2, unique=True))
def test_as_layers_property(ids, parts):
    out = responder._as_layers(ids, parts)
    assert len(out) == len(set(out)) and "WDPA" not in out
    assert set(out) <= set(responder._layer_ids())
    expected = []
    for d in ids:
        for x in ((parts or ["MPA", "OECM"]) if d == "WDPA" else [d]):
            if x in responder._layer_ids() and x not in expected:
                expected.append(x)
    assert out == expected


# ------------------------------------------------------------------ frontend (static checks)

def test_filters_panel_has_mpa_and_oecm_rows_and_no_wdpa_row():
    fp = code("filtersPanel.js")
    ids = re.findall(r'\{ id: "([A-Z]+)", label:', fp)
    assert ids[:2] == ["MPA", "OECM"] and "WDPA" not in ids


def test_state_turns_wdpa_into_both_layers_and_starts_with_them():
    st_js = code("state.js")
    assert 'WDPA_LAYERS = ["MPA", "OECM"]' in st_js
    assert 'INITIAL_DATASETS = ["MPA", "OECM", "EBSA", "IMMA"]' in st_js
    assert 'if (key === "datasets") next = expandWdpa(next);' in st_js


def test_styles_give_oecm_its_own_colour_and_dash():
    styles = (JS / "layerStyles.js").read_text(encoding="utf-8")
    entries = dict(re.findall(r'^\s+([A-Z]+): \{ label: "[^"]+", color: "(#[0-9a-f]{6})"', styles, re.M))
    dashes = dict(re.findall(r'^\s+([A-Z]+): \{.*dashArray: ("[^"]*"|null)', styles, re.M))
    assert entries["MPA"] == entries["WDPA"] and entries["OECM"] not in {v for k, v in entries.items() if k != "OECM"}
    assert dashes["OECM"] not in {v for k, v in dashes.items() if k != "OECM"}


def test_full_layer_and_legend_handle_both_parts():
    wd, legend, regions = code("wdpaFull.js"), code("legend.js"), code("regions.js")
    assert "export function siteLayer" in wd and "oecm_ids" in wd and "layers" in wd
    assert 'id === "MPA" || id === "OECM"' in legend
    # MPATLAS added 26 Nov, GFW (fishingLayer.js) and UPLOADED (upload.js) 30 Nov
    assert 'FULL_LAYER_IDS = [FULL_LAYER_DATASET, "MPA", "OECM", "MPATLAS", "ISRA", "GFW", "UPLOADED"]' in regions
