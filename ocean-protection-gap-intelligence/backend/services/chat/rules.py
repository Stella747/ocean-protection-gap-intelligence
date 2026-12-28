"""Rule_Interpreter (spec chat, task 1.3): message + filters -> Intent + parameters.

    interpret(message, filters, ctx=None) -> Interpretation

The first intent whose triggers and required entities are present wins, in the
order of INTENT_ORDER (the table in the chat design). Nothing is evaluated: the
message is normalised, searched for entities (entities.py) and matched against
fixed word lists. Country names are passed on as text or ISO3 codes; the Tools
resolve them, so ambiguity and unknown names are reported in one place.

A model-based interpreter can return the same Interpretation (decision A).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.services.chat import entities
from backend.services.query_engine import ontology

INTENT_ORDER = (
    "help", "how_to", "view_summary", "protection_trend", "priority_countries", "clear_filters", "define_region", "region_summary", "show_region",
    "zoom_world", "zoom_by", "pan", "show_gaps", "query_gaps", "gap_summary",
    "query_countries", "country_rank", "rank_countries", "compare", "list_regions", "filter_datasets", "filter_category",
    "filter_name", "select_country", "zoom_country", "country_summary", "category_summary", "unknown",
)

DEFAULT_ROWS = 5
SHOW_VERBS = {"show", "display", "highlight", "turn", "switch", "enable", "disable", "hide", "view", "see", "draw", "put"}
OFF_WORDS = {"hide", "off", "disable", "remove", "stop", "exclude", "without"}
LIST_WORDS = {"list", "which", "find", "largest", "biggest", "smallest", "name", "names"}
GAP_WORDS = {"gap", "gaps"}
REGION_WORDS = {"region", "regions", "area", "areas", "site", "sites", "zone", "zones", "park", "parks"}
RANK_WORDS = {"least", "most", "top", "bottom", "rank", "ranking", "best", "worst", "lowest", "highest", "smallest", "biggest"}
ASC_WORDS = {"least", "bottom", "worst", "lowest", "smallest", "fewest"}
SELECTION_WORDS = {"here", "it", "this", "current", "selected", "that"}
STOPWORDS = {
    "the", "a", "an", "of", "to", "in", "on", "at", "for", "me", "please", "show", "zoom", "go", "take", "select", "focus",
    "how", "is", "are", "what", "about", "tell", "protected", "protection", "stats", "summary", "figures", "this", "here",
    "it", "country", "countries", "and", "or", "with", "by", "from", "can", "you", "i", "my", "do", "does", "much", "many",
    "highlight", "national", "view", "fly", "navigate", "center", "centre", "choose", "its", "s", "there", "was", "were",
    "give", "get", "want", "like", "would", "could", "should", "be", "than", "percent", "%", "of", "that", "then", "now",
}


@dataclass
class Interpretation:
    intent: str
    params: dict = field(default_factory=dict)
    confidence: str = "rule"
    notes: list[str] = field(default_factory=list)


def _has(tokens: list[str], words) -> bool:
    return any(t in words for t in tokens)


def _phrase(tokens: list[str], *words: str) -> bool:
    """The words appear next to each other, in order."""
    n = len(words)
    return any(tuple(tokens[i:i + n]) == words for i in range(len(tokens) - n + 1))


HOW_TO_STARTS = (
    ("how", "do", "i"), ("how", "can", "i"), ("how", "would", "i"), ("how", "should", "i"), ("how", "do", "you"),
    ("how", "to"), ("where", "can", "i"), ("where", "do", "i"), ("where", "is", "the"), ("how", "does", "this"),
    ("how", "does", "the"), ("explain", "how"), ("guide", "me"),
)
HOW_TO_WORDS = {"tutorial", "instructions", "walkthrough", "guide"}
# topic -> words that pick it, in this order (the first topic with a matching word wins)
HOW_TO_TOPICS = (
    ("draw", {"draw", "sketch", "polygon"}),
    ("upload", {"upload", "import", "geojson", "file"}),
    ("select_several", {"several", "multiple", "multi", "many", "compare"}),
    ("export", {"export", "download", "report", "reports", "csv", "save"}),
    ("share", {"share", "link", "bookmark"}),
    ("display", {"theme", "dark", "light", "font", "text", "colour", "color", "contrast", "size"}),
    ("overlap", {"overlap", "overlaps", "converge"}),
    ("gaps", {"gap", "gaps", "unprotected"}),
    ("filter", {"filter", "filters", "search", "narrow", "dataset", "datasets", "category", "categories", "country", "countries", "name"}),
    ("layers", {"layer", "layers", "legend", "show", "hide", "toggle"}),
    ("zoom", {"zoom", "pan", "move", "navigate"}),
)


SITE_WORDS = {"site", "tool", "website", "page", "app", "map", "dashboard", "sidebar", "this", "here"}


def _is_how_to(tokens: list[str], tset: set[str]) -> bool:
    """A how-to question about this page: a "how do I..." start, and a page topic or a word for the page.

    "How do I bake bread" is not one (the guardrails keep refusing it)."""
    asks = any(_phrase(tokens, *start) for start in HOW_TO_STARTS) or bool(tset & HOW_TO_WORDS)
    return asks and (_how_to_topic(tset) != "general" or bool(tset & SITE_WORDS))


def _how_to_topic(tset: set[str]) -> str:
    for topic, words in HOW_TO_TOPICS:
        if tset & words:
            return topic
    return "general"


def _country_arg(m: entities.CountryMatch) -> str:
    """What to hand to a Tool for one country match."""
    if m.ambiguous:
        return m.text  # the Tool answers `ambiguous` with the candidates
    return m.territory or m.codes[0]


def _countries(e: entities.Entities, filters: dict) -> dict:
    """Country parameters: explicit names win, then the Selection, else a leftover name."""
    found = [_country_arg(m) for m in e.countries]
    selection = filters.get("country")
    tokens = e.tokens[:-2] if e.tokens[-2:] in (["highlight", "it"], ["highlight", "them"]) else e.tokens  # "... and highlight it"
    wants_selection = _has(tokens, SELECTION_WORDS) and not found
    out: dict = {"countries": found, "selection": None, "unknown_country": None}
    if not found:
        fragment = _leftover(e)
        if fragment and not wants_selection:
            out["unknown_country"] = fragment
        elif selection:
            out["selection"] = selection
    return out


def _replaced_datasets(tokens: list[str]) -> list[str]:
    """Datasets named after "instead of" or "rather than" (5 Dec evaluation: "show EBSA gaps instead
    of KBA" answered "I could not find a country called 'instead'")."""
    for i in range(len(tokens) - 1):
        if (tokens[i], tokens[i + 1]) in (("instead", "of"), ("rather", "than")):
            return entities.find_datasets(tokens[i + 2:])
    return []


REPLACE_WORDS = {"instead", "rather", "than", "replace", "replacing", "switch", "swap", "change"}


def _leftover(e: entities.Entities) -> str:
    """Words that are neither trigger words nor known entities: the unknown country name, if any."""
    skip = set(STOPWORDS) | SHOW_VERBS | RANK_WORDS | LIST_WORDS | GAP_WORDS | REGION_WORDS | OFF_WORDS | SELECTION_WORDS
    skip |= {w for d in e.datasets for w in (d.lower(),)} | {"only", "just", "all", "everything", "map", "layer", "layers"}
    skip |= REPLACE_WORDS | set(ontology.synonym_table("dataset"))
    left = [t for t in e.tokens if t not in skip and not t.isdigit() and t not in entities.config().get("comparators", {})]
    return " ".join(left[:4])


ZOOM_WORDS = {"zoom", "go", "fly", "navigate", "center", "centre", "take"}
_PLACE_LEAD = {"to", "in", "into", "on", "onto", "over", "the", "me", "us", "map", "show", "please", "of", "at"}
_PLACE_GENERIC = {"waters", "water", "eez", "exclusive", "economic", "zone", "national", "view", "s",
                  "area", "areas", "region", "regions", "country", "please", "map", "the", "in", "of", "and"}
# Words that end a request after the place ("... reef and highlight it", "... sea please").
_PLACE_TAIL = {"highlight", "highlighted", "it", "them", "too", "also", "please", "and", "then", "select", "show", "there", "here"}
# "zoom in on X" names a place to go to; "zoom in" alone changes the level.
_ZOOM_ON = {"on", "to", "onto", "into", "at", "over"}
_WORD_NUMBERS = {"one": 1, "once": 1, "two": 2, "twice": 2, "three": 3}
GROUP_TOTAL_WORDS = {"combined", "together", "altogether", "collectively", "aggregate", "aggregated", "total", "overall", "group", "whole"}
RANK_ONE_WORDS = {"rank", "ranks", "ranked", "ranking", "position", "placed", "standing"}
EXTREME_WORDS = {"top", "bottom", "least", "most", "best", "worst", "highest", "lowest", "smallest", "biggest", "fewest"}


def _place(tokens: list[str], e: entities.Entities) -> str:
    """The place named after a zoom word ("zoom to the Great Barrier Reef" -> "great barrier reef"),
    without the words of any country found. Empty when only a country (or nothing specific) is left."""
    start = next((i + 1 for i, w in enumerate(tokens)
                  if w in ZOOM_WORDS or w == "highlight" or (w == "me" and i and tokens[i - 1] == "show")), 0)
    in_country = {i for m in e.countries for i in range(m.start, m.end)}
    kept = [w for i, w in enumerate(tokens) if i >= start and i not in in_country]
    while kept and kept[0] in _PLACE_LEAD:
        kept = kept[1:]
    while kept and kept[-1] in _PLACE_TAIL:  # "the Great Barrier Reef and highlight it" -> "great barrier reef"
        kept = kept[:-1]
    if not [w for w in kept if w not in _PLACE_GENERIC]:
        return ""
    while kept and kept[-1] in _PLACE_GENERIC | {"in"}:
        kept = kept[:-1]
    text = " ".join(kept).strip()
    return text if len(text) >= 3 else ""


DEFINE_WORDS = {"covers", "cover", "covering", "includes", "include", "including", "contains", "contain",
                "consists", "comprises", "comprise", "made", "spans", "with", "define", "defined"}
GROUP_WORDS = {"region", "regions", "group", "bloc", "block", "area", "zone", "cluster"}
_DEFINE_SPLIT = re.compile(r"\b(covers|cover|covering|includes|include|including|contains|contain|consists of|consists|"
                           r"comprises|comprise|is made up of|is made of|made up of|made of|spans|with|is|=)\b", re.IGNORECASE)
_NAME_LEAD = {"please", "define", "create", "make", "add", "set", "up", "let", "a", "an", "new", "custom", "called",
              "named", "as", "my", "our", "can", "you", "i", "want", "to", "the"}
_NAME_SKIP = {"the", "region", "area", "group", "zone", "bloc", "block", "of", "my", "our", "custom"}


def _region_name(message: str) -> str:
    """The name in "the Pacific region covers ..." -> "Pacific region"; "Custom region" when none is given."""
    parts = _DEFINE_SPLIT.split(message, maxsplit=1)
    if len(parts) == 1:  # no defining word ("define Tonga and Samoa"): no name was given
        return "Custom region"
    head = parts[0]
    words = [w for w in re.split(r"\s+", re.sub(r"[\"'`:;,.!?()]", " ", head).strip()) if w]
    marks = [i for i, w in enumerate(words) if w.lower() in ("called", "named")]
    if marks and marks[-1] + 1 < len(words):  # "a region called Coral Triangle" -> "Coral Triangle"
        words = words[marks[-1] + 1:]
    while words and words[0].lower() in _NAME_LEAD:
        words = words[1:]
    name = " ".join(words)[:60].strip()
    if len(name) < 2:
        return "Custom region"
    return name[0].upper() + name[1:]


_LIST_LEAD = re.compile(r"^(?:and\s+|the\s+|eezs?\s+of\s+(?:the\s+)?|waters\s+of\s+(?:the\s+)?|countries\s+|exclusive economic zones?\s+of\s+(?:the\s+)?)+",
                        re.IGNORECASE)


def _unknown_list_items(message: str) -> list[str]:
    """Items of the country list after the defining word that are not countries ("Narnia")."""
    parts = _DEFINE_SPLIT.split(message, maxsplit=1)
    if len(parts) < 3:
        return []
    raw = [i.strip(" .!?") for i in re.split(r",|;|\band\b|&", parts[2])]
    items = [_LIST_LEAD.sub("", i).strip() for i in raw]
    is_country = lambda text: bool(entities.extract(text).countries)  # noqa: E731

    def joined_country(a: str, b: str) -> bool:
        """One country name spans both halves ("Trinidad" + "Tobago"), not just one of them ("Fiji" + "Narnia")."""
        first, last = entities.normalise(a).split()[:1], entities.normalise(b).split()[-1:]
        return any(first and last and first[0] in m.text.split() and last[0] in m.text.split()
                   for m in entities.extract(f"{a} and {b}").countries)
    out, i = [], 0
    while i < len(items):
        text = items[i]
        # "Trinidad and Tobago" was split at "and": join it back when that makes a country
        # the join uses the raw second half: "and the Grenadines" keeps its "the"
        if (i + 1 < len(items) and items[i + 1] and not is_country(items[i + 1])
                and joined_country(text, raw[i + 1])):
            i += 2
            continue
        if len(text) >= 2 and not is_country(text):
            out.append(text)
        i += 1
    return out[:5]


def _names_region(tokens: list[str], name: str) -> bool:
    """True when every distinctive word of the region's name is in the message ("Pacific region" -> "pacific")."""
    words = {w for w in entities.normalise(name).split() if w not in _NAME_SKIP}
    return bool(words) and words <= set(tokens)


def _zooms_on_place(tokens: list[str], e: entities.Entities) -> bool:
    """"Zoom in on the Great Barrier Reef": a place follows, so this is not a change of zoom level."""
    for i in range(len(tokens) - 2):
        if tokens[i] == "zoom" and tokens[i + 1] in ("in", "out") and tokens[i + 2] in _ZOOM_ON:
            return bool(_place(tokens, e))
    return False


def _summary_focus(tokens: list[str]) -> dict:
    """A question about what is NOT protected leads with that figure."""
    tset = set(tokens)
    if "unprotected" in tset or ("not" in tset and "protected" in tset) or _phrase(tokens, "left", "unprotected"):
        return {"focus": "unprotected"}
    return {}


def _names_a_place(tokens: list[str], e: entities.Entities) -> bool:
    """A zoom or "show me" message that names something beyond category words:
    "show me the Phoenix Islands Protected Area" is a place, "show me only protected areas" is not."""
    if not (set(tokens) & ZOOM_WORDS or "highlight" in tokens or _phrase(tokens, "show", "me")):
        return False
    category_words = {w for phrase in ontology.category_to_region_type() for w in phrase.split()}
    rest = set(_place(tokens, e).split()) - category_words - _PLACE_GENERIC - {"only", "just", "all", "everything"}
    return bool(rest)


def _gap_conditions(e: entities.Entities) -> list[dict]:
    return [{"field": c.field, "op": c.op, "value": c.value} for c in e.conditions if c.field == "pct_unprotected"]


def _country_conditions(e: entities.Entities) -> list[dict]:
    out = []
    for c in e.conditions:
        field_ = "pct_important_unprotected" if c.field == "pct_unprotected" else c.field
        out.append({"field": field_, "op": c.op, "value": c.value})
    return out


# "Summarize the current view": a summary word plus a word for what is on screen (7 Dec, week 6 run: the model
# answered "I don't have access to what's displayed on your screen" and, once, the guardrails refused it).
# The answer is built from the filters the page sends and the selected country (responder._view_summary).
SUMMARY_WORDS = {"summarize", "summarise", "summarizes", "summarising", "summarizing", "summary", "recap", "overview", "describe", "outline"}
VIEW_WORDS = {"view", "screen", "map", "page", "shown", "showing", "displayed", "display", "visible", "currently", "current", "insights", "report"}


def _asks_view_summary(tset: set[str]) -> bool:
    return bool(tset & SUMMARY_WORDS) and bool(tset & VIEW_WORDS)


# "How has protection changed in Fiji since 2000?" (7 Dec, protection timeline): answered from the built
# per-year table (responder._protection_trend), never by the model, because it cannot know these figures.
TREND_WORDS = {"changed", "grown", "grew", "growth", "trend", "trends", "progress", "history", "evolved", "evolution",
               "timeline", "improved", "increased", "expanded"}
TREND_PROTECT_WORDS = {"protected", "protection", "protect", "mpa", "mpas", "coverage"}
YEAR_RE = re.compile(r"\b(18\d\d|19\d\d|20[01]\d|202[0-6])\b")
POINT_YEAR_WORDS = {"in", "by", "at", "during"}  # "in 2010": that year, not "since 2010"
SINCE_WORDS = {"since", "from", "after"}


def _asks_protection_trend(t: list[str], tset: set[str], message: str) -> bool:
    if not (tset & TREND_PROTECT_WORDS):
        return False
    dated = "since" in tset and bool(YEAR_RE.search(message))
    return bool(tset & TREND_WORDS) or _phrase(t, "over", "time") or dated


# "Which high-pressure countries have the least protection?" (7 Dec, priority view): answered from the story
# table (responder._priority_countries). A pressure tier word, the word "pressure", and a protection or
# uncovered-area word; no country named and no percentage condition (those go to the filter tools).
PRESSURE_TIERS = {"high": "high", "highest": "high", "heavy": "high", "medium": "medium", "moderate": "medium", "low": "low", "lowest": "low"}
PRIORITY_WORDS = {"unprotected", "uncovered", "protection", "protected", "gap", "gaps", "important"}
LOW_SHARE_WORDS = {"least", "lowest", "smallest", "worst", "weakest", "little"}


def _pressure_tier(t: list[str], tset: set[str]) -> str | None:
    if not ({"pressure", "pressured", "fishing"} & tset):
        return None
    for i, token in enumerate(t):
        if token in PRESSURE_TIERS and ({"pressure", "pressured", "fished", "fishing"} & set(t[max(0, i - 1):i + 3])):
            return PRESSURE_TIERS[token]
    return None


def _asks_priority_countries(t: list[str], tset: set[str]) -> str | None:
    tier = _pressure_tier(t, tset)
    if tier and (tset & PRIORITY_WORDS) and (tset & {"countries", "country", "which", "where", "list", "top", "rank"}):
        return tier
    return None


def _trend_year(message: str, tset: set[str]) -> tuple[int | None, str]:
    """(year, mode): mode "since" for 'since 2000' and a bare year, "at" for 'in 2010' / 'by 2010'."""
    found = YEAR_RE.search(message)
    if not found:
        return None, "since"
    year = int(found.group(1))
    before = message[:found.start()].lower().split()
    previous = before[-1] if before else ""
    if previous in POINT_YEAR_WORDS and not (tset & SINCE_WORDS):
        return year, "at"
    return year, "since"

def interpret(message: str, filters: dict | None = None, ctx: dict | None = None) -> Interpretation:
    filters = filters or {}
    e = entities.extract(message)
    t = e.tokens
    tset = set(t)
    if _has(t, GAP_WORDS):
        e = entities.extract(message, default_field="pct_unprotected")  # "over 90%" means unprotected
        t, tset = e.tokens, set(e.tokens)
    notes = list(e.problems)
    def make(intent: str, **params) -> Interpretation:
        return Interpretation(intent, params, "rule", notes)

    country_given = bool(e.countries)

    # --- help
    if "help" in tset or _phrase(t, "what", "can", "you", "do") or _phrase(t, "what", "can", "i", "ask") or "examples" in tset:
        return make("help")

    # --- how do I use the site (6 Dec): "How do I filter by country?", "How do I draw an area?",
    # "where can I upload data". Only when no country is named, so "how can I see Fiji" is still
    # a request about Fiji. Answers come from a fixed text per topic (responder.HOW_TO).
    if not country_given and _is_how_to(t, tset):
        return make("how_to", topic=_how_to_topic(tset))

    # --- summary of what the page shows now ('summarize the current view', 'what is shown on the map')
    if not country_given and _asks_view_summary(tset):
        return make("view_summary")

    # --- countries under one fishing-pressure tier with the least protection or the most uncovered area
    if not country_given and not e.conditions and not (tset & GAP_WORDS):
        tier = _asks_priority_countries(t, tset)
        if tier:
            limit = next((int(x) for x in e.numbers if float(x).is_integer() and 1 <= x <= 10), None)
            return make("priority_countries", tier=tier, limit=limit or 5,
                        order="share" if tset & LOW_SHARE_WORDS else "area")

    # --- how protection changed over the years (protection timeline); a country may be named
    if not e.conditions and not (tset & GAP_WORDS) and _asks_protection_trend(t, tset, message):
        year, mode = _trend_year(message, tset)
        found = [_country_arg(m) for m in e.countries]
        selection = None if found else (filters.get("country") if _has(t, SELECTION_WORDS) else None)
        return make("protection_trend", countries=found, selection=selection, year=year, mode=mode)

    # --- clear filters
    if ({"clear", "reset"} & tset) and (tset & {"filter", "filters", "map", "all", "everything", "selection", "search"}):
        return make("clear_filters")

    # --- define a custom region: "the Pacific region covers the EEZs of Fiji, Papua New Guinea and
    # the Solomon Islands" (26 Nov). Needs a defining word, a group word or "define", and a list of
    # 2+ names; names that are not countries are reported, not dropped (Tester, 26 Nov).
    if (tset & DEFINE_WORDS) and (tset & GROUP_WORDS or "define" in tset):
        unknown = _unknown_list_items(message)
        if len(e.countries) >= 2 or (unknown and len(e.countries) + len(unknown) >= 2):
            return make("define_region", name=_region_name(message),
                        countries=[_country_arg(m) for m in e.countries], unknown=unknown)

    # --- the custom region defined earlier, named again (its countries come with the filter state)
    region = filters.get("regionName")
    if region and len(filters.get("countries") or []) >= 2 and _names_region(t, region) and not e.countries:
        wants_map = bool(tset & ZOOM_WORDS) or _phrase(t, "show", "me") or "highlight" in tset
        return make("show_region" if wants_map else "region_summary", name=region, countries=list(filters["countries"]))

    # --- zoom to the whole world
    if "world" in tset and (tset & {"zoom", "show", "view", "see", "whole", "entire", "fit", "full"}) \
            and not e.conditions and not (tset & {"countries", "country", "protected", "protection", "how", "much"}) \
            and not country_given:
        return make("zoom_world")
    if _phrase(t, "whole", "map") or _phrase(t, "zoom", "out", "all") or _phrase(t, "zoom", "all", "the", "way", "out"):
        return make("zoom_world")

    # --- zoom in or out by a level (no country named)
    if not country_given and not _zooms_on_place(t, e) \
            and (_phrase(t, "zoom", "in") or _phrase(t, "zoom", "out") or tset & {"closer", "further", "farther"}):
        out = _phrase(t, "zoom", "out") or bool(tset & {"further", "farther"})
        n = next((int(x) for x in e.numbers if float(x).is_integer() and 1 <= x <= 3), None) \
            or next((_WORD_NUMBERS[w] for w in t if w in _WORD_NUMBERS), 1)  # "zoom in two levels"
        return make("zoom_by", delta=-n if out else n)

    # --- pan
    if e.directions and (tset & {"pan", "move", "go", "scroll", "shift", "slide", "head", "drag"}) \
            and not country_given and not e.conditions and not e.datasets:
        return make("pan", direction=e.directions[0])

    # --- gaps ("show KBA gaps in Fiji"; also "show unprotected KBAs in Fiji" and "which EBSAs are not
    # protected": an important-area dataset with an unprotected word means its gaps, 5 Dec evaluation)
    replaced = _replaced_datasets(t)  # "show EBSA gaps instead of KBA": KBA is the one to drop
    important_named = [d for d in e.datasets if d in ontology.datasets_of_region_type("important_area")
                       and d not in replaced]
    unprotected_words = "unprotected" in tset or _phrase(t, "not", "protected") or _phrase(t, "without", "protection") \
        or _phrase(t, "lacking", "protection") or _phrase(t, "no", "protection")
    if _has(t, GAP_WORDS) or (important_named and unprotected_words):
        gap_args = {"datasets": important_named, **_countries(e, filters)}
        listing = _has(t, LIST_WORDS) or "many" in tset or "largest" in tset
        gap_cond = _gap_conditions(e)
        if gap_cond or (listing and not (tset & {"many", "much"})):
            return make("query_gaps", conditions=gap_cond, limit=e.count or DEFAULT_ROWS, **gap_args)
        if _has(t, SHOW_VERBS) or "on" in tset or "off" in tset:
            # "without protection" asks for the gaps; "without" alone ("show the map without gaps") turns them off
            off = tset & (OFF_WORDS - ({"without"} if _phrase(t, "without", "protection") else set()))
            return make("show_gaps", enabled=not off, **gap_args)
        return make("gap_summary", **gap_args)

    # --- countries by condition
    if e.conditions and ((tset & {"countries", "country", "which", "where", "nations", "list", "find"}) or not country_given):
        if not (e.datasets and not (tset & {"countries", "country", "nations"})):
            return make("query_countries", conditions=_country_conditions(e), limit=e.count or DEFAULT_ROWS)

    # --- where one country stands ("where does Fiji rank?"), not a list of the top countries
    if country_given and not e.count and (tset & RANK_ONE_WORDS) and not (tset & EXTREME_WORDS):
        return make("country_rank", countries=[_country_arg(m) for m in e.countries][:4])

    # --- rankings
    if (tset & RANK_WORDS) and ((tset & {"countries", "country", "nations", "protected", "protection", "important", "unprotected",
                                        "highly", "fully", "strictly"}) or e.count):
        metric = entities._metric_in(t) or "pct_protected"
        if metric == "pct_unprotected":
            metric = "unprotected_important_km2" if (tset & {"km2", "area", "areas", "square", "kilometres", "kilometers"}) else "pct_important_unprotected"
        order = "asc" if (tset & ASC_WORDS) else "desc"
        if metric == "pct_important_unprotected" and "least" in tset:
            order = "asc"
        return make("rank_countries", metric=metric, order=order, limit=e.count or DEFAULT_ROWS)

    # --- the combined figures of a group of countries ("combined, how protected are Fiji, Tonga and Samoa?")
    if len(e.countries) >= 2 and not e.datasets and not e.conditions and (tset & GROUP_TOTAL_WORDS) \
            and not (tset & {"compare", "vs", "versus", "compared", "comparison", "than"}):
        return make("region_summary", name="", countries=[_country_arg(m) for m in e.countries][:25])

    # --- compare ("compare Fiji and Tonga", "is Fiji more protected than Tonga?")
    if (tset & {"compare", "vs", "versus", "compared", "comparison"}) or _phrase(t, "difference", "between") \
            or (len(e.countries) >= 2 and "than" in tset and not e.conditions):
        names = [_country_arg(m) for m in e.countries]
        if len(names) == 1 and filters.get("country") and filters["country"] != names[0]:
            names = [filters["country"], names[0]]
        return make("compare", countries=names, unknown_country=_leftover(e) if len(names) < 2 else None)

    # --- region lists (decision D)
    if (tset & (LIST_WORDS | {"largest", "biggest", "smallest"})) and (tset & REGION_WORDS) and e.datasets:
        return make("list_regions", dataset=e.datasets[0],
                    order="area_asc" if "smallest" in tset else "area_desc", limit=e.count or DEFAULT_ROWS,
                    **{k: v for k, v in _countries(e, filters).items() if k in ("countries", "unknown_country")})

    # --- dataset filters (with a country too: "show EBSA and KBA for Brazil" sets both)
    if e.datasets and (tset & (SHOW_VERBS | {"only", "just", "add", "include", "exclude", "remove"})) and not country_given or \
            (e.datasets and (tset & {"only", "just"})) or \
            (e.datasets and country_given and (tset & {"show", "display", "turn", "add", "include"}) and not (tset & ZOOM_WORDS)):
        if tset & OFF_WORDS and not (tset & {"only", "just"}):
            mode = "remove"
        elif tset & {"only", "just"}:
            mode = "only"
        else:
            mode = "add"
        kept = [d for d in e.datasets if d not in replaced]
        if replaced and kept:  # "show EBSA instead of KBA": hide KBA, show EBSA
            return make("filter_datasets", mode="swap", datasets=kept, replaced=replaced,
                        wdpa_layers=[], countries=[_country_arg(m) for m in e.countries])
        return make("filter_datasets", mode=mode, datasets=e.datasets,
                    wdpa_layers=entities.find_wdpa_layers(t),
                    countries=[_country_arg(m) for m in e.countries])

    # --- category filters
    if e.categories and (tset & (SHOW_VERBS | {"only", "just", "filter", "filters"})) and not country_given \
            and not _names_a_place(t, e):
        return make("filter_category", categories=e.categories)

    # --- name search ("search reef", "filter by name Sargasso")
    by_name = (_phrase(t, "by", "name") or ("name" in tset and bool(tset & {"filter", "filters", "search", "find"}))) \
        and not country_given and not e.datasets
    if tset & {"search", "named", "called"} or by_name or ("find" in tset and not country_given and not e.datasets):
        marks = {"search", "named", "called", "find"} | ({"name"} if by_name and not (tset & {"search", "named", "called", "find"}) else set())
        trigger = next(i for i, w in enumerate(t) if w in marks)
        skip = {"for", "the", "a", "an", "regions", "region", "areas", "area", "named", "called", "by", "name", "containing", "matching"}
        text = e.quoted or " ".join(w for w in t[trigger + 1:] if w not in skip)
        return make("filter_name", text=text[:100].strip())

    # --- select / zoom to a country
    wants_country = _countries(e, filters)
    if tset & {"select", "focus", "choose"} or _phrase(t, "national", "view"):
        return make("select_country", **wants_country)
    if country_given and (tset & {"filter", "filters"}) and not e.datasets and not e.categories and not e.conditions:
        return make("select_country", **wants_country)  # "filter by Fiji" sets the country filter
    if (tset & ZOOM_WORDS) or _phrase(t, "show", "me") or "highlight" in tset:
        if country_given or wants_country["unknown_country"] or wants_country["selection"]:
            place = _place(t, e)
            return make("zoom_country", **wants_country, **({"place": place} if place else {}))

    # --- category summary (a category word, or the whole world, with a "how much" word)
    cat_words = e.categories or (["pressure"] if "pressure" in tset else [])
    world_wide = bool(tset & {"world", "globally", "global", "worldwide", "overall", "everywhere", "ocean", "oceans"})
    if cat_words and not country_given and (tset & {"much", "many", "total", "summary", "overall", "worldwide", "global", "how",
                                                   "everywhere", "world", "overview", "status", "about", "info", "what"}):
        return make("category_summary", category=cat_words[0])
    if world_wide and (tset & {"protected", "protection"}) and not country_given:
        return make("category_summary", category="protected_area")

    # --- a condition that could not be read ("below 150%") is reported, not answered with something else
    if e.problems and not country_given:
        return make("unknown")

    # --- country summary: a country, the Selection with a stats word, or a misspelt country
    stats_words = {"protected", "protection", "stats", "tell", "how", "summary", "figures", "much", "about"}
    if country_given:
        return make("country_summary", **wants_country, **_summary_focus(t))
    if wants_country["selection"] and (tset & stats_words):
        return make("country_summary", **wants_country)
    if (tset & {"protected", "protection", "stats", "summary", "figures"}) and (tset & {"country", "here", "this", "it"}):
        return make("country_summary", **wants_country)
    fragment = wants_country["unknown_country"]
    if fragment and ((tset & stats_words) and len(fragment.split()) <= 3 or entities.close_countries(fragment)):
        return make("country_summary", **wants_country)

    return make("unknown")
