"""Country name <-> ISO3 lookup, shared by the country search endpoint (and,
later, the chat). Names come from pycountry (ISO 3166), plus a few common
aliases ISO doesn't use ("Russia", "South Korea", "UK", ...).

Matching only ever returns codes from the `known_codes` passed in, i.e.
countries the tool actually has data for.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Iterable

try:
    import pycountry
except ImportError:  # names degrade to bare codes; code search still works
    pycountry = None

# Everyday names that differ from every ISO 3166 name variant.
ALIASES: dict[str, str] = {
    "russia": "RUS",
    "south korea": "KOR",
    "korea": "KOR",
    "north korea": "PRK",
    "uk": "GBR",
    "britain": "GBR",
    "great britain": "GBR",
    "england": "GBR",
    "scotland": "GBR",
    "wales": "GBR",
    "usa": "USA",
    "us": "USA",
    "america": "USA",
    "united states of america": "USA",
    "vietnam": "VNM",
    "laos": "LAO",
    "syria": "SYR",
    "tanzania": "TZA",
    "turkey": "TUR",
    "ivory coast": "CIV",
    "cape verde": "CPV",
    "east timor": "TLS",
    "holland": "NLD",
    "the netherlands": "NLD",
    "czech republic": "CZE",
    "micronesia": "FSM",
    "palestine": "PSE",
    "dr congo": "COD",
    "drc": "COD",
    "democratic republic of congo": "COD",
    "republic of congo": "COG",
    "congo brazzaville": "COG",
    "brunei": "BRN",
    "taiwan": "TWN",
    "macedonia": "MKD",
    "swaziland": "SWZ",
    "burma": "MMR",
}

ALIASES.update({"high seas": "ABNJ", "abnj": "ABNJ"})

# Codes used by the source data that aren't ISO 3166 countries.
NON_ISO_NAMES: dict[str, str] = {
    "ABNJ": "Areas Beyond National Jurisdiction (high seas)",
}

MAX_CANDIDATES = 8


def normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation: 'Côte d’Ivoire' -> 'cote d ivoire'."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


@lru_cache(maxsize=512)
def _record(iso3: str):
    return pycountry.countries.get(alpha_3=iso3) if pycountry else None


def display_name(iso3: str) -> str:
    """Short everyday name: 'Bolivia', not 'Bolivia, Plurinational State of'.
    Falls back to the code for anything ISO 3166 doesn't know."""
    iso3 = iso3.upper()
    if iso3 in NON_ISO_NAMES:
        return NON_ISO_NAMES[iso3]
    rec = _record(iso3)
    if rec is None:
        return iso3
    return getattr(rec, "common_name", None) or rec.name


def _name_variants(iso3: str) -> set[str]:
    rec = _record(iso3)
    variants = {normalize(alias) for alias, code in ALIASES.items() if code == iso3}
    if rec is not None:
        for attr in ("name", "common_name", "official_name"):
            value = getattr(rec, attr, None)
            if value:
                variants.add(normalize(value))
    variants.add(normalize(display_name(iso3)))
    return {v for v in variants if v}


def country_options(known_codes: Iterable[str]) -> list[dict[str, str]]:
    """[{iso3, name}] sorted by name, for the search box's suggestions."""
    codes = {c.upper() for c in known_codes}
    return sorted(({"iso3": c, "name": display_name(c)} for c in codes), key=lambda o: o["name"])


def resolve(query: str, known_codes: Iterable[str]) -> dict:
    """Resolve free text to one country, or return candidates if ambiguous.

    Order (first hit wins):
      1. 'France (FRA)' - the format the suggestion list uses
      2. an ISO3 code ('fra')
      3. an exact name or alias ('france', 'Russia', 'Côte d'Ivoire')
      4. a single name starting with the text ('germ' -> DEU), 3+ chars
    Otherwise `match` is None and `candidates` lists names that start with
    (or else contain) the text.
    """
    codes = {c.upper() for c in known_codes}
    raw = (query or "").strip()
    result: dict = {"query": raw, "match": None, "candidates": [], "no_data": None}
    if not raw:
        return result

    def hit(code: str) -> dict:
        result["match"] = {"iso3": code, "name": display_name(code)}
        return result

    tagged = re.search(r"\(([A-Za-z]{3})\)\s*$", raw)
    if tagged and tagged.group(1).upper() in codes:
        return hit(tagged.group(1).upper())

    if raw.upper() in codes:
        return hit(raw.upper())

    q = normalize(raw)
    if not q:
        return result
    variants = {code: _name_variants(code) for code in codes}

    exact = [code for code, names in variants.items() if q in names]
    if len(exact) == 1:
        return hit(exact[0])

    prefix = sorted(code for code, names in variants.items() if any(n.startswith(q) for n in names))
    if len(prefix) == 1 and len(q) >= 3:
        return hit(prefix[0])

    pool = prefix or sorted(
        code for code, names in variants.items() if any(q in n for n in names)
    )
    result["candidates"] = sorted(
        ({"iso3": c, "name": display_name(c)} for c in pool), key=lambda o: o["name"]
    )[:MAX_CANDIDATES]
    if not result["candidates"]:
        result["no_data"] = _known_country_without_data(raw, q, codes)
    return result


def _known_country_without_data(raw: str, q: str, codes: set[str]) -> dict | None:
    """A real country we have no data for (e.g. landlocked Bolivia: no EEZ, no
    marine WDPA sites), so the UI can say so instead of 'no match'."""
    if pycountry is None:
        return None
    for rec in pycountry.countries:
        code = rec.alpha_3
        if code in codes:
            continue
        if raw.upper() == code or q in _name_variants(code):
            return {"iso3": code, "name": display_name(code)}
    return None
