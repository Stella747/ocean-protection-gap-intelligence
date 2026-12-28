"""Unit tests for backend.services.sources (task 2.4).

Only tmp_path files are used; the real data/ folder is never read.
"""
import json
from datetime import date

import pytest

from backend.services.sources import (
    ManifestUnavailable,
    ScheduleInvalid,
    ScheduleRow,
    SCHEDULE_PATH,
    build_catalogue,
    load_schedule,
    read_manifest,
    state_for,
)

KBA_RELEASE = date(2026, 11, 21)
LOADED = {"status": "loaded", "rows": 5}


def _row(ds_id="KBA", week=4, release=KBA_RELEASE):
    return ScheduleRow(ds_id, ds_id, week, release, None, None)


def _find(catalogue, ds_id):
    return next(s for s in catalogue["sources"] if s["id"] == ds_id)


# --- states -------------------------------------------------------------

def test_kba_announced_the_day_before_release():
    cat = build_catalogue({"datasets": {}}, [_row()], date(2026, 11, 20))
    src = _find(cat, "KBA")
    assert src["state"] == "announced"
    assert src["release_date"] == "2026-11-21"
    assert src["record_count"] is None


def test_kba_awaiting_on_release_day():
    cat = build_catalogue({"datasets": {}}, [_row()], KBA_RELEASE)
    assert _find(cat, "KBA")["state"] == "awaiting"


def test_kba_available_when_loaded():
    cat = build_catalogue({"datasets": {"KBA": LOADED}}, [_row()], date(2026, 11, 20))
    src = _find(cat, "KBA")
    assert src["state"] == "available"
    assert src["record_count"] == 5


def test_mpatlas_without_date_is_awaiting_when_not_loaded():
    row = _row("MPATLAS", None, None)
    cat = build_catalogue({"datasets": {}}, [row], date(2026, 1, 1))
    src = _find(cat, "MPATLAS")
    assert src["state"] == "awaiting"
    assert src["release_date"] is None
    assert src["release_week"] is None


def test_build_catalogue_tolerates_bad_manifest():
    cat = build_catalogue({"datasets": [1], "built_at": 7}, [_row()], date(2026, 11, 20))
    assert cat["built_at"] is None
    assert _find(cat, "KBA")["state"] == "announced"


# --- state_for ----------------------------------------------------------

def test_state_for_bool_rows_is_not_available():
    entry = {"status": "loaded", "rows": True}
    assert state_for(entry, KBA_RELEASE, date(2026, 11, 20)) == "announced"


def test_state_for_zero_rows_is_not_available():
    entry = {"status": "loaded", "rows": 0}
    assert state_for(entry, KBA_RELEASE, date(2026, 11, 20)) == "announced"
    assert state_for(entry, None, date(2026, 11, 20)) == "awaiting"


@pytest.mark.parametrize("status", [1, None, ["loaded"], True, "Loaded", "no data"])
def test_state_for_wrong_typed_status(status):
    entry = {"status": status, "rows": 5}
    assert state_for(entry, KBA_RELEASE, date(2026, 11, 20)) == "announced"


@pytest.mark.parametrize("entry", [None, "loaded", 5, ["loaded"], [], True])
def test_state_for_non_object_entry(entry):
    assert state_for(entry, KBA_RELEASE, date(2026, 11, 20)) == "announced"
    assert state_for(entry, KBA_RELEASE, KBA_RELEASE) == "awaiting"


def test_state_for_loaded_positive_rows_available():
    assert state_for(LOADED, None, date(2026, 1, 1)) == "available"


# --- schedule validation ------------------------------------------------

def _good(**over):
    item = {
        "id": "KBA", "label": "KBA", "release_week": 4,
        "release_date": "2026-11-21", "licence": None, "citation": None,
    }
    item.update(over)
    return item


def _write(tmp_path, payload):
    p = tmp_path / "sources.json"
    p.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
    return p


def test_valid_schedule_loads(tmp_path):
    rows = load_schedule(_write(tmp_path, {"sources": [_good()]}))
    assert rows == (ScheduleRow("KBA", "KBA", 4, date(2026, 11, 21), None, None),)


def test_real_sources_json_loads():
    load_schedule.cache_clear()
    rows = load_schedule(SCHEDULE_PATH)
    ids = [r.id for r in rows]
    assert len(ids) == len(set(ids)) and "KBA" in ids
    assert next(r for r in rows if r.id == "MPATLAS").release_date is None


@pytest.mark.parametrize(
    "payload",
    [
        {"sources": [_good(), _good()]},                      # duplicate id
        {"sources": [_good(id="NOPE")]},                      # unknown id
        {"sources": [_good(release_date=None)]},              # week without date
        {"sources": [_good(release_week=None)]},              # date without week
        {"sources": [_good(release_date="2026-13-40")]},      # bad date
        {"sources": [_good(release_date="20261121")]},        # bad date format
        {"sources": [_good(release_date=20261121)]},          # wrong type date
        {"sources": [_good(release_week="4")]},               # wrong type week
        {"sources": [_good(release_week=True)]},              # bool week
        {"sources": [_good(release_week=7)]},                 # out of range
        {"sources": [_good(id=5)]},                           # wrong type id
        {"sources": [_good(label="")]},                       # empty label
        {"sources": [_good(licence=3)]},                      # wrong type licence
        {"sources": ["KBA"]},                                 # non-object entry
        {"sources": []},                                      # empty list
        {"sources": "x"},                                     # not a list
        [],                                                   # not an object
        "not json{",                                          # invalid JSON
    ],
)
def test_invalid_schedule_raises(tmp_path, payload):
    with pytest.raises(ScheduleInvalid):
        load_schedule(_write(tmp_path, payload))


def test_missing_schedule_file_raises(tmp_path):
    with pytest.raises(ScheduleInvalid):
        load_schedule(tmp_path / "absent.json")


# --- read_manifest ------------------------------------------------------

def test_read_manifest_missing_file(tmp_path):
    with pytest.raises(ManifestUnavailable) as exc:
        read_manifest(tmp_path / "manifest.json")
    assert str(tmp_path) not in str(exc.value)


def test_read_manifest_invalid_json(tmp_path):
    p = tmp_path / "manifest.json"
    p.write_text("{broken", encoding="utf-8")
    with pytest.raises(ManifestUnavailable):
        read_manifest(p)


def test_read_manifest_json_array(tmp_path):
    p = tmp_path / "manifest.json"
    p.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ManifestUnavailable):
        read_manifest(p)


def test_read_manifest_object(tmp_path):
    p = tmp_path / "manifest.json"
    p.write_text('{"datasets": {}}', encoding="utf-8")
    assert read_manifest(p) == {"datasets": {}}


def test_rebuilt_manifest_visible_without_restart(tmp_path):
    p = tmp_path / "manifest.json"
    schedule = [_row()]
    today = date(2026, 11, 20)

    p.write_text(json.dumps({"datasets": {}}), encoding="utf-8")
    assert _find(build_catalogue(read_manifest(p), schedule, today), "KBA")["state"] == "announced"

    p.write_text(
        json.dumps({"built_at": "2026-11-20T10:00:00Z", "datasets": {"KBA": LOADED}}),
        encoding="utf-8",
    )
    cat = build_catalogue(read_manifest(p), schedule, today)
    assert _find(cat, "KBA")["state"] == "available"
    assert cat["built_at"] == "2026-11-20T10:00:00Z"
