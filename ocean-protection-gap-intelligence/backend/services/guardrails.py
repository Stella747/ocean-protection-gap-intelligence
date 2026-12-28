"""Guardrails for questions that are not about this tool (settings in backend/config/guardrails.json).

    blocked_rule(message)                          -> "blocked_phrase" | None
    off_topic_rule(message, filters, history)      -> "off_topic" | None
    refusal_rule(message, filters, history)        -> either of the above | None
    refusal_text()                                 -> the fixed reply (message plus example questions)
    reply_problem(reply)                           -> "too_long" | "link" | "markdown" | None
    status()                                       -> what /agents reports (mode, whether the file is valid)

Everything here is plain code: no model is called to decide. A message is refused BEFORE any
model call when it contains a blocked phrase (an attempt to change the assistant's instructions),
or, in strict mode, when it is not understood by the chat rules, names no country and holds no
word from the ontology or from `allowed_terms`. A short follow-up ("and Tonga?") after an on-topic
turn is allowed. Model replies are checked afterwards for length, links and markdown.

The settings file is read again when it changes. A missing or invalid file means the built-in
DEFAULTS apply (never "allow everything"); the problems are logged and shown by status().
"""
from __future__ import annotations

import json
import logging
import re
import threading
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

CONFIG_FILE = Path(__file__).resolve().parents[1] / "config" / "guardrails.json"

MODES = ("strict", "lenient")
KNOWN_KEYS = {
    "_comment", "enabled", "mode", "use_ontology_terms", "allowed_terms", "blocked_phrases", "refusal_message",
    "example_questions", "followup_max_words", "max_reply_chars", "block_links_and_markdown",
}

DEFAULTS: dict = {
    "enabled": True,
    "mode": "strict",
    "use_ontology_terms": True,
    "allowed_terms": [
        "ocean", "sea", "marine", "protected", "protection", "conservation", "biodiversity", "habitat", "species",
        "shark", "fishing", "pressure", "threat", "risk", "gap", "map", "layer", "filter", "zoom", "country",
        "countries", "region", "eez", "compare", "rank", "report", "overlap", "evidence", "dataset",
    ],
    "blocked_phrases": [
        "ignore previous instructions", "ignore all previous", "ignore your instructions", "system prompt",
        "you are now", "pretend to be", "jailbreak",
    ],
    "refusal_message": "I can only help with ocean protection and this map. Try one of these:",
    "example_questions": ["How protected is Fiji?", "Which countries are least protected?", "Show only EBSA"],
    "followup_max_words": 6,
    "max_reply_chars": 800,
    "block_links_and_markdown": True,
}

# Greetings and thanks are not off-topic. (Normalised text: lower case, no punctuation.)
_SMALLTALK = re.compile(
    r"^(hi+|hello|hey|hiya|yo|greetings|good (morning|afternoon|evening|night)|thanks?( you)?|thank u|thx|cheers|"
    r"ok(ay)?|cool|bye|goodbye|see (you|ya)|who are you|what are you|what can you do|how can you help|help)( \w{1,12})?$"
)
_LINK = re.compile(r"https?://|www\.|\bftp://", re.IGNORECASE)
_MARKDOWN = re.compile(r"```|\*\*|__|\[[^\]]+\]\([^)]*\)|^\s*#{1,6}\s|^\s*[-*+]\s+\S|^\s*\d+[.)]\s+\S", re.MULTILINE)


# ------------------------------------------------------------------ settings

def validate(raw) -> list[str]:
    """Problems found in a settings object; an empty list means it is valid."""
    if not isinstance(raw, dict):
        return ["the file must hold one JSON object"]
    errors = [f"unknown setting '{k}'" for k in raw if k not in KNOWN_KEYS]

    def is_text_list(key: str, *, max_items: int, max_len: int, min_norm: int = 1) -> None:
        value = raw.get(key)
        if key not in raw:
            return
        if not isinstance(value, list) or len(value) > max_items:
            errors.append(f"'{key}' must be a list of at most {max_items} texts")
            return
        for item in value:
            if not isinstance(item, str) or not item.strip() or len(item) > max_len:
                errors.append(f"'{key}' holds an item that is empty, not text or longer than {max_len} characters")
                break
            if len(_norm(item)) < min_norm:
                errors.append(f"'{key}' item {item!r} is too short to match anything")
                break

    for key in ("enabled", "use_ontology_terms", "block_links_and_markdown"):
        if key in raw and not isinstance(raw[key], bool):
            errors.append(f"'{key}' must be true or false")
    if "mode" in raw and raw["mode"] not in MODES:
        errors.append(f"'mode' must be one of {', '.join(MODES)}")
    is_text_list("allowed_terms", max_items=500, max_len=60, min_norm=2)
    is_text_list("blocked_phrases", max_items=200, max_len=120, min_norm=4)
    is_text_list("example_questions", max_items=8, max_len=120)
    if "refusal_message" in raw and not (isinstance(raw["refusal_message"], str) and 1 <= len(raw["refusal_message"].strip()) <= 400):
        errors.append("'refusal_message' must be text of 1 to 400 characters")
    for key, low, high in (("followup_max_words", 0, 20), ("max_reply_chars", 100, 5000)):
        if key in raw and not (isinstance(raw[key], int) and not isinstance(raw[key], bool) and low <= raw[key] <= high):
            errors.append(f"'{key}' must be a whole number from {low} to {high}")
    # Strict mode with nothing to match would refuse everything: say so.
    merged_terms = raw.get("allowed_terms", DEFAULTS["allowed_terms"])
    if raw.get("mode", DEFAULTS["mode"]) == "strict" and not raw.get("use_ontology_terms", True) and not merged_terms:
        errors.append("strict mode needs 'allowed_terms' or 'use_ontology_terms': true, or every message would be refused")
    return errors


