"""GET /layers/fishing - fishing pressure cells for the map (Global Fishing Watch).

See backend/services/fishing_grid.py for the resolutions and levels. Not graded; serves
the map's pressure layer (frontend/js/fishingLayer.js). 503 when not built, 422 for a
bad bbox.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from backend.services import fishing_grid as fg

router = APIRouter()


@router.get("/layers/fishing")
def get_fishing_layer(
    bbox: str | None = Query(None, description="west,south,east,north (required above zoom 3)"),
    zoom: int | None = Query(None, ge=0, le=22, description="Map zoom: picks 1, 0.5 or 0.1 degree cells"),
    include_low: bool = Query(False, description="Also return cells below the median (not pressured)"),
) -> dict:
    try:
        box = fg.parse_bbox(bbox)
        return fg.cells(box, zoom, include_low)
    except fg.FishingGridUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
