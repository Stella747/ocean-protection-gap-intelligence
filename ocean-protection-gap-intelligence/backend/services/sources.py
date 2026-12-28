"""Data source catalogue: schedule file + Manifest -> list of source entries.

Pure logic, no FastAPI imports and no import of the registry (which pulls in
geopandas). Entries are built from named fields only; nothing from the
Manifest is passed through (no inputs, git_commit or weeks).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Sequence

from backend.core.schema import Dataset

MANIFEST_PATH = Path("data/processed/manifest.json")
SCHEDULE_PATH = Path(__file__).resolve().parents[1] / "config" / "sources.json"

SOURCE_STATES = ("available", "awaiting", "announced")


@dataclass(frozen=True)
class ScheduleRow:
    id: str
    label: str
    release_week: int | None
    release_date: date | None
    licence: str | None
    citation: str | None


class ManifestUnavailable(Exception):
    """Manifest missing, not JSON, or not a JSON object."""


class ScheduleInvalid(Exception):
    """The schedule config file is invalid (a deployment error)."""


def read_manifest(path: Path = MANIFEST_PATH) -> dict:
    """Read the Manifest. Messages are fixed strings: no path, no exception text."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        raise ManifestUnavailable("manifest unavailable") from None
    if not isinstance(data, dict):
        raise ManifestUnavailable("manifest unavailable")
    return data


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _opt_text(value: object) -> bool:
    return value is None or isinstance(value, str)


def _parse_schedule(path: Path) -> tuple[ScheduleRow, ...]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        raise ScheduleInvalid("schedule unavailable") from None

    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list) or not sources:
        raise ScheduleInvalid("schedule unavailable")

    rows: list[ScheduleRow] = []
    seen: set[str] = set()
    for item in sources:
        if not isinstance(item, dict):
            raise ScheduleInvalid("schedule unavailable")
        ds_id = item.get("id")
        label = item.get("label")
        week = item.get("release_week")
        raw_date = item.get("release_date")
        licence = item.get("licence")
        citation = item.get("citation")

        if not isinstance(ds_id, str) or ds_id not in Dataset.REGION_TYPE or ds_id in seen:
            raise ScheduleInvalid("schedule unavailable")
        if not isinstance(label, str) or not label:
            raise ScheduleInvalid("schedule unavailable")
        if week is not None and not (_is_int(week) and 1 <= week <= 6):
            raise ScheduleInvalid("schedule unavailable")
        release_date: date | None = None
        if raw_date is not None:
            if not isinstance(raw_date, str) or len(raw_date) != 10:
                raise ScheduleInvalid("schedule unavailable")
            try:
                release_date = date.fromisoformat(raw_date)
            except ValueError:
                raise ScheduleInvalid("schedule unavailable") from None
        if (week is None) != (release_date is None):
            raise ScheduleInvalid("schedule unavailable")
        if not _opt_text(licence) or not _opt_text(citation):
            raise ScheduleInvalid("schedule unavailable")

        seen.add(ds_id)
        rows.append(ScheduleRow(ds_id, label, week, release_date, licence, citation))
    return tuple(rows)


@lru_cache(maxsize=1)
def _default_schedule() -> tuple[ScheduleRow, ...]:
    # lru_cache does not store raised exceptions, so errors are never cached.
    return _parse_schedule(SCHEDULE_PATH)


def load_schedule(path: Path = SCHEDULE_PATH) -> tuple[ScheduleRow, ...]:
    """Load and validate the schedule. Cached only for the default path."""
    if path == SCHEDULE_PATH:
        return _default_schedule()
    return _parse_schedule(path)


load_schedule.cache_clear = _default_schedule.cache_clear  # type: ignore[attr-defined]


def state_for(manifest_entry: object, release_date: date | None, today: date) -> str:
    if (
        isinstance(manifest_entry, dict)
        and manifest_entry.get("status") == "loaded"
        and _is_int(manifest_entry.get("rows"))
        and manifest_entry["rows"] > 0
    ):
        return "available"
    if release_date is None or release_date <= today:
        return "awaiting"
    return "announced"


def build_catalogue(manifest: dict, schedule: Sequence[ScheduleRow], today: date) -> dict:
    datasets = manifest.get("datasets") if isinstance(manifest, dict) else None
    if not isinstance(datasets, dict):
        datasets = {}

    sources = []
    for row in schedule:
        entry = datasets.get(row.id)
        state = state_for(entry, row.release_date, today)
        sources.append(
            {
                "id": row.id,
                "label": row.label,
                "region_type": Dataset.REGION_TYPE[row.id],
                "release_week": row.release_week,
                "release_date": row.release_date.isoformat() if row.release_date else None,
                "state": state,
                "record_count": entry["rows"] if state == "available" else None,
                "licence": row.licence,
                "citation": row.citation,
            }
        )
    sources.sort(key=lambda s: (s["release_week"] is None, s["release_week"] or 0, s["id"]))

    built_at = manifest.get("built_at") if isinstance(manifest, dict) else None
    return {
        "built_at": built_at if isinstance(built_at, str) else None,
        "sources": sources,
    }