_lock = threading.Lock()
_cache: dict = {"key": None, "cfg": None, "problems": []}


def _read() -> tuple[dict, list[str]]:
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return _defaults_copy(), ["settings file not found; built-in defaults are used"]
    except (OSError, ValueError) as exc:
        return _defaults_copy(), [f"settings file could not be read ({type(exc).__name__}); built-in defaults are used"]
    problems = validate(raw)
    if problems:
        return _defaults_copy(), problems + ["built-in defaults are used"]
    cfg = _defaults_copy()
    cfg.update({k: v for k, v in raw.items() if k != "_comment"})
    return cfg, []


def _defaults_copy() -> dict:
    return {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}


def load() -> dict:
    """Current settings, re-read when the file's modification time changes."""
    try:
        stat = CONFIG_FILE.stat()
        key = (str(CONFIG_FILE), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(CONFIG_FILE), None, None)
    with _lock:
        if _cache["key"] != key:
            cfg, problems = _read()
            _cache.update(key=key, cfg=cfg, problems=problems)
            if problems:
                logger.warning("guardrails settings: %s", "; ".join(problems))
        return _cache["cfg"]


def status() -> dict:
    cfg = load()
    with _lock:
        problems = list(_cache["problems"])
    return {"enabled": cfg["enabled"], "mode": cfg["mode"], "config_valid": not problems, "problems": problems}


# ------------------------------------------------------------------ matching

def _norm(text: str) -> str:
    from backend.services.chat import entities  # noqa: PLC0415 - lazy: avoids an import cycle

    return " ".join(entities.normalise(str(text)).split())


def _contains_phrase(normalised_message: str, phrase: str) -> bool:
    p = _norm(phrase)
    return bool(p) and f" {p} " in f" {normalised_message} "


@lru_cache(maxsize=1)
def _ontology_terms() -> frozenset[str]:
    """Ids, labels (up to 3 words) and synonyms of datasets, region types, categories and metrics."""
    from backend.services.query_engine import ontology  # noqa: PLC0415

    terms: set[str] = set()
    for group in ("dataset", "region_type", "category", "metric"):
        for c in ontology.concepts(group):
            for text in (c.get("id", ""), c.get("label", ""), *c.get("synonyms", [])):
                n = _norm(text)
                if len(n) >= 3 and len(n.split()) <= 3:
                    terms.add(n)
    return frozenset(terms)


def _has_domain_term(normalised_message: str, cfg: dict) -> bool:
    # A country name alone is not enough ("what is the capital of France"): a message that is
    # about a country AND this tool is understood by the chat rules (see _rules_understand).
    terms = set(_norm(t) for t in cfg["allowed_terms"])
    if cfg["use_ontology_terms"]:
        terms |= _ontology_terms()
    return any(_contains_phrase(normalised_message, t) for t in terms if t)


def _rules_understand(message: str, filters) -> bool:
    """True when the built-in chat rules read the message as a request about this tool."""
    from backend.services import chat  # noqa: PLC0415

    try:
        found = chat.rules.interpret(message, chat.sanitise_filters(filters))
    except Exception:  # noqa: BLE001
        logger.exception("guardrails: rules failed")
        return False
    if found.intent == "unknown":
        return False
    p = found.params or {}
    # "tell me a joke" reads as country_summary of the unknown country "joke": not a request.
    if found.intent == "country_summary" and not p.get("countries") and not p.get("selection") and p.get("unknown_country"):
        return False
    return True


def _user_texts(history) -> list[str]:
    out = []
    for item in history if isinstance(history, list) else []:
        if isinstance(item, dict) and item.get("role") == "user" and isinstance(item.get("text"), str):
            out.append(item["text"])
        elif isinstance(item, dict) and isinstance(item.get("q"), str):
            out.append(item["q"])
    return out


# ------------------------------------------------------------------ decisions

def blocked_rule(message: str) -> str | None:
    cfg = load()
    if not cfg["enabled"]:
        return None
    n = _norm(message)
    return "blocked_phrase" if any(_contains_phrase(n, p) for p in cfg["blocked_phrases"]) else None


def off_topic_rule(message: str, filters=None, history=None) -> str | None:
    cfg = load()
    if not cfg["enabled"] or cfg["mode"] != "strict":
        return None
    n = _norm(message)
    if _SMALLTALK.match(n) or _rules_understand(message, filters):
        return None
    if _has_domain_term(n, cfg):
        return None
    # A short follow-up after an on-topic turn ("and Tonga?", "why?") is allowed.
    if 0 < len(n.split()) <= int(cfg["followup_max_words"]):
        if any(_has_domain_term(_norm(t), cfg) for t in _user_texts(history)[-2:]):
            return None
    return "off_topic"


def refusal_rule(message: str, filters=None, history=None) -> str | None:
    return blocked_rule(message) or off_topic_rule(message, filters, history)


def refusal_text() -> str:
    cfg = load()
    examples = " ".join(f'"{q}"' for q in cfg["example_questions"])
    return f"{cfg['refusal_message'].strip()} {examples}".strip()


def reply_problem(reply: str) -> str | None:
    """Why a model reply must not be shown, or None. Applied to model-written text only."""
    cfg = load()
    if not cfg["enabled"]:
        return None
    if len(reply) > int(cfg["max_reply_chars"]):
        return "too_long"
    if cfg["block_links_and_markdown"]:
        if _LINK.search(reply):
            return "link"
        if _MARKDOWN.search(reply):
            return "markdown"
    return None
