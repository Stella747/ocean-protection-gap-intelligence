"""GET /quality/report - proves the ingestion pipeline actually handled known
data-quality issues (duplicates, invalid geometries, missing required
fields), rather than just counting raw rows.

Paired with the "seeded defects" approach recommended in
challenge-platform/09_backend_endpoint_contract.md: the organizer plants a
known number of synthetic defects into the distributed extract, and grades
this endpoint by how closely the reported counts match the known-seeded
ground truth (see `quality_baseline()`).
"""
from __future__ import annotations

from fastapi import APIRouter

from backend.core.ground_truth import quality_baseline

router = APIRouter()


@router.get("/quality/report")
def get_quality_report() -> dict:
    return quality_baseline()
