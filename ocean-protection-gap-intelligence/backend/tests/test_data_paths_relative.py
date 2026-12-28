"""The timeline and story readers must find their files from the working directory.

In the container the code runs from /app and the data lives in /srv/data/processed, with the app
started in /srv (Dockerfile). Paths built from __file__ pointed at /app/data/processed, so the live
site answered 503 "not been built" for /stats/timeline and /stats/story (7 Dec).
"""
import json
from pathlib import Path

import pytest

from backend.api.routes import story as story_route, timeline as timeline_route
from backend.services import story_stats, timeline_stats

TIMELINE = {"generated_at": "t", "week": 4, "years": [2000], "world": {"name": "w"},
            "countries": {"FJI": {"name": "Fiji"}}, "notes": []}
STORY = {"generated_at": "t", "week": 4, "priority": {"high": [], "medium": [], "low": []}, "notes": []}


def test_the_default_paths_are_relative_to_the_working_directory():
    assert not timeline_stats.TIMELINE_PATH.is_absolute() and not story_stats.STORY_PATH.is_absolute()
    assert timeline_stats.TIMELINE_PATH == Path("data/processed/timeline.json")
    assert story_stats.STORY_PATH == Path("data/processed/story.json")


def test_files_are_found_when_the_code_and_the_data_are_in_different_places(tmp_path, monkeypatch):
    """The container layout: the working directory holds data/processed, the code is elsewhere."""
    data = tmp_path / "srv" / "data" / "processed"
    data.mkdir(parents=True)
    (data / "timeline.json").write_text(json.dumps(TIMELINE), encoding="utf-8")
    (data / "story.json").write_text(json.dumps(STORY), encoding="utf-8")
    monkeypatch.chdir(tmp_path / "srv")
    assert timeline_route.get_timeline("FJI")["name"] == "Fiji"
    assert story_route.get_story()["week"] == 4


def test_a_working_directory_without_the_files_still_says_not_built(tmp_path, monkeypatch):
    from fastapi import HTTPException

    monkeypatch.chdir(tmp_path)
    for call in (lambda: timeline_route.get_timeline("FJI"), lambda: story_route.get_story()):
        with pytest.raises(HTTPException) as err:
            call()
        assert err.value.status_code == 503


def test_no_service_builds_its_data_path_from_its_own_location():
    """Any new reader of data/processed must use a working-directory path like the others."""
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for path in list((root / "services").glob("*.py")) + list((root / "api" / "routes").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "__file__" in text and "processed" in text and "config" not in text:
            offenders.append(path.name)
    assert offenders == []
