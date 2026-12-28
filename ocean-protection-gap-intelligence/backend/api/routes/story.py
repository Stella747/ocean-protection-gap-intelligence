"""GET /stats/story - where protection matters most, who is moving, and the tour's facts.

Reads data/processed/story.json (scripts/build_story.py), which only reorders figures already in
country_stats.json and timeline.json. Optional `pressure` (high, medium, low) returns that tier's
priority list alone; without it all three tiers come back. 503 when not built, 422 for an unknown
tier. Nothing is computed per request.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend.services import story_stats as ss

router = APIRouter()


@router.get("/stats/story")
def get_story(pressure: str = "") -> dict:
    try:
        story = ss.load_story()
    except ss.StoryNotBuilt:
        raise HTTPException(status_code=503, detail="The story tables have not been built yet.") from None
    tier = pressure.strip().lower()
    if not tier:
        return story
    if tier not in ss.TIERS:
        raise HTTPException(status_code=422, detail="pressure must be high, medium or low")
    return {**story, "priority": {tier: story["priority"][tier]}}
