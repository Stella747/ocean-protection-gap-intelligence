"""GET /stats/story. `httpx` is not installed, so the route function is called directly."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from backend.api.main import app
from backend.api.routes import story as route
from backend.services import story_stats as service

FILE = {
    "generated_at": "2026-12-07T00:00:00+00:00", "week": 4, "pressure_year": 2024,
    "priority": {"high": [{"iso3": "AAA"}], "medium": [{"iso3": "BBB"}], "low": []},
    "quadrants": {}, "movers": {}, "tour": {}, "notes": ["n"],
}


@pytest.fixture
def built(tmp_path, monkeypatch):
    path = tmp_path / "story.json"
    path.write_text(json.dumps(FILE), encoding="utf-8")
    monkeypatch.setattr(service, "STORY_PATH", path)
    return path


def test_route_is_registered():
    assert any(getattr(r, "path", None) == "/stats/story" for r in app.routes)


def test_everything_without_a_tier(built):
    body = route.get_story()
    assert set(body["priority"]) == {"high", "medium", "low"} and body["week"] == 4


@pytest.mark.parametrize("value", ["high", "HIGH", " high "])
def test_one_tier(built, value):
    body = route.get_story(value)
    assert set(body["priority"]) == {"high"} and body["priority"]["high"] == [{"iso3": "AAA"}]
    assert body["notes"] == ["n"]  # the caveats come with every answer


def test_unknown_tier_is_422(built):
    with pytest.raises(HTTPException) as err:
        route.get_story("extreme")
    assert err.value.status_code == 422


def test_missing_file_is_503(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "STORY_PATH", tmp_path / "nope.json")
    with pytest.raises(HTTPException) as err:
        route.get_story()
    assert err.value.status_code == 503 and "not been built" in err.value.detail
