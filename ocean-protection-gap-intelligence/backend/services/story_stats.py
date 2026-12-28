"""Story tables: the reader for data/processed/story.json (built by scripts/build_story.py).

Used by GET /stats/story and by the chat, so both give the same ranked lists. Cached by
modification time: a rebuilt file shows without a restart.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

# Relative to the working directory, like every other reader: in the container the code is in /app and the data in /srv/data/processed.
STORY_PATH = Path("data/processed/story.json")
TIERS = ("high", "medium", "low")
FILE_NAME = "data/processed/story.json"


class StoryNotBuilt(Exception):
    """story.json does not exist (scripts/build_story.py has not been run)."""


@lru_cache(maxsize=1)
def _read(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_story() -> dict:
    path = STORY_PATH
    if not path.exists():
        raise StoryNotBuilt(path.name)
    return _read(str(path.resolve()), path.stat().st_mtime)


def priority_rows(story: dict, tier: str, limit: int | None = None) -> list[dict]:
    rows = story["priority"].get(tier, [])
    return rows if limit is None else rows[: max(0, limit)]
