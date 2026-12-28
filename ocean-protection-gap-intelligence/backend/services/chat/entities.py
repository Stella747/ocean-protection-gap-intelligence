"""Entity finding for the rule-based chat (spec .kiro/specs/chat, design "Entities").

Finds countries, datasets, categories, numeric conditions, counts and
directions in a message. Standard library plus pandas (already a dependency)
for reading the country names; no text is ever evaluated. Dataset, category and
metric words come from the ontology (backend/config/ontology.json); the chat's
own lists (comparators, directions, country aliases, examples) are in
backend/config/chat.json.

Country names come from data/processed/eez.parquet (always shipped: sovereign
and territory names) and, when built, country_stats.json (the names the
country panel shows). Territories resolve to their sovereign, with a note.
ISO3 codes count only when typed in capitals, because lower-case codes clash
with English words ("can" = CAN, "pan" = PAN, "are" = ARE).
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pandas as pd

from backend.services.query_engine import ontology

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "chat.json"
EEZ_PATH = Path("data/processed/eez.parquet")
STATS_PATH = Path("data/processed/country_stats.json")

DATASET_IDS = ontology.ids("dataset")  # agrees with backend/core/schema.py (scripts/check_ontology.py)
PCT_FIELDS = set(ontology.metrics(unit="percent"))
MAX_COUNT = 20


def normalise(text: str) -> str:
    """Lower case, accents removed, punctuation and hyphens to spaces.

    Keeps digits, decimal points between digits, '%' and the comparison
    signs < > =, so '10.5%' and '<=' survive.
    """
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = text.replace("%", " % ").replace("<=", " <= ").replace(">=", " >= ")
    text = re.sub(r"(?<![<>])([<>=])(?!=)", r" \1 ", text)
    text = re.sub(r"[^a-z0-9.%<>= ]+", " ", text)
    text = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=1)
def config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


@dataclass
class CountryIndex:
    """Phrase (normalised) to ISO3 code(s), plus display names."""

    phrases: dict[str, list[str]] = field(default_factory=dict)  # phrase -> sovereign codes
    territory_of: dict[str, str] = field(default_factory=dict)  # territory code -> sovereign
    territory_phrases: dict[str, str] = field(default_factory=dict)  # phrase -> territory code
    names: dict[str, str] = field(default_factory=dict)  # sovereign code -> display name
    territory_names: dict[str, str] = field(default_factory=dict)  # territory code -> name
    max_len: int = 1

    def add(self, phrase: str, codes: list[str]) -> None:
        key = normalise(phrase)
        if not key:
            return
        current = self.phrases.setdefault(key, [])
        for c in codes:
            if c not in current:
                current.append(c)
        self.max_len = max(self.max_len, len(key.split()))


def _read_eez() -> pd.DataFrame:
    cols = ["SOVEREIGN1", "ISO_SOV1", "TERRITORY1", "ISO_TER1"]
    if not EEZ_PATH.exists():
        return pd.DataFrame(columns=cols)
    return pd.read_parquet(EEZ_PATH, columns=cols)


@lru_cache(maxsize=1)
def country_index() -> CountryIndex:
    """Built once per process (restart after a rebuild, like the data routes)."""
    idx = CountryIndex()
    eez = _read_eez()
    for row in eez.itertuples(index=False):
        sov, sov_name = row.ISO_SOV1, row.SOVEREIGN1
        if isinstance(sov, str) and len(sov) == 3:
            idx.names.setdefault(sov, str(sov_name))
            idx.add(str(sov_name), [sov])
        ter, ter_name = row.ISO_TER1, row.TERRITORY1
        if isinstance(ter, str) and len(ter) == 3 and isinstance(sov, str) and ter != sov:
            idx.territory_of[ter] = sov
            if isinstance(ter_name, str):
                idx.territory_names[ter] = ter_name
                key = normalise(ter_name)
                if key and key not in idx.phrases:
                    idx.territory_phrases[key] = ter
                    idx.max_len = max(idx.max_len, len(key.split()))
    if STATS_PATH.exists():
        stats = json.loads(STATS_PATH.read_text(encoding="utf-8")).get("countries", {})
        for code, entry in stats.items():
            if entry.get("name"):
                idx.names[code] = entry["name"]  # the panel's name wins for display
                idx.add(entry["name"], [code])
    for alias, target in config().get("country_aliases", {}).items():
        idx.add(alias, target if isinstance(target, list) else [target])
    # A territory phrase that equals a sovereign phrase is dropped (sovereign wins).
    for key in list(idx.territory_phrases):
        if key in idx.phrases:
            del idx.territory_phrases[key]
    return idx


@dataclass
class CountryMatch:
    codes: list[str]  # one code, or several when ambiguous
    text: str  # the words matched, normalised
    start: int  # token position
    end: int
    territory: str | None = None  # territory code when the user named a territory

    @property
    def ambiguous(self) -> bool:
        return len(self.codes) > 1


def _spans_free(taken: list[bool], start: int, end: int) -> bool:
    return not any(taken[start:end])


def find_countries(message: str, tokens: list[str] | None = None) -> list[CountryMatch]:
    """Countries in order of appearance; longest phrase wins, spans never overlap."""
    idx = country_index()
    tokens = tokens if tokens is not None else normalise(message).split()
    taken = [False] * len(tokens)
    found: list[CountryMatch] = []
    for length in range(min(idx.max_len, len(tokens)), 0, -1):
        for start in range(0, len(tokens) - length + 1):
            end = start + length
            if not _spans_free(taken, start, end):
                continue
            phrase = " ".join(tokens[start:end])
            if phrase in idx.phrases:
                found.append(CountryMatch(list(idx.phrases[phrase]), phrase, start, end))
            elif phrase in idx.territory_phrases:
                ter = idx.territory_phrases[phrase]
                found.append(CountryMatch([idx.territory_of[ter]], phrase, start, end, territory=ter))
            else:
                continue
            for i in range(start, end):
                taken[i] = True
    # Capital ISO3 codes in the original text (dataset ids excluded). Skipped
    # when the message is mostly capitals, where "ARE" or "CAN" are just words.
    letters = [ch for ch in message if ch.isalpha()]
    shouting = bool(letters) and sum(ch.isupper() for ch in letters) > 0.6 * len(letters)
    for m in ([] if shouting else re.finditer(r"\b[A-Z]{3}\b", message)):
        code = m.group(0)
        if code in DATASET_IDS or code in {"EEZ", "MPA"}:
            continue
        if any(code in c.codes or c.territory == code for c in found):
            continue
        pos = len(normalise(message[: m.start()]).split())
        if code in idx.names:
            found.append(CountryMatch([code], code.lower(), pos, pos + 1))
        elif code in idx.territory_of:
            found.append(CountryMatch([idx.territory_of[code]], code.lower(), pos, pos + 1, territory=code))
    found.sort(key=lambda c: c.start)
    return found


def close_countries(fragment: str, n: int = 5) -> list[tuple[str, str]]:
    """Up to n (code, name) pairs whose names look like `fragment` (cutoff 0.75)."""
    idx = country_index()
    key = normalise(fragment)
    if not key:
        return []
    by_phrase = {normalise(name): code for code, name in idx.names.items()}
    hits = difflib.get_close_matches(key, list(by_phrase), n=n, cutoff=0.75)
    if not hits:  # try single words against the first word of each name
        firsts = {}
        for phrase, code in by_phrase.items():
            firsts.setdefault(phrase.split()[0], code)
        for word in key.split():
            for h in difflib.get_close_matches(word, list(firsts), n=n, cutoff=0.75):
                hits.append(next(p for p, c in by_phrase.items() if c == firsts[h]))
    out, seen = [], set()
    for phrase in hits:
        code = by_phrase[phrase]
        if code not in seen:
            seen.add(code)
            out.append((code, idx.names[code]))
    return out[:n]


def _phrase_matches(tokens: list[str], table: dict[str, str]) -> list[tuple[int, int, str]]:
    """(start, end, value) for the longest non-overlapping phrases of `table`."""
    keyed = {normalise(k): v for k, v in table.items()}
    max_len = max((len(k.split()) for k in keyed), default=1)
    taken = [False] * len(tokens)
    out = []
    for length in range(min(max_len, len(tokens)), 0, -1):
        for start in range(0, len(tokens) - length + 1):
            end = start + length
            if any(taken[start:end]):
                continue
            phrase = " ".join(tokens[start:end])
            if phrase in keyed:
                out.append((start, end, keyed[phrase]))
                for i in range(start, end):
                    taken[i] = True
    return sorted(out)


OECM_WORDS = {"oecm", "oecms"}
MPA_WORDS = {"mpa", "mpas"}


def find_wdpa_layers(tokens: list[str]) -> list[str]:
    """Which part of WDPA the words name: ["MPA"], ["OECM"], both, or [] (WDPA as a whole)."""
    text = " ".join(tokens)
    out: list[str] = []
    if MPA_WORDS & set(tokens) or "marine protected area" in text:
        out.append("MPA")
    if OECM_WORDS & set(tokens) or "other effective" in text:
        out.append("OECM")
    return out


def find_datasets(tokens: list[str]) -> list[str]:
    """Dataset ids in order of appearance, no repeats."""
    table = {d.lower(): d for d in DATASET_IDS}
    table.update(ontology.synonym_table("dataset"))
    out: list[str] = []
    for _, _, ds in _phrase_matches(tokens, table):
        if ds not in out:
            out.append(ds)
    return out


def find_categories(tokens: list[str]) -> list[str]:
    out: list[str] = []
    for _, _, cat in _phrase_matches(tokens, ontology.category_to_region_type()):
        if cat not in out:
            out.append(cat)
    return out


def find_directions(tokens: list[str]) -> list[str]:
    table = config().get("directions", {})
    return [table[t] for t in tokens if t in table]


@dataclass
class Condition:
    field: str
    op: str
    value: float

    def text(self) -> str:
        words = {"<": "below", "<=": "at most", ">": "above", ">=": "at least", "=": "exactly"}
        return f"{words[self.op]} {self.value:g}%"


NUMBER = re.compile(r"^\d+(?:\.\d+)?$")


def _metric_in(words: list[str]) -> str | None:
    table = ontology.synonym_table("metric")
    # Priority: highly > important > unprotected > protected, whatever the order.
    hits = {table[w] for w in words if w in table}
    for f in ("pct_highly_protected", "pct_important_protected", "pct_unprotected", "pct_protected"):
        if f in hits:
            return f
    return None


def find_conditions(tokens: list[str], default_field: str = "pct_protected") -> tuple[list[Condition], list[str]]:
    """Numeric conditions and problems found ("percentages run from 0 to 100").

    A condition is a comparator phrase followed by a number (and optional %).
    "between A and B" gives >= A and <= B. The field comes from metric words
    after the number (up to the next comparator or 4 words), else before the
    comparator (back to the previous condition, up to 6 words), else the default.
    """
    comps = _phrase_matches(tokens, config().get("comparators", {}))
    raw: list[tuple[int, int, str, float]] = []  # (start, end, op, value)
    for start, end, op in comps:
        j = end
        if j < len(tokens) and NUMBER.match(tokens[j]):
            raw.append((start, j + 1, op, float(tokens[j])))
    for i, tok in enumerate(tokens[:-3]):
        if tok == "between" and NUMBER.match(tokens[i + 1]) and tokens[i + 2] == "and" and NUMBER.match(tokens[i + 3]):
            lo, hi = sorted((float(tokens[i + 1]), float(tokens[i + 3])))
            raw.append((i, i + 4, ">=", lo))
            raw.append((i, i + 4, "<=", hi))
    raw.sort()
    conditions: list[Condition] = []
    problems: list[str] = []
    prev_end = 0
    for k, (start, end, op, value) in enumerate(raw):
        stop = len(tokens)
        for later in raw[k + 1:]:
            if later[0] >= end:
                stop = later[0]
                break
        after = [t for t in tokens[end:min(stop, end + 4)] if t != "%"]
        before = tokens[max(prev_end, start - 6):start]
        fld = _metric_in(after) or _metric_in(before) or default_field
        if fld in PCT_FIELDS and not 0 <= value <= 100:
            problems.append(f"{value:g} is not a percentage (percentages run from 0 to 100)")
        else:
            conditions.append(Condition(fld, op, value))
        prev_end = end
    return conditions, problems


def find_count(tokens: list[str]) -> int | None:
    """'top 5', 'bottom 3', 'first 10', '5 countries'; clamped to 1..20."""
    for i, tok in enumerate(tokens):
        if tok in {"top", "bottom", "first", "last"} and i + 1 < len(tokens) and tokens[i + 1].isdigit():
            return max(1, min(MAX_COUNT, int(tokens[i + 1])))
        if tok.isdigit() and i + 1 < len(tokens) and tokens[i + 1] in {"countries", "country", "nations", "areas", "gaps", "sites", "regions"}:
            return max(1, min(MAX_COUNT, int(tok)))
    return None


@dataclass
class Entities:
    tokens: list[str]
    countries: list[CountryMatch]
    datasets: list[str]
    categories: list[str]
    conditions: list[Condition]
    problems: list[str]
    count: int | None
    directions: list[str]
    numbers: list[float]
    quoted: str | None


def extract(message: str, default_field: str = "pct_protected") -> Entities:
    tokens = normalise(message).split()
    conditions, problems = find_conditions(tokens, default_field)
    # Double quotes anywhere; single quotes only at word edges, so "Fiji's"
    # and "Tonga's" are not read as a quoted name.
    quoted = re.search(r"[\"\u201c]([^\"\u201d]{1,100})[\"\u201d]", message) or re.search(
        r"(?:^|\s)['\u2018]([^'\u2019]{1,100})['\u2019](?=\s|$|[?.!,])", message
    )
    return Entities(
        tokens=tokens,
        countries=find_countries(message, tokens),
        datasets=find_datasets(tokens),
        categories=find_categories(tokens),
        conditions=conditions,
        problems=problems,
        count=find_count(tokens),
        directions=find_directions(tokens),
        numbers=[float(t) for t in tokens if NUMBER.match(t)],
        quoted=quoted.group(1).strip() if quoted else None,
    )
