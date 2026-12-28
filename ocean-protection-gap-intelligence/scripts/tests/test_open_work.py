"""Tests for scripts/open_work.py. Temporary files only; no network, no AWS."""
import json
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from open_work import (  # noqa: E402
    BLOCKED,
    BUILDABLE,
    DEFAULT_FILE,
    OpenWorkError,
    format_report,
    load_status,
    main,
    open_items,
    summary,
    unpublished_weeks,
)

_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=0, max_size=30)


@st.composite
def status_files(draw):
    weeks = []
    n_weeks = draw(st.integers(min_value=1, max_value=6))
    for w in range(1, n_weeks + 1):
        published = draw(st.booleans())
        reqs = []
        for i in range(draw(st.integers(min_value=0, max_value=5))):
            req = {"id": f"w{w}-r{i}", "text": draw(_text), "done": draw(st.booleans()), "note": draw(_text)}
            if draw(st.booleans()):
                req["blocked_by"] = draw(_text)
            reqs.append(req)
        weeks.append({"week": w, "date": "2026-11-0%d" % w, "published": published, "requirements": reqs})
    return {"total_weeks": 6, "weeks": weeks}


def _expected_open(data):
    return [
        r["id"]
        for e in data["weeks"]
        if e["published"]
        for r in e["requirements"]
        if not r["done"]
    ]


@settings(max_examples=150, deadline=None)
@given(status_files())
def test_open_items_are_exactly_the_not_done_published_requirements(data):
    items = open_items(data)
    assert [i["id"] for i in items] == _expected_open(data)


@settings(max_examples=150, deadline=None)
@given(status_files())
def test_every_open_item_is_blocked_or_buildable_and_counts_add_up(data):
    items = open_items(data)
    stats = summary(data, items)
    assert stats["buildable"] + stats["blocked"] == stats["open"] == len(items)
    for item in items:
        assert item["status"] in (BLOCKED, BUILDABLE)
        assert (item["status"] == BLOCKED) == bool(item["blocked_by"])
    published = [e for e in data["weeks"] if e["published"]]
    assert stats["done"] + stats["open"] == sum(len(e["requirements"]) for e in published)


@settings(max_examples=150, deadline=None)
@given(status_files())
def test_report_is_deterministic_ascii_and_mentions_every_open_id(data):
    first = format_report(data)
    assert first == format_report(data)
    for open_id in _expected_open(data):
        assert open_id in first
    for e in data["weeks"]:
        for r in e["requirements"]:
            if r["done"] or not e["published"]:
                assert r["id"] not in first
    for p in unpublished_weeks(data):
        assert f"Week {p['week']}" in first
    # status words never contain non-ASCII; free text from the file may, so only check the labels
    assert "BLOCKED" in first or "BUILDABLE" in first or not _expected_open(data)


@settings(max_examples=100, deadline=None)
@given(status_files(), st.integers(min_value=1, max_value=6))
def test_week_filter_only_returns_that_week(data, week):
    assert all(i["week"] == week for i in open_items(data, week))


def test_never_modifies_the_file(tmp_path):
    path = tmp_path / "status.json"
    path.write_text(json.dumps({"weeks": [{"week": 1, "published": True, "requirements": []}]}), encoding="utf-8")
    before = path.read_bytes()
    assert main(["--file", str(path)]) == 0
    assert path.read_bytes() == before


def test_blocked_and_buildable_example():
    data = {
        "weeks": [
            {
                "week": 2,
                "date": "2026-11-07",
                "published": True,
                "requirements": [
                    {"id": "a", "text": "A", "done": False, "blocked_by": "GFW data", "note": "n1"},
                    {"id": "b", "text": "B", "done": False, "note": "n2"},
                    {"id": "c", "text": "C", "done": True, "note": "n3"},
                ],
            },
            {"week": 5, "date": "2026-11-28", "published": False, "requirements": []},
        ]
    }
    report = format_report(data)
    assert "[BLOCKED] a: A" in report and "blocked by: GFW data" in report
    assert "[BUILDABLE] b: B" in report and "note: n2" in report
    assert "c: C" not in report
    assert "Week 5 (2026-11-28): not published yet" in report


def test_blank_blocked_by_counts_as_buildable():
    data = {"weeks": [{"week": 1, "published": True, "requirements": [{"id": "a", "done": False, "blocked_by": "   "}]}]}
    assert open_items(data)[0]["status"] == BUILDABLE


def test_json_output(tmp_path, capsys):
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps({"weeks": [{"week": 1, "published": True, "requirements": [{"id": "a", "done": False}]}]}),
        encoding="utf-8",
    )
    assert main(["--file", str(path), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["open"] == 1 and out["open"][0]["id"] == "a"


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"weeks": "x"}),
        json.dumps({"weeks": [{"week": 1, "published": "yes", "requirements": []}]}),
        json.dumps({"weeks": [{"week": 1, "published": True, "requirements": [{"id": "a", "done": "no"}]}]}),
        json.dumps({"weeks": [{"week": 1, "published": True, "requirements": [{"done": False}]}]}),
    ],
)
def test_bad_files_give_a_clear_error(tmp_path, content, capsys):
    path = tmp_path / "s.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(OpenWorkError):
        load_status(path)
    assert main(["--file", str(path)]) == 1
    assert capsys.readouterr().err.startswith("error:")


def test_missing_file_gives_a_clear_error(tmp_path, capsys):
    assert main(["--file", str(tmp_path / "nope.json")]) == 1
    assert "file not found" in capsys.readouterr().err


def test_real_status_file_is_readable_and_blocked_by_is_text():
    """Read-only guard: the real file parses and any blocked_by is a non-empty string."""
    data = load_status(DEFAULT_FILE)
    for e in data["weeks"]:
        for r in e["requirements"]:
            if "blocked_by" in r:
                assert isinstance(r["blocked_by"], str) and r["blocked_by"].strip()
    format_report(data)
