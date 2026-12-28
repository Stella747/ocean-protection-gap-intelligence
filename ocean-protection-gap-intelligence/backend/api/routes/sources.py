"""GET /sources - data source catalogue (state, release schedule, record counts).

Reads the Manifest on every request so a rebuild shows on refresh. Source
schedule comes from backend/config/sources.json. 503 detail strings are fixed;
the schedule path is only logged server-side.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException

from backend.services import sources as svc

router = APIRouter()
logger = logging.getLogger(__name__)

MISSING_DETAIL = "Build record not found - run 'python scripts/build_data.py' first"
INVALID_DETAIL = "Build record is not valid - run 'python scripts/build_data.py' first"
SCHEDULE_DETAIL = "Source schedule is not available"


def current_date() -> date:
    return datetime.now(timezone.utc).date()


@router.get("/sources")
def get_sources(today: date = Depends(current_date)) -> dict:
    # Module attribute looked up at call time so the path can be patched.
    path = svc.MANIFEST_PATH
    if not path.exists():
        raise HTTPException(status_code=503, detail=MISSING_DETAIL)
    try:
        manifest = svc.read_manifest(path)
    except svc.ManifestUnavailable:
        raise HTTPException(status_code=503, detail=INVALID_DETAIL) from None
    try:
        schedule = svc.load_schedule()
    except svc.ScheduleInvalid:
        logger.error("Source schedule invalid or unreadable: %s", svc.SCHEDULE_PATH)
        raise HTTPException(status_code=503, detail=SCHEDULE_DETAIL) from None
    return svc.build_catalogue(manifest, schedule, today)
