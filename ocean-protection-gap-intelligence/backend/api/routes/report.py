"""GET /api/report - downloadable report of derived statistics (spec reports, task 2.2).

Query: countries (comma-separated ISO3 codes or names, 1 to 25), format (json or csv,
default json), gaps (true or false, default true).

Read-only: the Report is built from the Query_Engine Tools and nothing is written.
Error texts are fixed sentences (no path, no exception text). Statistics not built is
503 with a fixed sentence; unknown or ambiguous names, a wrong number of countries and
a bad format are 422. Gap data not built is not an error: the Report says so.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from backend.services.reports import formats
from backend.services.reports.builder import MAX_COUNTRIES, ReportError, build_report

router = APIRouter()
logger = logging.getLogger(__name__)

# Starlette adds "; charset=utf-8" to text/* types itself.
FORMATS = {"json": "application/json", "csv": "text/csv"}
NOT_BUILT_DETAIL = "Country statistics have not been built yet."
COUNT_DETAIL = f"Give between 1 and {MAX_COUNTRIES} countries."
FORMAT_DETAIL = "format must be json or csv."
INTERNAL_DETAIL = "The report could not be built."


def _fail(exc: ReportError) -> HTTPException:
    if exc.code == "not_built":
        return HTTPException(status_code=503, detail=NOT_BUILT_DETAIL)
    if exc.code == "internal":
        return HTTPException(status_code=500, detail=INTERNAL_DETAIL)
    detail = exc.message
    if exc.code == "ambiguous" and exc.candidates:
        detail += " Candidates: " + ", ".join(f"{c['name']} ({c['iso3']})" for c in exc.candidates[:5]) + "."
    return HTTPException(status_code=422, detail=detail)


@router.get("/api/report")
def get_report(
    countries: str | None = Query(None, description="Comma-separated ISO3 codes or names, 1 to 25"),
    format: str = Query("json", description="json or csv"),
    gaps: bool = Query(True, description="Include gap counts"),
) -> Response:
    if format not in FORMATS:
        raise HTTPException(status_code=422, detail=FORMAT_DETAIL)
    names = [c.strip() for c in (countries or "").split(",") if c.strip()]
    if not 1 <= len(names) <= MAX_COUNTRIES:
        raise HTTPException(status_code=422, detail=COUNT_DETAIL)
    try:
        report = build_report(names, gaps=gaps)
    except ReportError as exc:
        if exc.code == "internal":
            logger.error("report could not be built")
        raise _fail(exc) from None

    body = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8") if format == "json" else formats.to_csv(report)
    headers = {
        "Content-Disposition": f'attachment; filename="{formats.file_name(report, format)}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    return Response(content=body, media_type=FORMATS[format], headers=headers)
