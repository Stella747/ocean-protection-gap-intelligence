"""6 Dec grader run on the first release of week 5: the chat gave no reply in all 3 trials while the server CPU was at 99%.
Bedrock calls now give up quickly (the rules answer instead) and every chat question leaves one timing line in the app log.
Bedrock itself is never called here."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest

from backend.services import chat

ROOT = Path(__file__).resolve().parents[2]


def test_bedrock_calls_give_up_quickly_and_fall_back():
    cfg = json.loads((ROOT / "backend" / "config" / "agent.json").read_text(encoding="utf-8"))
    assert cfg["timeout_seconds"] <= 8
    client = (ROOT / "backend" / "services" / "chat" / "bedrock_client.py").read_text(encoding="utf-8")
    assert '"max_attempts": 1' in client
    llm = (ROOT / "backend" / "agents" / "llm.py").read_text(encoding="utf-8")
    assert "read_timeout=20" in llm and '"max_attempts": 2' in llm and "adaptive" not in re.sub(r"#.*", "", llm)


def test_each_chat_question_leaves_one_timing_line_in_the_app_log(caplog, monkeypatch):
    monkeypatch.setenv("CHAT_AGENT_ENABLED", "false")
    monkeypatch.setenv("OCEAN_LLM", "off")
    from backend.agents import orchestrator

    caplog.set_level(logging.INFO, logger="uvicorn.error")
    res = orchestrator.answer_map_chat("zoom to New Caledonia", {}, [], "t-log")
    assert res["commands"]
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("chat question handled")]
    assert len(lines) == 1 and "engine=rules" in lines[0] and re.search(r"ms=\d+", lines[0])


def test_map_commands_still_answer_without_the_agent(monkeypatch):
    from backend.services.chat import agent, agent_config

    cfg = dict(agent_config.load(), enabled=True)  # read once: the patched loader must not call itself
    monkeypatch.setattr(agent_config, "load", lambda: cfg)
    monkeypatch.setattr(agent, "run", lambda *a, **k: pytest.fail("the agent was called for a map command"))
    out = chat.answer_with_engine("zoom to New Caledonia", {}, [], "t-fast")
    assert out["engine"] == "rules" and out["commands"]

