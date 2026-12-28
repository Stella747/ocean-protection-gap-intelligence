"""Agent limits and token budget (spec knowledge-and-agent, task 3.5). In memory, per process.

    check(session, limits) -> None | "limit" | "budget"
    record(session, tokens)

A session is whatever id the client sends (or "anonymous"); the per-process daily
cap and the token budget are what actually bound cost.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

_lock = threading.Lock()
_session_calls: dict[str, deque] = defaultdict(deque)
_day = {"date": "", "calls": 0, "tokens": 0}


def _today(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def _roll(now: float) -> None:
    today = _today(now)
    if _day["date"] != today:
        _day.update(date=today, calls=0, tokens=0)


def reset() -> None:
    with _lock:
        _session_calls.clear()
        _day.update(date="", calls=0, tokens=0)


def check(session: str, limits: dict, now: float | None = None) -> str | None:
    now = time.time() if now is None else now
    with _lock:
        _roll(now)
        if _day["tokens"] >= limits["daily_token_budget"]:
            return "budget"
        if _day["calls"] >= limits["per_process_per_day"]:
            return "limit"
        calls = _session_calls[session]
        while calls and now - calls[0] > 3600:
            calls.popleft()
        if len(calls) >= limits["per_session_per_hour"]:
            return "limit"
    return None


def record(session: str, tokens: int, now: float | None = None) -> None:
    """Count one agent message and its tokens (call after a Bedrock call was made)."""
    now = time.time() if now is None else now
    with _lock:
        _roll(now)
        _day["calls"] += 1
        _day["tokens"] += max(0, int(tokens))
        _session_calls[session].append(now)


def tokens_today() -> int:
    with _lock:
        return _day["tokens"]
