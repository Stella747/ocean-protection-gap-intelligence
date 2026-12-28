"""Tests for POST /api/chat (spec chat, task 1.4).

Validates: Requirements 5.3, 6.1, 6.2, 6.3, 6.6 of spec chat.

`httpx` (needed by FastAPI's TestClient) is not installed, so these tests call the
route function and the request model directly; FastAPI returns 422 exactly when the
model raises ValidationError. The real HTTP behaviour was checked once against a
temporary uvicorn (see spec chat, task 1.4).
"""
from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest
from pydantic import ValidationError

from backend.api.main import app
from backend.api.routes import chat as chat_route
from backend.api.routes.chat import ChatRequest, post_chat
from backend.services import chat
from backend.services.query_engine import data_access as da

ROOT = Path(__file__).resolve().parents[2]
needs_stats = pytest.mark.skipif(not (ROOT / "data" / "processed" / "country_stats.json").is_file(),
                                 reason="country_stats.json not built")
KEYS = {"reply", "intent", "commands", "offer", "table", "week", "tools", "imma_derived",
        "engine", "citations", "fallback_reason"}


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def ask(message, filters=None) -> dict:
    return post_chat(ChatRequest(message=message, filters=filters))


@needs_stats
def test_figure_question():
    r = ask("How protected is Fiji?")
    assert set(r) == KEYS and "indicative" in r["reply"]


def test_map_command_question_ignores_unknown_filter_keys():
    assert ask("zoom out", {"country": "FJI", "junk": 1})["commands"] == [{"action": "zoomBy", "delta": -1}]


@pytest.mark.parametrize("body", [{"message": ""}, {"message": "   "}, {"message": "x" * 501}, {}, {"message": 5}])
def test_bad_messages_are_rejected(body):
    with pytest.raises(ValidationError):
        ChatRequest(**body)


def test_limits_are_inclusive_and_trimmed():
    assert ChatRequest(message="  help  ").message == "help"
    assert ask("a" * 500)["reply"]


@pytest.mark.parametrize("filters", [None, "nope", 5, [], {"datasets": "WDPA"}, {"country": 7}, {"x": 1}])
def test_odd_filters_are_ignored(filters):
    assert ask("help", filters)["intent"] == "help"


def test_not_built_still_returns_commands():
    with mock.patch.object(da, "load_country_stats", side_effect=da.DataNotBuilt("missing")):
        figures = ask("How protected is Fiji?")
        filt = ask("show only EBSA")
    assert "cannot give figures" in figures["reply"]
    assert filt["commands"]


def test_disallowed_commands_are_dropped():
    bad = {"reply": "x", "intent": "help", "commands": [{"action": "deleteEverything"}],
           "offer": {"label": "Show", "commands": [{"action": "nope"}]}, "table": None, "week": None,
           "tools": [], "imma_derived": False}
    with mock.patch.object(chat, "answer", return_value=bad):
        r = ask("help")
    assert r["commands"] == [] and r["offer"] is None


def test_route_is_post_only_and_registered():
    methods = {(r.path, tuple(sorted(r.methods))) for r in app.routes if getattr(r, "path", "") == "/api/chat"}
    assert methods == {("/api/chat", ("POST",))}
    assert chat_route.router.routes[0].path == "/api/chat"
