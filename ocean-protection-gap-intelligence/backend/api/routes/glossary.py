"""GET /glossary - plain-language definitions of the datasets, region types, filters and figures.

Built from backend/config/ontology.json by backend.services.glossary (read once per
process, like the other config files). 503 with a fixed message if the file cannot be
read; the reason is only logged server-side.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from backend.services import glossary as svc

router = APIRouter()
logger = logging.getLogger(__name__)

UNAVAILABLE_DETAIL = "The glossary is not available."


@router.get("/glossary")
def get_glossary() -> dict:
    try:
        return svc.build_glossary()
    except svc.GlossaryUnavailable as exc:
        logger.error("Glossary could not be built: %s", exc)
        raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
