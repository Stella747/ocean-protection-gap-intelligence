"""Text-contract tests for the data sources frontend (task 6.2).

Reads frontend files as text; no browser or JS runtime. Requirements: 3.7, 9.1,
9.5, 2.2, 6.1, 6.2, 6.3.
"""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
JS = FRONTEND / "js"
APP_JS = FRONTEND / "app.js"
SOURCES_PANEL = JS / "sourcesPanel.js"
CITATIONS = JS / "citations.js"
LEGEND = JS / "legend.js"
FILTERS_PANEL = JS / "filtersPanel.js"
INDEX_HTML = FRONTEND / "index.html"
SOURCES_JSON = ROOT / "backend" / "config" / "sources.json"
DESIGN = ROOT / ".kiro" / "specs" / "data-ingestion" / "design.md"

# Static strings from the design's "States and copy" table.
COPY_STRINGS = [
    "Loading data sources...",
    "Available now",
    "Not available yet",
    "Other data used",
    "Licence not recorded",
    "No data sources are loaded yet",
    "Data source information is not available yet",
    "Data source information could not be loaded",
    "Counts are regions in the latest build. The map may draw fewer when many regions match.",
    "Used for statistics, not drawn on the map.",
    "Release date reached, data not loaded yet",
    "Announced",
    "Exclusive Economic Zone boundaries",
    "Cite as: ",
    "Licence: ",
    "Data last built ",
    "Supplementary, no release week",
]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def unescape_js(text: str) -> str:
    """Decode \\uXXXX and \\xXX escapes so escaped strings compare as text."""
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)


def js_const_string(text: str, name: str) -> str:
    m = re.search(r"\bconst\s+" + re.escape(name) + r"\s*=\s*\"((?:[^\"\\]|\\.)*)\"", text)
    assert m, f"const {name} not found as a double-quoted string"
    return json.loads('"' + m.group(1) + '"')


def category_labels(text: str) -> dict:
    """{region_type: label} from either `{ id: "x", label: "y" }` or `x: "y"` forms."""
    pairs = {}
    for m in re.finditer(r"id:\s*\"(\w+)\"\s*,\s*label:\s*\"([^\"]+)\"", text):
        pairs[m.group(1)] = m.group(2)
    for m in re.finditer(r"^\s*(protected_area|important_area|pressure):\s*\"([^\"]+)\"", text, re.M):
        pairs[m.group(1)] = m.group(2)
    return {k: pairs[k] for k in ("protected_area", "important_area", "pressure") if k in pairs}


def test_imma_citation_matches_sources_json():
    data = json.loads(read(SOURCES_JSON))
    imma = next(s for s in data["sources"] if s["id"] == "IMMA")
    assert imma["citation"] == js_const_string(read(CITATIONS), "IMMA_CITATION")


def test_legend_imports_imma_citation_and_has_no_second_copy():
    legend = read(LEGEND)
    citation = js_const_string(read(CITATIONS), "IMMA_CITATION")
    assert re.search(r"import\s*\{[^}]*\bIMMA_CITATION\b[^}]*\}\s*from\s*\"\./citations\.js\"", legend)
    assert citation not in legend
    assert "IUCN MMPATF" not in legend
    assert not re.search(r"\b(const|let|var)\s+IMMA_CITATION\b", legend)


@pytest.mark.parametrize("path", [SOURCES_PANEL, CITATIONS, LEGEND], ids=lambda p: p.name)
def test_no_inner_html(path):
    assert "innerHTML" not in read(path)


def test_app_js_imports_and_calls_init_sources_panel_once():
    app = read(APP_JS)
    imports = re.findall(r"^\s*import\b[^;]*\binitSourcesPanel\b[^;]*;", app, re.M)
    assert len(imports) == 1
    assert "./js/sourcesPanel.js" in imports[0]
    assert len(re.findall(r"\binitSourcesPanel\s*\(", app)) == 1


def test_category_labels_equal_filters_panel():
    panel = category_labels(read(SOURCES_PANEL))
    filters = category_labels(read(FILTERS_PANEL))
    assert len(panel) == 3 and len(filters) == 3
    assert panel == filters


def test_copy_strings_are_in_design_table():
    design = read(DESIGN)
    start = design.index("### States and copy")
    table = design[start:]
    for s in COPY_STRINGS:
        assert s.strip() in table, f"{s!r} not in design.md copy table"


def test_copy_strings_appear_in_sources_panel():
    source = unescape_js(read(SOURCES_PANEL))
    for s in COPY_STRINGS:
        assert s in source, f"{s!r} missing from sourcesPanel.js"


def test_heading_lives_in_index_html():
    html = read(INDEX_HTML)
    assert re.search(r"<h2[^>]*>\s*Data sources\s*</h2>", html)
    assert "Data sources" in read(DESIGN)


def test_eez_strings_live_in_citations_js_and_match_design():
    citations = read(CITATIONS)
    design = read(DESIGN)
    eez_citation = js_const_string(citations, "EEZ_CITATION")
    eez_licence = js_const_string(citations, "EEZ_LICENCE")
    assert eez_citation in design
    assert f"Licence: {eez_licence}" in design
    assert eez_citation not in read(SOURCES_PANEL)
