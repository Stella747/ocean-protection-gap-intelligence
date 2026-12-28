"""6 Dec grader run on the first release of week 5: a reload showed the
world view for as long as the country outlines took to load, and uploaded data looked missing. Frontend files are read as text; the behaviour was also run in headless Edge (a reload with the outlines delayed by 8 s showed the world view for 8 s before the fix and the link's view after 1 s).
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"


def js(name: str) -> str:
    return re.sub(r"//.*", "", (FRONTEND / "js" / name).read_text(encoding="utf-8"))


def test_the_link_view_is_applied_before_waiting_for_the_country_outlines():
    share = js("shareLink.js")
    body = share[share.index("export function applyLinkState"):]
    first_set_view = body.index("map.setView([view.lat, view.lng], view.zoom, { animate: false })")
    assert first_set_view < body.index("const apply = () =>")  # an immediate call, before the waiting code
    assert "const WRITE_DELAY_MS = 100" in share


def test_show_all_uploaded_clears_only_the_filters_that_hide_uploads():
    up = js("upload.js")
    fn = up[up.index("export function showAllUploaded"):up.index("export function showAllButton")]
    assert 'nameQuery: ""' in fn and "categories: []" in fn and 'overlap: "off"' in fn and "country: null" in fn
    assert "gapsMode" not in fn and "gapTypes" not in fn  # gaps mode is not a filter that hides uploads
    assert up.count("showAllButton()") >= 3  # Data tab card, Filters panel upload, map tools
    assert "btn.hidden = !(total > 0 && shown < total)" in up
    overlays = js("mapOverlays.js")
    assert 'import { showAllButton } from "./upload.js"' in overlays and "box.append(showAllButton())" in overlays

