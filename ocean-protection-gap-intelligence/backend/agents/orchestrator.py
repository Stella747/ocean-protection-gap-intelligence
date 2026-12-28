"""Orchestrator Agent: route a question, run the agents, aggregate one answer.

Workflow per question:
  1. understand  - intent (keywords, else Claude Haiku constrained to a fixed
                   list) and scope (country / geographic region) via the
                   existing resolvers; unrecognised scope is ignored, not guessed.
  2. plan        - which agents run, in which phases (a small DAG).
  3. execute     - phases in order; agents inside a phase run concurrently
                   (asyncio), CPU-heavy GIS offloaded to threads.
  4. aggregate   - the final JSON (location, threat_score, confidence,
                   risk_factors, recommendations) plus ranking, evidence,
                   map layers, data gaps and a trace of agent messages.
Session memory keeps the last answer per session for follow-ups such as
"show evidence supporting the risk assessment".
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from collections import OrderedDict

import numpy as np

log = logging.getLogger(__name__)
# INFO lines that reach the app log (uvicorn's logger is at INFO; this module's is not).
_ops = logging.getLogger("uvicorn.error")

from backend.agents import llm
from backend.agents.base import REGISTRY, Blackboard
from backend.agents.explanation import FACTOR_LABELS, unit_label
from backend.services import guardrails
from backend.services.chat import context as chat_context

INTENTS = {
    "threatened_habitats": "Which habitats (e.g. shark habitats) are most threatened?",
    "isra_fishing_overlap": "Which ISRAs overlap with intense fishing activity?",
    "protected_area_intervention": "Which protected areas require conservation intervention?",
    "regional_biodiversity_risk": "What regions have the highest biodiversity risk?",
    "evidence": "Show evidence supporting the (previous) risk assessment.",
    "map_chat": ("Change the map or filters (layers/datasets, categories, gap mode, zoom, pan, select a "
                 "country, define a custom region), or ask for protection statistics, queries, rankings by "
                 "protection, comparisons or report summaries for a country, region or category."),
    "general": ("Greeting, small talk, thanks, a question about the assistant itself, or anything that is "
                "not one of the analyses above (answered conversationally, no ranking)."),
}

# Team chat intents that mean "not understood": left to small talk / the LLM router.
_MAP_CHAT_SKIP = {"unknown", "help"}


def map_chat_intent(question: str, filters=None) -> str | None:
    """The team chat's rule reading (backend/services/chat/rules.py) when it
    understood a map, filter, query or summary request; else None."""
    from backend.services import chat

    try:
        found = chat.rules.interpret(question, chat.sanitise_filters(filters))
    except Exception:  # noqa: BLE001 - never let the router fail the question
        log.exception("map chat rules failed")
        return None
    if found.intent in _MAP_CHAT_SKIP:
        return None
    p = found.params or {}
    # "tell me a joke" -> country_summary of the unknown country "joke": not a request.
    if (found.intent == "country_summary" and not p.get("countries") and not p.get("selection")
            and p.get("unknown_country")):
        return None
    return found.intent

# Greetings, small talk and questions about the assistant: never routed to an analysis.
_SMALLTALK = re.compile(
    r"^\s*(hi|hii+|hello|hey|hiya|yo|greetings|good (morning|afternoon|evening|night)|"
    r"how are (you|u)|how('?s| is) it going|what'?s up|sup|thanks?( you)?|thank u|thx|cheers|ok(ay)?|cool|"
    r"bye|goodbye|see (you|ya)|who are you|what are you|what is your name|what('?s| is) your name|"
    r"what can you do|how can you help|help|test(ing)?)\b[\s!?.,]*\w{0,12}[\s!?.,]*$",
    re.I,
)

# Risk vocabulary: the analysis rules only fire with one of these, so map and filter
# requests ("show only protected areas", "zoom to the Sargasso Sea", "show ISRA")
# go to the map chat instead of a ranking.
_RISK = (r"risk|threat|endanger|vulnerab|priorit|in danger|at stake|"
         r"focus (conservation|protection|effort)|most urgent|urgently")
_HABITAT = r"habitat|shark|\brays?\b|elasmobranch|\bisras?\b|\bsites?\b|\bspecies\b"
_PLACE = r"region|countr|\bseas?\b|ocean|\bwhere\b|\bareas?\b"

_RULES = [  # (intent, pattern) - first match wins
    ("isra_fishing_overlap", r"(isra|shark (and ray )?area).*(fish|vessel|fleet|trawl|longlin|ais\b)|"
                             r"(fish|vessel|fleet|trawl|longlin).*(isra|shark (and ray )?area)"),
    ("evidence", r"\bevidence\b|\bjustif|\bwhy\b|show (me )?(the )?(data|working)|how (was|is) (this|it) (scored|calculated)"),
    ("protected_area_intervention",
     r"intervention|need(s|ing)? (action|attention|management)|management effect|upgrade|"
     rf"(protected areas?|\bmpas?\b|\boecms?\b).{{0,60}}(require|need|weak|fail|underperform|{_RISK})"),
    ("threatened_habitats", rf"({_HABITAT}).{{0,60}}({_RISK})|({_RISK}).{{0,60}}({_HABITAT})|threatened (site|area)s?"),
    ("regional_biodiversity_risk", rf"biodiversity risk|({_PLACE}).{{0,60}}({_RISK})|({_RISK}).{{0,60}}({_PLACE})"),
]

PLANS = {
    "threatened_habitats": [["data_collection"], ["spatial_analysis"], ["risk_assessment"],
                            ["explanation", "recommendation", "mapping"]],
    "protected_area_intervention": [["data_collection"], ["spatial_analysis"], ["risk_assessment"],
                                    ["explanation", "recommendation", "mapping"]],
    "regional_biodiversity_risk": [["data_collection"], ["spatial_analysis"], ["risk_assessment"],
                                   ["explanation", "recommendation", "mapping"]],
    "isra_fishing_overlap": [["data_collection"], ["spatial_analysis"]],
}
UNIT = {"threatened_habitats": "habitats", "protected_area_intervention": "protected_areas",
        "regional_biodiversity_risk": "regions"}

SESSION_TTL_S, MAX_SESSIONS = 2 * 3600, 500
RESULT_TTL_S, MAX_RESULTS = 600, 64
_sessions: OrderedDict[str, dict] = OrderedDict()
_results: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()


# --- 1. understand ------------------------------------------------------------

def classify(question: str, use_llm: bool, filters=None, history=None) -> tuple[str, str]:
    """0. guardrails (blocked phrases), 1. risk analyses (keyword rules), 2. map/filter/query
    requests the team chat rules understand, 3. small talk, 4. guardrails (off topic: no model call),
    5. LLM router, 6. general. A guardrail refusal is ("general", "guardrail:<rule>")."""
    q = question.lower()
    # Guardrails (backend/config/guardrails.json), before any model sees the message: an attempt to
    # change the assistant's instructions is refused outright.
    rule = guardrails.blocked_rule(question)
    if rule:
        return "general", f"guardrail:{rule}"
    # "Tell me about the region that is currently selected": fixed rules over the clicked region
    # (backend/services/chat/context.py), before the risk keywords and the off-topic guardrail.
    if chat_context.asks_about_selected_region(question):
        return "map_chat", "chat-rules:selected_region_summary"
    for intent, pattern in _RULES:
        if re.search(pattern, q):
            return intent, "keywords"
    team = map_chat_intent(question, filters)
    if team:
        return "map_chat", f"chat-rules:{team}"
    if _SMALLTALK.match(q):
        return "general", "keywords"
    # Not understood by any rule and (in strict mode) about nothing this tool does: a fixed refusal,
    # no model call, so the router and the writer never see it.
    rule = guardrails.off_topic_rule(question, filters, history)
    if rule:
        return "general", f"guardrail:{rule}"
    if use_llm:
        reply = llm.converse(
            "Classify the user's message to an ocean-conservation assistant into exactly one intent. "
            "Use 'map_chat' for requests to change the map or filters, or for protection statistics, "
            "queries, comparisons or summaries. Use 'general' for greetings, small talk, questions about "
            "the assistant, and anything that is not clearly asking for one of the other intents. "
            'Reply with JSON only: {"intent": "<one of the ids>"}.',
            "Intents:\n" + "\n".join(f"- {k}: {v}" for k, v in INTENTS.items()) + f"\n\nMessage: {question}",
            model=llm.ROUTER_MODEL, max_tokens=40, temperature=0,
        )
        parsed = llm.json_reply(reply)
        if parsed and parsed.get("intent") in INTENTS:  # never trust an unlisted value
            return parsed["intent"], "llm"
    # Nothing matched and no LLM verdict: say what the assistant can do instead of
    # answering a different question.
    return "general", "default"


# --- general conversation ---------------------------------------------------------

_EXAMPLES = [
    "Which shark habitats are most threatened?",
    "Which protected areas require conservation intervention?",
    "What regions have the highest biodiversity risk?",
    "Which ISRAs overlap with intense fishing activity?",
    "Show evidence supporting the risk assessment.",
]

_GENERAL_SYSTEM = (
    "You are the Ocean Intelligence assistant in a WWF ocean-protection map tool. You coordinate "
    "specialised agents (data collection, spatial analysis, risk assessment, explanation, "
    "recommendation, mapping) over WDPA protected areas, KBAs, EBSAs and IMMAs. They can rank "
    "threatened habitats (including shark/ray habitat via KBA trigger species), protected areas "
    "needing intervention, and regions or countries by biodiversity risk, and show the evidence. "
    "The same chat also drives the map: zoom or pan, select or compare countries, switch layers "
    "(MPA, OECM, KBA, EBSA, IMMA) and categories, turn on gaps mode, define a custom region, and give "
    "a country's protection statistics. ISRA and fishing-activity data are not loaded yet.\n"
    "If asked who made you, say you were built by the hackathon team behind this tool; do not claim "
    "to be made or endorsed by WWF.\n"
    "Reply to the user's message naturally and briefly (1-3 sentences), in the user's language. "
    "For greetings or small talk, answer warmly. If the message is off-topic, say politely what you "
    "can help with. Never state statistics, scores, counts or percentages, and never make up facts "
    "about specific places: those come only from the analyses. Plain text, no markdown, no lists."
)


def _general_template(question: str) -> str:
    q = question.lower()
    if re.search(r"\b(thanks?|thank u|thx|cheers)\b", q):
        opener = "You're welcome."
    elif re.search(r"\b(bye|goodbye|see (you|ya))\b", q):
        opener = "Goodbye, and thanks for looking after the ocean."
    elif re.search(r"how are (you|u)|how('?s| is) it going|what'?s up", q):
        opener = "I'm doing well, thanks for asking."
    elif re.search(r"^\s*(hi+|hello|hey|hiya|yo|greetings|good (morning|afternoon|evening))\b", q):
        opener = "Hello."
    else:
        opener = "I can't answer that one, but here is what I can do."
    return (f"{opener} I rank threatened ocean habitats, protected areas that need intervention and "
            "regions or countries by biodiversity risk, and show the evidence behind each answer. "
            "I can also drive the map: zoom, switch layers, turn on gaps mode or give a country's "
            f"protection figures. Try: \"{_EXAMPLES[0]}\" or \"How protected is Fiji?\"")


def answer_general(question: str, use_llm: bool) -> tuple[str, str]:
    """(reply, source). The LLM reply is rejected if it contains numbers (no
    analysis backs them), and the template is used instead."""
    if use_llm:
        reply = llm.converse(_GENERAL_SYSTEM, question, model=llm.ROUTER_MODEL, max_tokens=200, temperature=0.4)
        if reply and llm.grounded(reply, {}):
            problem = guardrails.reply_problem(reply)  # too long, a link or markdown: use the template
            if problem is None:
                return reply.strip(), "llm"
            log.info("general reply rejected by guardrails: %s", problem)
    return _general_template(question), "template"


_SCOPE_PHRASE = re.compile(r"\b(?:in|for|around|near|across|within|off|of)\s+(?:the\s+)?([A-Za-z][A-Za-z' .()-]{2,60})")


def extract_scope(question: str) -> dict:
    """Country and/or geographic region named in the question (exact matches only)."""
    from backend.api.routes.countries import _searchable_codes
    from backend.core import country_names, geo_regions

    scope: dict = {}
    for raw in _SCOPE_PHRASE.findall(question):
        phrase = re.split(r"[?,;.!]| with | that | which | and ", raw)[0].strip()
        words = phrase.split()
        for n in range(len(words), 0, -1):  # longest leading sub-phrase first
            cand = " ".join(words[:n])
            if "geo_region" not in scope:
                try:
                    m = geo_regions.resolve(cand)["match"]
                except geo_regions.GeoRegionsUnavailable:
                    m = None
                if m:
                    scope["geo_region"] = m
                    break
            if "country" not in scope:
                m = country_names.resolve(cand, _searchable_codes())["match"]
                if m and len(cand) > 3:  # avoid 3-letter words resolving as ISO codes
                    scope["country"] = m
                    break
    return scope


def region_kind(question: str) -> str:
    q = question.lower()
    if re.search(r"countr|nation", q):
        return "countries"
    if re.search(r"un region|continent|sub-?region", q):
        return "un"
    return "seas"


# --- helpers ------------------------------------------------------------------

def _jsonable(obj):
    """numpy/pandas values -> plain JSON types (NaN -> None)."""
    def conv(o):
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return None if math.isnan(o) else float(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
        return str(o)

    def clean(o):
        if isinstance(o, float) and math.isnan(o):
            return None
        if isinstance(o, dict):
            return {str(k): clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        return o

    return clean(json.loads(json.dumps(obj, default=conv)))


def _data_stamp() -> tuple:
    from pathlib import Path

    from backend.core import display_store as ds

    week = ds.newest_week()
    files = [Path("data/processed/refresh_manifest.json"), ds.GAPS_DIR / f"week{week}.parquet", ds.LEGACY_GAPS_PATH,
             ds.release_path(week), Path("data/processed/country_protection.json")]
    return (week,) + ds.stamp(*files)


def _cache_get(key):
    hit = _results.get(key)
    if hit and time.time() - hit[0] < RESULT_TTL_S:
        _results.move_to_end(key)
        return hit[1]
    return None


def _cache_put(key, value):
    _results[key] = (time.time(), value)
    while len(_results) > MAX_RESULTS:
        _results.popitem(last=False)


def session(session_id: str | None) -> tuple[str, dict]:
    import uuid
    now = time.time()
    for sid in [s for s, v in _sessions.items() if now - v["at"] > SESSION_TTL_S]:
        _sessions.pop(sid, None)
    sid = session_id if session_id and session_id in _sessions else (session_id or uuid.uuid4().hex)
    s = _sessions.setdefault(sid, {"at": now, "history": [], "last": None})
    s["at"] = now
    _sessions.move_to_end(sid)
    while len(_sessions) > MAX_SESSIONS:
        _sessions.popitem(last=False)
    return sid, s


# --- 2/3. plan + execute ------------------------------------------------------

async def execute(bb: Blackboard, plan: list[list[str]]) -> None:
    """Phases run in order; agents within a phase run concurrently."""
    import backend.agents  # noqa: F401  (registers every agent)

    bb.send("orchestrator", "*", "info", "plan: " + " -> ".join("+".join(p) for p in plan))
    for phase in plan:
        await asyncio.gather(*(REGISTRY[name]()(bb) for name in phase))


def _rank_items(bb: Blackboard) -> list[dict]:
    unit = bb.get("unit")
    facts = bb.get("facts", {"top": []})
    recs = bb.get("recommendations", {})
    ranking = bb.get("ranking")
    items = []
    for i, ((_, row), fact) in enumerate(zip(ranking.iterrows(), facts["top"])):
        label = unit_label(unit, row)
        items.append({
            "rank": i + 1,
            "location": label,
            "id": row.get("region_id", row.get("id")),
            "threat_score": fact["threat_score"],
            "confidence": fact["confidence"],
            "factors": fact["factors"],
            "risk_factors": fact["reasons"],
            "recommendations": recs.get(label, []),
        })
    return items


# --- 4. aggregate ---------------------------------------------------------------

def _evidence(bb: Blackboard) -> dict:
    return {
        "analysis": bb.get("analysis_meta"),
        "model": bb.get("model"),
        "data_coverage": bb.get("coverage"),
        "dataset_versions": bb.provenance.get("dataset_versions"),
        "proxy_note": ("Shark habitat is approximated by KBAs designated for threatened sharks/rays "
                       "(IUCN CR/EN/VU trigger species) until ISRA data is available."
                       if bb.get("focus") == "sharks" and not bb.get("coverage", {}).get("isra", {}).get("available")
                       else None),
    }


def aggregate(bb: Blackboard, intent: str, how: str) -> dict:
    scope = {k: v["name"] for k, v in bb.get("scope", {}).items()}
    base = {"question": bb.question, "intent": intent, "intent_source": how, "scope": scope,
            "unit": bb.get("unit"), "llm": llm.status(), "trace": bb.trace()}

    if intent == "isra_fishing_overlap":
        res = bb.get("isra_fishing", {})
        if not res.get("assessed"):
            missing = res.get("missing", ["ISRA", "fishing activity"])
            return _jsonable({**base,
                "location": None, "threat_score": None, "confidence": 0.0,
                "risk_factors": [f"{m} data not available yet" for m in missing],
                "recommendations": [f"Provide {m} data (expected from WWF) and re-run scripts/refresh_pipeline.py"
                                    for m in missing],
                "summary": ("This question can't be answered yet: it needs both ISRA boundaries and fishing-activity "
                            f"data, and {' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} not loaded. "
                            "Nothing has been estimated. Ask 'Which shark habitats are most threatened?' for the "
                            "current stand-in based on KBAs designated for threatened sharks and rays."),
                "summary_source": "template", "ranking": [], "not_assessed": missing,
                "evidence": {"data_coverage": bb.get("coverage"), "detail": res.get("reason"),
                             "dataset_versions": bb.provenance.get("dataset_versions")},
                "map": {"hotspots": {"type": "FeatureCollection", "features": []}, "heatmap": [], "commands": {}}})
        top = res["overlaps"][:bb.get("top_n", 5)]
        return _jsonable({**base, "location": top[0]["isra"] if top else None, "threat_score": None,
                          "confidence": 1.0, "risk_factors": [f"fishing {o['fishing']:.0f} in {o['isra']}" for o in top],
                          "recommendations": [], "summary": f"{res['isra_overlapping']} of {res['isra_total']} ISRAs overlap fishing activity.",
                          "summary_source": "template", "ranking": top, "not_assessed": [],
                          "evidence": res, "map": {"hotspots": {"type": "FeatureCollection", "features": []},
                                                   "heatmap": [], "commands": {}}})

    ranking = _rank_items(bb)
    top = ranking[0] if ranking else None
    not_assessed = [FACTOR_LABELS[f] for f in bb.get("model", {}).get("factors_without_data", [])]
    return _jsonable({
        **base,
        # --- the requested response format (for the top-ranked result) ---
        "location": top["location"] if top else None,
        "threat_score": top["threat_score"] if top else None,
        "confidence": top["confidence"] if top else 0.0,
        "risk_factors": top["risk_factors"] if top else [],
        "recommendations": [r["action"] for r in (top["recommendations"] if top else [])],
        # --- supporting detail ---
        "summary": bb.get("summary"),
        "summary_source": bb.get("summary_source"),
        "ranking": ranking,
        "research_gaps": bb.get("research_gaps", []),
        "not_assessed": not_assessed,
        "evidence": _evidence(bb),
        "map": bb.get("map"),
    })


# --- entry point ----------------------------------------------------------------

def answer_map_chat(question: str, filters, history, session_id: str, selected_region=None) -> dict:
    """The team chat (POST /api/chat logic): rules or its Bedrock agent, with the
    same command allow-list as the route."""
    from backend.api.routes.chat import _allowed
    from backend.services import chat

    started = time.perf_counter()
    try:
        res = chat.answer_with_engine(question, filters, history, session_id, selected_region=selected_region)
    except Exception:  # noqa: BLE001 - e.g. AgentUnavailable (no AWS SDK/credentials): use the rules
        log.warning("team chat engine failed; answering with its rules", exc_info=True)
        res = {**chat.answer(question, filters, selected_region), "engine": "rules", "citations": [], "fallback_reason": "unavailable"}
    # One line per chat question, so a slow or silent chat can be found in the app log (6 Dec).
    _ops.info("chat question handled: engine=%s reason=%s intent=%s ms=%d", res.get("engine"), res.get("fallback_reason"), res.get("intent"), (time.perf_counter() - started) * 1000)
    res["commands"] = _allowed(res["commands"])
    if res.get("offer") and _allowed(res["offer"]["commands"]) != res["offer"]["commands"]:
        res["offer"] = None
    return res


async def ask(question: str, session_id: str | None = None, top_n: int = 5, use_llm: bool = True,
              filters=None, history=None, selected_region=None) -> dict:
    t0 = time.perf_counter()
    sid, sess = session(session_id)
    intent, how = await asyncio.to_thread(classify, question, use_llm and llm.enabled(), filters, history)
    _ops.info("chat classified: intent=%s how=%s ms=%d", intent, how, (time.perf_counter() - t0) * 1000)

    # Map, filter, query and summary requests: answered by the team chat engine,
    # in the same reply shape the frontend already renders (text, table, offer, commands).
    if intent == "map_chat":
        res = await asyncio.to_thread(answer_map_chat, question, filters, history, sid, selected_region)
        sess["history"].append({"q": question, "intent": "map_chat"})
        return {"question": question, "intent": "map_chat", "intent_source": how,
                "location": None, "threat_score": None, "confidence": None,
                "risk_factors": [], "recommendations": [], "ranking": [], "not_assessed": [],
                "summary": res.get("reply", ""), "summary_source": res.get("engine"),
                "chat": res, "map": None, "session_id": sid, "cached": False,
                "seconds": round(time.perf_counter() - t0, 2)}

    # Follow-up: evidence for the previous answer in this session.
    if intent == "evidence" and sess["last"]:
        prev = sess["last"]
        out = {**{k: prev[k] for k in ("location", "threat_score", "confidence", "risk_factors",
                                       "recommendations", "scope", "unit", "not_assessed")},
               "question": question, "intent": "evidence", "intent_source": how,
               "about_question": prev["question"], "summary": prev["summary"],
               "summary_source": prev.get("summary_source"),
               "evidence": prev["evidence"], "ranking": prev["ranking"], "map": prev["map"],
               "session_id": sid, "seconds": round(time.perf_counter() - t0, 2), "cached": True}
        sess["history"].append({"q": question, "intent": "evidence"})
        return out
    if intent == "evidence":  # nothing to explain yet: run the default assessment and show its evidence
        intent, how = "threatened_habitats", how + "+evidence-default"

    # Conversation, not an analysis: no agents run, nothing goes on the map.
    if intent == "general":
        refused = how.split(":", 1)[1] if how.startswith("guardrail:") else None
        if refused:  # fixed text from guardrails.json: no model writes it
            reply, source = guardrails.refusal_text(), "guardrail"
        else:
            reply, source = await asyncio.to_thread(answer_general, question, use_llm and llm.enabled())
        out = {"question": question, "intent": "general", "intent_source": how,
               "location": None, "threat_score": None, "confidence": None,
               "risk_factors": [], "recommendations": [], "ranking": [], "not_assessed": [],
               "summary": reply, "summary_source": source, "examples": _EXAMPLES,
               "map": None, "session_id": sid, "cached": False,
               "seconds": round(time.perf_counter() - t0, 2)}
        sess["history"].append({"q": question, "intent": "general"})
        return out  # not stored as sess["last"]: "show evidence" keeps referring to the last analysis

    scope = await asyncio.to_thread(extract_scope, question)
    focus = "sharks" if re.search(r"shark|\brays?\b|elasmobranch|isra", question.lower()) else None
    m = re.search(r"\btop\s+(\d{1,2})\b", question.lower())
    top_n = max(1, min(int(m.group(1)) if m else top_n, 25))
    kind = region_kind(question) if intent == "regional_biodiversity_risk" else None

    key = (intent, json.dumps({k: v["id"] if "id" in v else v.get("iso3") for k, v in scope.items()}, sort_keys=True),
           focus, top_n, kind, use_llm, _data_stamp())
    cached = _cache_get(key)
    if cached:
        result = {**cached, "question": question, "session_id": sid, "cached": True,
                  "seconds": round(time.perf_counter() - t0, 2)}
    else:
        bb = Blackboard(question, session=sess, intent=intent, scope=scope, focus=focus, top_n=top_n,
                        unit=UNIT.get(intent), region_kind=kind, use_llm=use_llm)
        await execute(bb, PLANS[intent])
        result = aggregate(bb, intent, how)
        _cache_put(key, result)
        result = {**result, "session_id": sid, "cached": False, "seconds": round(time.perf_counter() - t0, 2)}
    sess["last"] = result
    sess["history"].append({"q": question, "intent": intent, "scope": result.get("scope")})
    return result


def describe() -> dict:
    import backend.agents  # noqa: F401
    return {
        "orchestrator": {"intents": INTENTS, "plans": PLANS},
        "agents": [cls.describe() for cls in REGISTRY.values()],
        "llm": llm.status(),
        "guardrails": guardrails.status(),
    }
