"""Text-contract checks for spec insights (standing banner and reveal the gaps).

There is no JavaScript test runner, so these read the frontend files as text.
They guard the wording and the wiring; behaviour is in MANUAL_insights.md.
Validates: Requirements 1.2, 1.3, 1.4, 2.2, 2.3, 2.4, 6.2, 7.1, 9.1, 9.2
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"

BANNER_TEXT = (
    "Indicative findings only. An area with no protection status may still be "
    "ecologically important, and nothing on this map is a recommendation to protect an area."
)
REVEAL_NOTE = (
    "A gap means no protection was found in the source data. "
    "It is indicative, not a recommendation to protect the area."
)
DIM_NOTE = "Protected areas are dimmed while gaps are shown."


def _read(rel: str) -> str:
    return (FRONTEND / rel).read_text(encoding="utf-8")


def _squash(text: str) -> str:
    return " ".join(text.split())


class _BannerParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.attrs: dict | None = None
        self.text: list[str] = []
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.attrs is None and tag == "header" and "disclaimer-banner" in (attrs.get("class") or "").split():
            self.attrs = attrs
            self._depth = 1
        elif self._depth:
            self._depth += 1

    def handle_endtag(self, tag):
        if self._depth:
            self._depth -= 1

    def handle_data(self, data):
        if self._depth:
            self.text.append(data)


@pytest.fixture(scope="module")
def banner():
    parser = _BannerParser()
    parser.feed(_read("index.html"))
    assert parser.attrs is not None, "header.disclaimer-banner is missing from index.html"
    return parser.attrs, _squash("".join(parser.text))


def test_banner_is_static_with_approved_text(banner):
    attrs, text = banner
    assert text == BANNER_TEXT
    assert attrs.get("aria-label") == "About these findings"
    assert "aria-live" not in attrs


def test_banner_makes_the_three_statements(banner):
    text = banner[1].lower()
    assert "indicative" in text  # 1.3
    assert "no protection status" in text and "important" in text  # 1.2
    assert "recommendation to protect" in text  # 1.4


def test_banner_has_no_all_capital_emphasis(banner):
    words = re.findall(r"[A-Za-z]{2,}", banner[1])
    assert not [w for w in words if w.isupper()], "2.3: no all-capital words for emphasis"


def test_banner_comes_before_the_layout():
    html = _read("index.html")
    assert html.index("disclaimer-banner") < html.index('class="layout"')


def test_reveal_note_matches_copy_and_agrees_with_banner(banner):
    panel = _read("js/gapsPanel.js")
    assert _squash(REVEAL_NOTE) in _squash(panel.replace('" +\n  "', "").replace('"\n  + "', ""))
    for phrase in ("indicative", "recommendation"):
        assert phrase in REVEAL_NOTE.lower() and phrase in banner[1].lower()
    assert 'setAttribute("role", "status")' in panel


def test_legend_has_dim_line():
    legend = _read("js/legend.js")
    assert DIM_NOTE in legend
    assert "revealchange" in legend and "isProtectedDimmed()" in legend


def test_dim_is_fill_only():
    styles = _read("js/layerStyles.js")
    assert re.search(r"export const PROTECTED_DIM_FILL = 0\.1;", styles)
    dim_lines = [ln for ln in styles.splitlines() if "PROTECTED_DIM_FILL" in ln and "style." in ln]
    assert dim_lines == ["  if (protectedDimmed && isProtected(props)) style.fillOpacity = PROTECTED_DIM_FILL;"]
    assert "opacity:" not in "\n".join(dim_lines)  # 7.1/7.3: outlines never change


def test_wiring():
    app = _read("app.js")
    assert app.count('import { initReveal } from "./js/reveal.js";') == 1
    assert len(re.findall(r"^initReveal\(\);", app, re.M)) == 1
    assert app.index("initGaps();") < app.index("initReveal();")
    assert "export function restyleRegions()" in _read("js/regions.js")
    assert 'pane.classList.add("gaps-pane")' in _read("js/gaps.js")


def test_styles_reduced_motion_and_layout():
    css = _read("styles.css")
    assert "calc(100% - 40px)" not in css  # 3.4
    media = css[css.index("@media (prefers-reduced-motion: reduce)"):]
    block = media[: media.index("}\n}") + 3]
    assert ".leaflet-overlay-pane path" in block and ".gaps-pane" in block and "transition: none" in block
    assert ".gaps-pane.reveal-pending" in css


@pytest.mark.parametrize("rel", ["js/reveal.js", "js/gapsPanel.js", "js/legend.js"])
def test_no_inner_html(rel):
    assert "innerHTML" not in _read(rel)


def test_reveal_never_fetches():
    reveal = _read("js/reveal.js")
    assert "fetch(" not in reveal  # 8.2: no extra request
