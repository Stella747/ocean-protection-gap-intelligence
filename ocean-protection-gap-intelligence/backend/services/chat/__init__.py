"""Rule-based chat (spec .kiro/specs/chat).

    answer(message, filters=None) -> dict   (the ChatResponse of docs/contracts.md section 6)

The Rule_Interpreter (rules.py) picks an Intent, the responder (responder.py) runs
it through the Query_Engine tools and words the result. A model-based interpreter
can replace `interpret` later: it only has to return the same Interpretation.
"""
from __future__ import annotations

import re

from backend.services import guardrails
from backend.services.chat import context, responder, rules

MAX_MESSAGE = 500
_ISO3 = re.compile(r"^[A-Za-z]{3}$")


def _strings(value) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return [x.strip() for x in value if x.strip()]
    return None


def sanitise_filters(filters) -> dict:
    """Keep the known filter keys with valid values; unknown keys are ignored and invalid values treated as absent."""
    if not isinstance(filters, dict):
        return {}
    out: dict = {}
    for key in ("datasets", "categories", "gapTypes"):
        value = _strings(filters.get(key))
        if value is not None:
            out[key] = value
    country = filters.get("country")
    if isinstance(country, str) and _ISO3.match(country.strip()):
        out["country"] = country.strip().upper()
    if isinstance(filters.get("nameQuery"), str):
        out["nameQuery"] = filters["nameQuery"][:100]
    if isinstance(filters.get("gapsMode"), bool):
        out["gapsMode"] = filters["gapsMode"]
    # Several countries selected, and the name of a custom region defined in chat (26 Nov).
    countries = _strings(filters.get("countries"))
    if countries is not None:
        codes = [c.upper() for c in countries if _ISO3.match(c)][:25]
        if codes:
            out["countries"] = codes
    name = filters.get("regionName")
    if isinstance(name, str) and name.strip() and out.get("countries"):
        out["regionName"] = name.strip()[:60]
    return out


# Intents that only move the map or change the filters: the rules answer these without the model.
# Not here: show_gaps and the questions about figures, where the agent's wording is richer.
RULES_FIRST = frozenset({
    "zoom_country", "zoom_world", "zoom_by", "pan", "select_country",
    "clear_filters", "filter_datasets", "filter_category", "filter_name",
    # A custom region ("the Pacific region covers the EEZs of Fiji, Papua New Guinea and the Solomon
    # Islands") and showing it again: 5 Dec evaluation, 3 of 3 trials saw no reply and no map change
    # when the agent answered (app log: engine=agent, 1.5 s, 200); the rules select and highlight the
    # countries and name the region.
    "define_region", "show_region",
    # Gaps on or off, with the matching counts in the reply ("show unprotected KBAs in Fiji"): one
    # deterministic answer that always carries the map commands (5 Dec evaluation, second run).
    "show_gaps",
})


def uses_selected_region(message: str, filters=None, selected_region=None) -> bool:
    """True when a question about "this region" should be answered from the clicked region: one was
    clicked, or there is no country to talk about instead. 5 Dec evaluation: with France selected
    (and no region clicked) "Tell me about this region - what percentage of France's waters are
    protected?" got "No region is selected"; such a question goes to the country rules now."""
    if not context.asks_about_selected_region(message):
        return False
    if context.sanitise_selected_region(selected_region):
        return True
    from backend.services.chat import entities

    return not (sanitise_filters(filters).get("country") or entities.extract(message).countries)


def answer(message: str, filters=None, selected_region=None) -> dict:
    """Answer one message with the rules. The caller checks the message length (the API returns 422).

    A question about "the selected region" is answered from the sanitised `selected_region` only
    (see uses_selected_region for when a selected or named country answers it instead)."""
    if uses_selected_region(message, filters, selected_region):
        return context.selected_region_reply(context.sanitise_selected_region(selected_region))
    clean = sanitise_filters(filters)
    interpretation = rules.interpret(message, clean)
    return responder.respond(interpretation, clean)


def answer_with_engine(message: str, filters=None, history=None, session: str | None = None,
                       selected_region=None) -> dict:
    """Answer with the Bedrock agent when it is enabled and allowed, else with the rules.

    Adds `engine` ("agent" or "rules"), `citations` (list) and `fallback_reason`
    (why the rules answered: disabled, limit, budget, timeout, throttled,
    access_denied, unavailable, grounding, ... or None when the agent answered).
    """
    from backend.services.chat import agent, agent_config, limits  # lazy: the agent is optional

    # A question about the selected region is answered by fixed rules, never by the model (28 Nov),
    # unless a blocked phrase (an attempt to change the instructions) is in it.
    if uses_selected_region(message, filters, selected_region) and not guardrails.blocked_rule(message):
        return {**answer(message, filters, selected_region), "engine": "rules", "citations": [], "fallback_reason": "selected_region"}

    cfg = agent_config.load()
    reason = None
    if not cfg["enabled"]:
        reason = "disabled"
    else:
        # Guardrails (backend/config/guardrails.json): a message that tries to change the assistant's
        # instructions, or is about nothing this tool does, never reaches the model; the rules answer.
        rule = guardrails.refusal_rule(message, filters, history)
        key = (session or "anonymous")[:64]
        reason = f"guardrail:{rule}" if rule else None
        # Two kinds of message are answered by the rules alone (6 Dec), before the limits are
        # counted, so they cost nothing and cannot time out:
        #  - "How do I draw an area?": fixed text about this page's controls, which the model cannot see;
        #  - plain map commands ("zoom to New Caledonia", "show only EBSA", "pan left"): the rules run the
        #    same tools the agent would and answer in milliseconds. Grader trial 2 waited 15 s for a
        #    zoom reply that never came. If the rules cannot carry the command out (no commands
        #    returned), the agent still gets the message.
        if reason is None:
            interpretation = rules.interpret(message, sanitise_filters(filters))
            if interpretation.intent in ("how_to", "view_summary", "protection_trend", "priority_countries"):  # fixed answers the model cannot give
                reason = interpretation.intent
            elif interpretation.intent in RULES_FIRST:
                quick = answer(message, filters, selected_region)
                if quick.get("commands"):
                    return {**quick, "engine": "rules", "citations": [], "fallback_reason": "rules_first"}
        if reason is None:
            reason = limits.check(key, cfg["limits"])
        if reason is None:
            try:
                result = agent.run(message, sanitise_filters(filters), history, cfg, session=key)
                return {**result, "engine": "agent", "citations": [], "fallback_reason": None}
            except agent.AgentFallback as exc:
                reason = exc.reason
    result = answer(message, filters)
    if reason in ("limit", "budget"):
        result["reply"] += " (The AI assistant is paused for now, so this answer comes from the built-in rules.)"
    return {**result, "engine": "rules", "citations": [], "fallback_reason": reason}
