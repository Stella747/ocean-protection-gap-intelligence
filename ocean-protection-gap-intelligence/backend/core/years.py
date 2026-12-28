"""Designation years for the protection timeline.

One rule for every source, so the map layers, the per-year table and the chat
agree: a usable year is a whole year from MIN_YEAR to MAX_YEAR. Anything else
(missing, 0 as WDPA writes "not reported", text, a future year) is None and is
counted as "year not recorded", never dropped and never guessed.
"""
from __future__ import annotations

import math
import re

MIN_YEAR = 1800
MAX_YEAR = 2026  # data release year; later values are typing errors
_DATE = re.compile(r"^\s*(\d{4})(?:[-/]\d{1,2}(?:[-/]\d{1,2})?)?\s*$")


def usable_year(value) -> int | None:
    """Year as an int, or None. Accepts 1998, 1998.0, "1998", "1998-06" and "1998-06-15"."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        if math.isnan(value) or value != int(value):
            return None
        year = int(value)
    elif isinstance(value, int):
        year = value
    elif isinstance(value, str):
        match = _DATE.match(value)
        if not match:
            return None
        year = int(match.group(1))
    else:
        return None
    return year if MIN_YEAR <= year <= MAX_YEAR else None
