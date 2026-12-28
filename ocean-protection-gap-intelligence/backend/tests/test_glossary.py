"""GET /glossary and the glossary panel (week 4 extra: explain each dataset and region type).

`httpx` (FastAPI's TestClient) is not installed, so the route function is called directly.
The frontend checks read the JavaScript and HTML as text, like the other *_frontend_contract
tests; the page itself was checked in headless Edge.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.api.main import app
from backend.api.routes import glossary as route
from backend.services import glossary as svc
from backend.services.query_engine import ontology

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
JS = (FRONTEND / "js" / "glossary.js").read_text(encoding="utf-8")
CODE = re.sub(r"//.*", "", JS)  # comments removed

# Internal names a visitor should never see in a glossary text.
INTERNAL = ("metrics.json", "_km2", "pct_", "region type protected_area", "region type important_area",
            "synonym of", "definition_ref")


def _terms(body):
    return [t for g in body["groups"] for t in g["terms"]]


def test_route_is_registered():
    assert any(getattr(r, "path", None) == "/glossary" for r in app.routes)


def test_groups_in_display_order_and_every_ontology_group_present():
    body = route.get_glossary()
    assert set(body) == {"groups"}
    assert [g["id"] for g in body["groups"]] == [gid for gid, _ in svc.GROUPS]
    assert {g["id"] for g in body["groups"]} == set(ontology.load_ontology()["concepts"])


def test_every_concept_appears_once_with_label_and_definition_only():
    body = route.get_glossary()
    onto = ontology.load_ontology()["concepts"]
    for g in body["groups"]:
        assert [t["id"] for t in g["terms"]] == [c["id"] for c in onto[g["id"]]]
        for t in g["terms"]:
            assert set(t) == {"id", "label", "definition"}
            assert t["label"].strip() and t["definition"].strip()


def test_glossary_text_replaces_definition_when_present():
    body = route.get_glossary()
    by_id = {(g["id"], t["id"]): t["definition"] for g in body["groups"] for t in g["terms"]}
    for group, items in ontology.load_ontology()["concepts"].items():
        for c in items:
            assert by_id[(group, c["id"])] == (c.get("glossary") or c["definition"])
    assert "graded 'full' or 'high'" in by_id[("metric", "pct_highly_protected")]


def test_no_internal_names_in_visitor_text():
    for t in _terms(route.get_glossary()):
        for word in INTERNAL:
            assert word not in t["definition"], (t["id"], word)


def test_no_synonyms_or_sources_leak():
    text = str(route.get_glossary())
    assert "synonyms" not in text and "'source'" not in text and "imma_derived" not in text


def test_503_with_fixed_message_when_ontology_is_unreadable(monkeypatch):
    def broken():
        raise OSError("disk says no at C:\\secret\\path")

    monkeypatch.setattr(ontology, "load_ontology", broken)
    with pytest.raises(HTTPException) as err:
        route.get_glossary()
    assert err.value.status_code == 503
    assert err.value.detail == route.UNAVAILABLE_DETAIL
    assert "secret" not in err.value.detail


# ------------------------------------------------------------------ frontend (glossary.js)

def test_frontend_writes_text_only():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in CODE


def test_frontend_is_read_only():
    imports = re.findall(r'^import .* from "(.*)";', CODE, re.M)
    assert imports == ["./config.js"]
    assert "setFilters" not in CODE and "executeMapCommand" not in CODE


def test_frontend_search_is_labelled_and_announced():
    assert 'label.htmlFor = "glossary-search"' in CODE and 'input.id = "glossary-search"' in CODE
    assert 'setAttribute("role", "status")' in CODE and 'setAttribute("aria-live", "polite")' in CODE
    assert '"details"' in CODE and '"summary"' in CODE and '"dl"' in CODE
    assert "Glossary not available." in CODE and "No terms match." in CODE


def test_frontend_wired_into_page():
    assert 'id="glossary-panel"' in (FRONTEND / "index.html").read_text(encoding="utf-8")
    app_js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert 'from "./js/glossary.js"' in app_js and "initGlossary();" in app_js
