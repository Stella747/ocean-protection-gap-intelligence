"""Multi-agent Ocean Intelligence API.

  POST /agents/ask       {"question": "...", "session_id": "...", "top_n": 5, "use_llm": true}
  GET  /agents           registered agents, intents, plans, LLM status
  GET  /agents/coverage  which risk factors have data right now
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.agents import orchestrator

router = APIRouter(prefix="/agents", tags=["agents"])


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=500)
    session_id: str | None = Field(None, max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    top_n: int = Field(5, ge=1, le=25)
    use_llm: bool = True
    # Current map filters and the last chat turns, as POST /api/chat takes them: used
    # when the question is a map/filter/query request answered by the team chat.
    # Unknown filter keys are dropped by backend.services.chat.sanitise_filters.
    filters: Any = None
    history: list[dict] | None = Field(None, max_length=12)
    # The region the user clicked (six public fields; sanitised by backend.services.chat.context).
    selected_region: Any = None


@router.post("/ask")
async def ask(req: AskRequest) -> dict:
    from backend.core.display_store import DisplayDataUnavailable

    try:
        return await orchestrator.ask(req.question, req.session_id, req.top_n, req.use_llm,
                                      filters=req.filters, history=req.history,
                                      selected_region=req.selected_region)
    except (FileNotFoundError, DisplayDataUnavailable) as exc:
        raise HTTPException(status_code=503, detail=f"data not built: {exc}")


@router.get("")
def list_agents() -> dict:
    return orchestrator.describe()


@router.get("/coverage")
async def data_coverage() -> dict:
    from backend.agents.data_collection import coverage, load_all
    import asyncio

    data = await asyncio.to_thread(load_all)
    return {"factors": coverage(data), "dataset_versions": data["versions"]}
