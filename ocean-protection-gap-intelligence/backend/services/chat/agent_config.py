"""Agent settings: backend/config/agent.json plus environment overrides (spec knowledge-and-agent, task 3.2).

Overrides: CHAT_AGENT_ENABLED (true/false), CHAT_AGENT_MODEL_ID, CHAT_KB_ID.
No credential is read here: AWS credentials come from the standard credential chain.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
CONFIG_FILE = CONFIG_DIR / "agent.json"
PROMPT_FILE = CONFIG_DIR / "agent_prompt.md"

DEFAULTS: dict = {
    "enabled": False, "region": "eu-west-3", "model_id": "eu.amazon.nova-micro-v1:0", "kb_id": "",
    "temperature": 0, "max_output_tokens": 600, "max_tool_calls": 4, "timeout_seconds": 15,
    "max_input_tokens": 8000, "history_turns": 6, "allow_imma_derived": False, "debug_log_messages": False,
    "limits": {"per_session_per_hour": 30, "per_process_per_day": 500, "daily_token_budget": 200000},
}
_TRUE = {"1", "true", "yes", "on"}


def load() -> dict:
    """Settings with defaults filled in. A missing or broken file means the agent is off."""
    cfg = {**DEFAULTS, "limits": dict(DEFAULTS["limits"])}
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, value in raw.items():
                if key == "limits" and isinstance(value, dict):
                    cfg["limits"].update(value)
                elif key in DEFAULTS:
                    cfg[key] = value
    except (OSError, ValueError):
        cfg["enabled"] = False
    env = os.environ
    if "CHAT_AGENT_ENABLED" in env:
        cfg["enabled"] = env["CHAT_AGENT_ENABLED"].strip().lower() in _TRUE
    if env.get("CHAT_AGENT_MODEL_ID"):
        cfg["model_id"] = env["CHAT_AGENT_MODEL_ID"].strip()
    if env.get("CHAT_KB_ID"):
        cfg["kb_id"] = env["CHAT_KB_ID"].strip()
    return cfg


def system_prompt() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8")
