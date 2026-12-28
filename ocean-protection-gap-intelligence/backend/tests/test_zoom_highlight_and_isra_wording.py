"""Chat fixes of 27 Nov: a country zoom also selects (highlights) the country; the ontology does not claim ISRA has data.

Why: "go to Brazil" through the Bedrock agent used to give zoomTo plus selectCountry only when the model called two
tools; the page's zoomTo only fits the view, so the week 2 requirement (zoom to and highlight the country and its
waters) was met by luck. The ontology listed ISRA among the important areas, and the agent repeated it although ISRA
has no data before 28 Nov.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from backend.services.query_engine import map_tools
from backend.services.query_engine.registry import ToolError

ROOT = Path(__file__).resolve().parents[2]
ONTOLOGY = ROOT / "backend" / "config" / "ontology.json"


def _zoom(args: dict) -> dict:
    return map_tools.map_zoom_to(args).data


def test_country_zoom_zooms_then_selects(monkeypatch):
    monkeypatch.setattr(map_tools, "_country_code", lambda value: ("BRA", "Brazil"))
    data = _zoom({"country": "Brazil"})
    assert data["commands"] == [{"action": "zoomTo", "country": "BRA"}, {"action": "selectCountry", "country": "BRA"}]
    assert map_tools.validate_commands(data["commands"]) == []
    assert "highlighted" in data["summary"]


def test_bounds_zoom_does_not_select_anything():
    data = _zoom({"bounds": [-10.0, 40.0, 5.0, 52.0]})
    assert data["commands"] == [{"action": "zoomTo", "bounds": [-10.0, 40.0, 5.0, 52.0]}]


def test_zoom_still_needs_exactly_one_of_country_or_bounds():
    with pytest.raises(ToolError):
        _zoom({})
    with pytest.raises(ToolError):
        _zoom({"country": "Brazil", "bounds": [0, 0, 1, 1]})


@settings(max_examples=100, deadline=None)
@given(st.from_regex(r"[A-Z]{3}", fullmatch=True), st.text(min_size=1, max_size=20))
def test_any_country_zoom_pairs_zoom_with_select_of_the_same_country(iso3, name):
    original = map_tools._country_code
    map_tools._country_code = lambda value: (iso3, name)
    try:
        commands = _zoom({"country": "x"})["commands"]
    finally:
        map_tools._country_code = original
    assert [c["action"] for c in commands] == ["zoomTo", "selectCountry"]
    assert {c["country"] for c in commands} == {iso3}


def _text_values(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _text_values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _text_values(value)


def test_ontology_does_not_list_isra_as_an_important_area_with_data():
    text = [t for t in _text_values(json.loads(ONTOLOGY.read_text(encoding="utf-8"))) if "ISRA" in t]
    assert text, "the ISRA entry itself must still be there"
    for sentence in text:
        # every mention that lists ISRA next to EBSA/IMMA/KBA must say it has no data yet or is planned
        if "EBSA" in sentence and "KBA" in sentence:
            assert any(w in sentence for w in ("no data", "none yet", "planned", "due")), sentence
