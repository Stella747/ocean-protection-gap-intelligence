"""Upload control in the Filters panel and a "Start here" step (3 Dec evaluation, score 81.697:
filter-applies-to-uploaded-data failed in all three trials, map-reflects-uploaded-data in two and
data-upload-new-dataset in one, mostly because the evaluator never found or reached the upload).

The JavaScript is read as text (node is not installed). The flow was checked in headless Edge on
4 Dec against a local server: CSV rejected with the GeoJSON-only message; a two-feature GeoJSON
uploaded through #filter-upload drew both features ("2 of 2 shown", legend "Your uploaded data
(UPLOADED), 2"); the category, name and UPLOADED filters gave 1, 1 and 0 of 2 shown; the
Start here step focused #filter-upload.
"""
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def code(name: str) -> str:
    return (FRONTEND / "js" / name).read_text(encoding="utf-8")


HTML = (FRONTEND / "index.html").read_text(encoding="utf-8")


def test_filters_panel_has_its_own_upload_control():
    upload = code("upload.js")
    assert "export function buildFilterUpload()" in upload
    for text in ('input.id = "filter-upload"', 'label.htmlFor = "filter-upload"', 'input.type = "file"',
                 "Upload your own data (GeoJSON only)", "GeoJSON only (.geojson or .json FeatureCollection)",
                 'input.accept = ".geojson,.json,application/geo+json,application/json"',
                 'input.addEventListener("change", handleDatasetUpload)'):
        assert text in upload, text
    assert "innerHTML" not in upload


def test_upload_block_sits_after_the_datasets_group_outside_its_fieldset():
    panel = code("filtersPanel.js")
    assert 'import { buildFilterUpload } from "./upload.js";' in panel
    assert "datasets, buildFilterUpload(), categories" in panel


def test_both_controls_get_every_message_and_the_shown_count():
    upload = code("upload.js")
    assert 'document.querySelectorAll("[data-upload-status]")' in upload
    assert 'document.querySelectorAll(".upload-filter-note")' in upload
    assert 'id="upload-status"' in HTML and "data-upload-status" in HTML  # the Data tab card too
    assert "The filters above apply to them." in upload and "hidden by the current filters" in upload


def test_start_here_step_opens_the_upload():
    assert 'data-start="upload">Upload your own data</button>' in HTML
    tabs = code("tabs.js")
    assert 'step === "upload"' in tabs and 'showTab("explore", "#filter-upload")' in tabs
