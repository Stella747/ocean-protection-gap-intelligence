"""POST /api/chat - chat (spec chat, task 1.4; agent: spec knowledge-and-agent).

Body: {"message": str (1-500 characters after trimming), "filters": object (optional),
       "history": list (optional, agent only), "session": str (optional)}
Reply: {reply, intent, commands, offer, table, week, tools, imma_derived,
        engine ("rules" or "agent"), citations, fallback_reason}
The Bedrock agent is switched by backend/config/agent.json (on since 25 Nov); when it is off, cannot
be reached, or the guardrails refuse the message (backend/config/guardrails.json), the rules answer.

Read-only: nothing on the server changes. Only Commands whose action is in the
contract list (docs/contracts.md section 5) are returned; anything else is dropped
and logged. Unknown filter keys are ignored and invalid values treated as absent
(see backend.services.chat.sanitise_filters).
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, field_validator

from backend.services import chat
from backend.services.query_engine.map_tools import ACTIONS, validate_commands

router = APIRouter()
logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: str
    filters: Any = None
    history: Any = None  # last turns [{"role": "user"|"assistant", "text": str}]; used only by the agent
    session: str | None = None  # opaque client id for the agent's per-session limit
    selected_region: Any = None  # the clicked region, six public fields (backend.services.chat.context)

    @field_validator("message")
    @classmethod
    def message_length(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= chat.MAX_MESSAGE:
            raise ValueError(f"message must be 1 to {chat.MAX_MESSAGE} characters")
        return value


def _allowed(commands: list[dict]) -> list[dict]:
    """Keep only valid commands with an allowed action."""
    kept = [c for c in commands if isinstance(c, dict) and c.get("action") in ACTIONS]
    if len(kept) != len(commands) or validate_commands(kept):
        logger.error("chat produced a command that is not allowed; commands dropped")
        return []
    return kept


@router.post("/api/chat")
def post_chat(body: ChatRequest) -> dict:
    result = chat.answer_with_engine(body.message, body.filters, body.history, body.session,
                                      selected_region=body.selected_region)
    result["commands"] = _allowed(result["commands"])
    if result["offer"] and _allowed(result["offer"]["commands"]) != result["offer"]["commands"]:
        result["offer"] = None
    return result
