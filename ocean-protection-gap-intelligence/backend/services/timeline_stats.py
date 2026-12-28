"""Protection timeline figures: the reader for data/processed/timeline.json.

The file is built by scripts/build_timeline.py. It is read here by GET /stats/timeline
(backend/api/routes/timeline.py) and by the chat tool `protection_timeline`, so both give
the same numbers. Cached by modification time: a rebuilt file shows without a restart.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

# Relative to the working directory, like every other reader: in the container the code is in /app and the data in /srv/data/processed.
TIMELINE_PATH = Path("data/processed/timeline.json")
WORLD_WORDS = {"", "world", "global", "all"}
FILE_NAME = "data/processed/timeline.json"


class TimelineNotBuilt(Exception):
    """timeline.json does not exist (scripts/build_timeline.py has not been run)."""


@lru_cache(maxsize=1)
def _read(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_timeline() -> dict:
    path = TIMELINE_PATH
    if not path.exists():
        raise TimelineNotBuilt(path.name)
    return _read(str(path.resolve()), path.stat().st_mtime)


def is_world(country: str | None) -> bool:
    return (country or "").strip().lower() in WORLD_WORDS


def record_for(data: dict, country: str | None) -> tuple[str, dict] | None:
    """(code, record) for a country's ISO3 code or the world, or None when there is no such country."""
    if is_world(country):
        return "WORLD", data["world"]
    code = str(country).strip().upper()
    record = data["countries"].get(code)
    return (code, record) if record is not None else None


def index_for_year(years: list[int], year: int) -> int:
    """The checkpoint that holds `year`: the last one not after it (the first one for earlier years)."""
    best = 0
    for i, y in enumerate(years):
        if y <= year:
            best = i
    return best


def change_since(data: dict, record: dict, since: int | None) -> dict[str, Any]:
    """Share of national waters protected at the start year and at the latest year.

    `since` is matched to the checkpoint that holds it (decades before 1990, then every year)."""
    years = data["years"]
    last = len(years) - 1
    start = index_for_year(years, since) if since is not None else 0
    pct, km2 = record["pct_protected"], record["protected_km2"]
    return {
        "from_year": years[start],
        "to_year": years[last],
        "from_pct": pct[start],
        "to_pct": pct[last],
        "from_km2": km2[start],
        "to_km2": km2[last],
        "change_points": None if pct[start] is None or pct[last] is None else round(pct[last] - pct[start], 2),
        "unprotected_important_km2_from": record["unprotected_important_km2"][start],
        "unprotected_important_km2_to": record["unprotected_important_km2"][last],
        "important_km2": record["important_km2"],
        "undated_km2": record["undated_km2"],
        "before_first_year": since is not None and since < years[0],
    }
