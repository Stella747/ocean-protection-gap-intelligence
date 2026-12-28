"""Grounding_Check (spec knowledge-and-agent, requirement 4.1).

    ungrounded_numbers(reply, tool_results, user_message, extra=()) -> list[str]

Every number in a model reply must match a number in a Tool result of this
message (allowing the rounding the reply uses), a number in the user's message,
or a number passed in `extra` (the data week). An empty list means grounded.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?:\s*(?P<scale>thousand|million|billion)\b)?", re.IGNORECASE)
_SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
ROUND_FROM = 1000  # integers this large may be rounded to their trailing zeros ("about 12,000")
_LIST_MARKER = re.compile(r"^\s*(?:[-*]\s+)?\d+[.)]\s+", re.MULTILINE)
_EPS = 1e-9


def numbers_in(text: str) -> list[tuple[str, float, float]]:
    """Numbers in a text as (as written, value, rounding tolerance). List numbering such as '1.' is ignored.

    The tolerance is half a unit of the last digit written: "12.3" -> 0.05,
    "1.3 million" -> 50,000, "12,000" -> 500 (round numbers from ROUND_FROM up).
    """
    text = _LIST_MARKER.sub("", text or "")
    found = []
    for m in _NUMBER.finditer(text):
        raw = m.group(0).rstrip(",")
        number = raw[: m.start("scale") - m.start()].strip() if m.group("scale") else raw
        clean = number.replace(",", "").rstrip(",")
        try:
            value = float(clean)
        except ValueError:
            continue
        decimals = len(clean.split(".")[1]) if "." in clean else 0
        unit = 10.0 ** (-decimals)
        if m.group("scale"):
            scale = _SCALES[m.group("scale").lower()]
            value, unit = value * scale, unit * scale
        elif decimals == 0 and abs(value) >= ROUND_FROM:
            digits = clean.lstrip("-")
            zeros = len(digits) - len(digits.rstrip("0"))
            unit = 10.0 ** zeros
        found.append((raw, value, 0.5 * unit))
    return found


def collect_numbers(obj: Any, out: set[float] | None = None) -> set[float]:
    """Every number in a Tool result: numeric values, numbers in strings, and the length of each list."""
    out = set() if out is None else out
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, str):
        for _, value, _ in numbers_in(obj):
            out.add(value)
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        out.add(float(len(obj)))
        for v in obj:
            collect_numbers(v, out)
    return out


def _matches(value: float, half_unit: float, allowed: Iterable[float]) -> bool:
    tolerance = half_unit * (1 + 1e-9) + _EPS
    for a in allowed:
        if abs(a - value) <= tolerance:
            return True
        if abs(abs(a) - abs(value)) <= tolerance and a < 0 <= value:
            return True  # "5 points below" for -5
    return False


def ungrounded_numbers(reply: str, tool_results: Iterable[Any], user_message: str = "",
                       extra: Iterable[float] = ()) -> list[str]:
    allowed: set[float] = set(float(x) for x in extra if x is not None)
    for result in tool_results:
        collect_numbers(result, allowed)
    for _, value, _ in numbers_in(user_message):
        allowed.add(value)
    return [raw for raw, value, tol in numbers_in(reply) if not _matches(value, tol, allowed)]
