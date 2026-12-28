
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

GROUND_TRUTH_PATH = Path("data/processed/ground_truth.json")


class GroundTruthUnavailable(RuntimeError):
    """Raised when the ground-truth cache hasn't been built yet."""


def load_ground_truth() -> dict[str, Any]:
    """Cached by file mtime, so a refreshed dataset (scripts/refresh_pipeline.py)
    is picked up without a server restart."""
    if not GROUND_TRUTH_PATH.exists():
        raise GroundTruthUnavailable(
            f"{GROUND_TRUTH_PATH} not found - run "
            "'python scripts/build_data.py' first."
        )
    return _read_ground_truth(GROUND_TRUTH_PATH.stat().st_mtime)


@lru_cache(maxsize=1)
def _read_ground_truth(mtime: float) -> dict[str, Any]:
    return json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))


def list_countries() -> list[str]:
    return load_ground_truth()["countries"]


def country_summary(iso3: str) -> dict[str, Any] | None:
    data = load_ground_truth()
    iso3 = iso3.upper()
    if iso3 not in data["country_counts"]:
        return None
    poly = data["sources"]["wdpa_polygons"]
    point = data["sources"]["wdpa_points"]
    return {
        "iso3": iso3,
        "protected_area_count": data["country_counts"][iso3],
        "total_area_km2": round(
            poly["country_area_km2"].get(iso3, 0.0) + point["country_area_km2"].get(iso3, 0.0),
            2,
        ),
    }


def stats_summary() -> dict[str, Any]:
    data = load_ground_truth()
    sources = {
        "wdpa_polygons": data["sources"]["wdpa_polygons"]["record_count"],
        "wdpa_points": data["sources"]["wdpa_points"]["record_count"],
        "ebsa": data["sources"]["ebsa"]["record_count"],
        "imma": data["sources"]["imma"]["record_count"],
    }
    # Datasets released later (KBA from week 4, then ISRA ...) are added under their
    # lower-case id when the build has them (decision 24 Nov, docs/contracts.md 18),
    # so total_record_count and the breakdown agree. The keys above never change.
    for key, entry in data["sources"].items():
        if key not in sources:
            sources[key] = entry["record_count"]
    return {
        "generated_at": data["generated_at"],
        "total_record_count": data["totals"]["record_count"],
        "sources": sources,
        "country_count": len(data["countries"]),
    }


def quality_baseline() -> dict[str, Any]:
    data = load_ground_truth()
    return {
        "generated_at": data["generated_at"],
        "duplicate_record_count": data["totals"]["duplicate_site_id_count"],
        "invalid_geometry_count": data["totals"]["invalid_geometry_count"],
        "missing_required_field_count": (
            data["sources"]["wdpa_polygons"]["missing_name_count"]
            + data["sources"]["wdpa_polygons"]["missing_iso3_count"]
            + data["sources"]["wdpa_points"]["missing_name_count"]
            + data["sources"]["wdpa_points"]["missing_iso3_count"]
        ),
        "expected_record_count": data["totals"]["record_count"],
    }
