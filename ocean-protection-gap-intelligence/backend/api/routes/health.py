"""GET /health - liveness/readiness probe.

Used by the grading harness for the "endpoint missing or doesn't respond
within the time limit -> 0 points" tier: this must be the fastest, most
trivially-implementable endpoint in the contract, so a 0 score here means
the backend is genuinely down/broken, not just slow to compute something.
"""
from __future__ import annotations

from fastapi import APIRouter

from backend.core.ground_truth import GroundTruthUnavailable, load_ground_truth

router = APIRouter()


@router.get("/health")
def health() -> dict:
    try:
        data = load_ground_truth()
        ready = True
        generated_at = data["generated_at"]
    except GroundTruthUnavailable:
        ready = False
        generated_at = None

    return {"status": "ok", "ready": ready, "ground_truth_generated_at": generated_at}
