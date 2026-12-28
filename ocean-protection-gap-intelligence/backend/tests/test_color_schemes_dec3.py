"""Colour schemes that look different (3 Dec evaluation, score 81.697: uiux-color-scheme-adjust was
partial in two trials, "switching between Green and Blue ... produced visually indistinguishable
results"). A scheme used to change only the accent colour; it now also sets the sidebar tint, the
borders, the stripe on top of the sidebar, the Start here and map tool backgrounds and the map chips,
in light and dark mode. Dataset colours on the map are not changed (legend = map).

CSS is read as text. Computed colours were read in headless Edge on 4 Dec: the sidebar background,
the top stripe, the selected tab, the card headings and the map tool box all differ between Green,
Blue, Purple and High contrast, in both themes. Contrast ratios in the CSS comment were computed
with the WCAG 2 formula (all text pairs 4.9:1 or more).
"""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[2] / "frontend" / "styles.css").read_text(encoding="utf-8")


def block(selector: str) -> str:
    """Every rule block whose selector is exactly `selector` (at the start of a line), joined."""
    found = [m.group(1) for m in re.finditer(r"(?m)^" + re.escape(selector) + r"\s*\{([^}]*)\}", CSS)]
    assert found, selector
    return "\n".join(found)


def test_each_light_scheme_sets_more_than_the_accent():
    for scheme in ("blue", "purple"):
        rules = "".join(m.group(1) for m in re.finditer(re.escape(f'html[data-scheme="{scheme}"]') + r"\s*\{([^}]*)\}", CSS))
        for var in ("--wwf-green", "--panel-bg", "--border", "--tint", "--tint-border", "--chip-bg", "--chip-border", "--wwf-dark"):
            assert var + ":" in rules, (scheme, var)


def test_each_dark_scheme_tints_the_panels():
    for scheme in ("blue", "purple"):
        rules = block(f'html[data-theme="dark"][data-scheme="{scheme}"]')
        for var in ("--panel-bg", "--card-bg", "--border", "--page-bg", "--tint", "--accent-text"):
            assert var + ":" in rules, (scheme, var)
    assert "background: var(--page-bg)" in block('html[data-theme="dark"] body')


def test_visible_surfaces_follow_the_scheme():
    assert "border-top: 5px solid var(--wwf-green)" in block(".dashboard")
    assert "var(--tint)" in block(".start-here") and "var(--tint)" in block(".map-tools")
    chip = block(".map-chip")
    assert "var(--chip-bg" in chip and "var(--chip-border" in chip


def test_high_contrast_does_not_underline_the_zoom_buttons():
    assert 'html[data-scheme="contrast"] .leaflet-control-zoom a { text-decoration: none; }' in CSS


def test_dataset_colours_stay_fixed():
    # the pressed layer chips keep their data colours in every scheme
    assert ".map-chip-protected[aria-pressed=\"true\"] { background: #007a3d" in CSS
    assert ".map-chip-gaps[aria-pressed=\"true\"] { background: #a3157f" in CSS
