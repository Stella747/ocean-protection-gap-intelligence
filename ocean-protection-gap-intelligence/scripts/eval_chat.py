"""Evaluate the chat against the challenge requirements.

    python scripts/eval_chat.py                      # both chat endpoints, built-in rules only (no AWS)
    python scripts/eval_chat.py --engine chat -v     # only POST /api/chat, show every case
    python scripts/eval_chat.py --only C3            # criteria whose id starts with C3
    python scripts/eval_chat.py --json out.json      # also write the full results

The criteria are in docs/evaluation/chat_criteria.json. Each one quotes the requirement it comes
from (word for word, from the challenge server) and says whether the check is "stated" by that text
or our "reading" of it. The questions are in docs/evaluation/chat_cases.json. Expected values are
computed from data/processed (country_stats.json, gaps/week<N>.parquet), never typed in.

By default nothing leaves this machine: the Bedrock agent and the model-written text are switched
off, so the rules answer. --allow-model leaves them as configured (this calls Bedrock and costs
money). --base-url runs the same questions against a running server and needs --allow-model,
because the server's own settings decide whether it calls a model.

Exit code 0 when every case passed, 1 otherwise. Overall scores are unweighted: the grader's
rubric and weights are not available, so none are invented.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRITERIA_FILE = ROOT / "docs" / "evaluation" / "chat_criteria.json"
CASES_FILE = ROOT / "docs" / "evaluation" / "chat_cases.json"
STATS_FILE = ROOT / "data" / "processed" / "country_stats.json"
GAPS_DIR = ROOT / "data" / "processed" / "gaps"

PCT_TOL = 0.06          # a reply shows one decimal: 0.93 -> 0.9
DIFF_TOL = 0.11         # difference of two rounded figures
NOT_UNDERSTOOD = re.compile(r"(did not understand|do not understand|don't understand|not understood|could not find|can't help|cannot help|try one of these)", re.I)
INVALID_RX = re.compile(r"(0\s*(to|and|-)\s*100|not a (valid )?percent|invalid|can(no|')t|cannot|isn't a|is not a|between 0)", re.I)
NONE_RX = re.compile(r"\b(no|none|0|zero|nothing|not found|no countries|no gap)\b", re.I)
WDPA_LAYERS = ["MPA", "OECM"]
START_FILTERS = {"datasets": ["MPA", "OECM", "EBSA", "IMMA"], "country": None, "categories": [], "nameQuery": "",
                 "gapsMode": False, "gapTypes": [], "countries": [], "regionName": ""}


# ------------------------------------------------------------------ the page (mirrors frontend/js/commands.js)

def _datasets(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        v = str(v).strip().upper()
        for x in (WDPA_LAYERS if v == "WDPA" else [v]):
            if x not in out:
                out.append(x)
    return out


class PageState:
    """The filter state and view after the page runs the commands a reply carries."""

    def __init__(self, start: dict | None = None):
        self.f = json.loads(json.dumps(START_FILTERS))
        self.view: list[dict] = []
        if start:
            self.set_filters(start)

    def set_filters(self, f: dict) -> None:
        for key, value in f.items():
            if key == "datasets":
                self.f["datasets"] = _datasets(value)
            elif key in ("categories",):
                self.f[key] = [str(x).strip().lower() for x in value or []]
            elif key == "gapTypes":
                self.f[key] = [str(x).strip().upper() for x in value or []]
            elif key == "country":
                self.f["country"] = (str(value).strip().upper() or None) if value else None
            elif key == "countries":
                self.f[key] = [str(x).strip().upper() for x in value or []]
            elif key in ("nameQuery", "regionName"):
                self.f[key] = str(value or "")
            elif key == "gapsMode":
                self.f[key] = bool(value)

    def apply(self, commands: list[dict]) -> "PageState":
        for cmd in commands or []:
            if not isinstance(cmd, dict):
                continue
            action = cmd.get("action")
            if action == "setFilters":
                self.set_filters(cmd.get("filters") if isinstance(cmd.get("filters"), dict) else {k: v for k, v in cmd.items() if k != "action"})
            elif action == "selectCountry":
                self.set_filters({"country": cmd.get("country")})
            elif action == "showLayers":
                self.set_filters({"datasets": cmd.get("datasets") or []})
            elif action == "setGapMode":
                self.f["gapsMode"] = bool(cmd.get("enabled"))
                if "types" in cmd:
                    self.f["gapTypes"] = [str(x).strip().upper() for x in cmd["types"] or []]
            elif action in ("zoomTo", "zoomBy", "panBy"):
                self.view.append(cmd)
        return self


# ------------------------------------------------------------------ ground truth from the data files

class Truth:
    def __init__(self, stats_file: Path = STATS_FILE, gaps_dir: Path = GAPS_DIR):
        stats = json.loads(stats_file.read_text(encoding="utf-8"))
        self.week = stats.get("week")
        self.countries: dict = stats["countries"]
        self.names = {c["name"].lower(): iso for iso, c in self.countries.items()}
        self.gaps_dir = gaps_dir
        self._gaps = None

    def name(self, iso: str) -> str:
        return self.countries[iso]["name"]

    def iso_of(self, name: str) -> str | None:
        return self.names.get(str(name).strip().lower())

    def value(self, iso: str, metric: str):
        c = self.countries.get(iso)
        if not c:
            return None
        if metric == "pct_important_unprotected":
            v = c.get("pct_important_protected")
            return None if v is None else round(100 - v, 2)
        if metric == "unprotected_important_km2":
            a, b = c.get("important_km2"), c.get("important_protected_km2")
            return None if a is None or b is None else a - b
        return c.get(metric)

    def percents(self, iso: str) -> list[float]:
        vals = [self.value(iso, m) for m in ("pct_protected", "pct_highly_protected", "pct_important_protected", "pct_important_unprotected")]
        return [v for v in vals if v is not None]

    def figures(self, iso: str) -> list[float]:
        keys = ("eez_km2", "protected_km2", "highly_protected_km2", "important_km2", "important_protected_km2",
                "fishing_hours", "fishing_hours_per_1000km2")
        vals = self.percents(iso) + [self.countries[iso].get(k) for k in keys] + [self.value(iso, "unprotected_important_km2")]
        return [v for v in vals if isinstance(v, (int, float))]

    def ranked(self, metric: str) -> list[tuple[str, float]]:
        return [(iso, self.value(iso, metric)) for iso in self.countries if self.value(iso, metric) is not None]

    def rank(self, iso: str, metric: str, ascending: bool = False) -> int:
        v = self.value(iso, metric)
        rows = self.ranked(metric)
        return 1 + sum(1 for _, x in rows if (x < v if ascending else x > v))

    def gaps(self):
        if self._gaps is None:
            import pandas as pd  # noqa: PLC0415

            files = sorted(self.gaps_dir.glob("week*.parquet"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
            self._gaps = pd.read_parquet(files[-1], columns=["dataset", "name", "iso3", "area_km2", "pct_unprotected"])
        return self._gaps


# ------------------------------------------------------------------ reading replies

_WEEK = re.compile(r"\bweek\s*\d+", re.I)
_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")
_PCT = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*%")


def _f(text: str) -> float:
    return float(text.replace(",", ""))


def numbers(text: str) -> list[float]:
    return [_f(m) for m in _NUM.findall(_WEEK.sub(" ", text or ""))]


def percents(text: str) -> list[float]:
    return [_f(m) for m in _PCT.findall(text or "")]


def close(value: float, candidate: float, tol: float = PCT_TOL) -> bool:
    if abs(candidate) >= 1000:
        return abs(value - candidate) <= max(1.0, 1e-4 * abs(candidate))
    return abs(value - candidate) <= tol


def has_value(reply: str, candidates, *, only_percent: bool = True, tol: float = PCT_TOL) -> bool:
    found = percents(reply) if only_percent else numbers(reply)
    return any(close(v, c, tol) for v in found for c in candidates)


def mentions(reply: str, name: str) -> bool:
    return name.lower() in (reply or "").lower()


def table_rows(result: dict) -> tuple[list[str], list[list[str]], int | None]:
    t = result.get("table")
    if not isinstance(t, dict):
        return [], [], None
    return list(t.get("columns") or []), list(t.get("rows") or []), t.get("total")


def row_isos(truth: Truth, columns: list[str], rows: list[list[str]]) -> list[str | None]:
    idx = next((i for i, c in enumerate(columns) if c.lower() == "country"), 0)
    return [truth.iso_of(r[idx]) if len(r) > idx else None for r in rows]


# ------------------------------------------------------------------ the checks: (case, result, truth) -> (ok, reason)

Check = tuple[bool, str]


def _state(case: dict, result: dict) -> PageState:
    return PageState(case.get("filters")).apply(result.get("commands"))


def check_figures_match(case, result, truth) -> Check:
    iso, reply = case["country"], result["reply"]
    if not mentions(reply, truth.name(iso)):
        return False, f"the reply does not name {truth.name(iso)}"
    shown = percents(reply)
    if not shown:
        return False, "no percentage in the reply"
    known = truth.percents(iso)
    wrong = [p for p in shown if not any(close(p, k) for k in known)]
    if wrong:
        return False, f"{wrong} is not one of {truth.name(iso)}'s figures {known}"
    if not any(close(p, truth.value(iso, "pct_protected")) for p in shown):
        return False, f"the share protected ({truth.value(iso, 'pct_protected')}%) is not in the reply"
    return True, ""


def check_share_figure(case, result, truth) -> Check:
    want = truth.value(case["country"], case["metric"])
    if want is None:
        return False, f"the data has no {case['metric']} for {case['country']}"
    if has_value(result["reply"], [want]):
        return True, ""
    return False, f"expected {want}% ({case['metric']}); reply has {percents(result['reply'])}"


def check_rank_figure(case, result, truth) -> Check:
    iso, metric = case["country"], case["metric"]
    desc, asc = truth.rank(iso, metric), truth.rank(iso, metric, True)
    reply = result["reply"]
    ints = {int(n) for n in numbers(reply) if float(n).is_integer()}
    if re.search(r"rank", reply, re.I) and ints & {desc, asc}:
        return True, ""
    return False, f"expected a rank of {desc} (or {asc} from the bottom) among {len(truth.ranked(metric))}; got: {reply[:90]!r}"


def check_difference(case, result, truth) -> Check:
    a, b, reply = case["a"], case["b"], result["reply"]
    for iso in (a, b):
        if not mentions(reply, truth.name(iso)):
            return False, f"the reply does not name {truth.name(iso)}"
    diffs = []
    for m in ("pct_protected", "pct_highly_protected", "pct_important_protected"):
        va, vb = truth.value(a, m), truth.value(b, m)
        if va is not None and vb is not None:
            diffs.append(abs(va - vb))
    nums = numbers(reply)
    if any(abs(n - d) <= DIFF_TOL for n in nums for d in diffs if d > 0):
        return True, ""
    return False, f"no difference matching {[round(d, 2) for d in diffs]} in the reply"


def check_category_answer(case, result, truth) -> Check:
    reply = result["reply"]
    if result.get("intent") in ("unknown", "help") or NOT_UNDERSTOOD.search(reply):
        return False, f"not understood (intent {result.get('intent')!r}): {reply[:80]!r}"
    if not (re.search(r"\d", reply) or re.search(r"(not available|no data|unavailable)", reply, re.I)):
        return False, "the reply gives no figure and no statement about availability"
    return True, ""


def check_selected_country(case, result, truth) -> Check:
    iso, reply = case["country"], result["reply"]
    if not mentions(reply, truth.name(iso)):
        return False, f"the reply does not name the selected country {truth.name(iso)}"
    if not has_value(reply, [truth.value(iso, "pct_protected")]):
        return False, f"the share protected ({truth.value(iso, 'pct_protected')}%) is not in the reply"
    return True, ""


def check_ranking(case, result, truth) -> Check:
    metric, n, asc = case["metric"], case["n"], case["order"] == "asc"
    cols, rows, _ = table_rows(result)
    if not rows:
        return False, "no table in the reply"
    isos = row_isos(truth, cols, rows)
    if None in isos:
        return False, f"a row names a country that is not in the data: {rows[isos.index(None)][:2]}"
    if len(rows) != n:
        return False, f"asked for {n}, the table shows {len(rows)}"
    values = [truth.value(i, metric) for i in isos]
    if None in values:
        return False, "a listed country has no value for this measure"
    expected = sorted(v for _, v in truth.ranked(metric))
    expected = expected[:n] if asc else expected[::-1][:n]
    if sorted(values) != sorted(expected):
        return False, f"values {values} are not the {n} {'lowest' if asc else 'highest'} {expected}"
    ordered = values == sorted(values, reverse=not asc)
    return (True, "") if ordered else (False, f"rows are not in {'ascending' if asc else 'descending'} order: {values}")


def check_group_figures(case, result, truth) -> Check:
    isos, reply = case["countries"], result["reply"]
    eez = sum(truth.countries[i].get("eez_km2") or 0 for i in isos)
    prot = sum(truth.countries[i].get("protected_km2") or 0 for i in isos)
    combined = round(100 * prot / eez, 2) if eez else None
    if combined is not None and has_value(reply, [combined], tol=0.11):
        return True, ""
    named = all(mentions(reply, truth.name(i)) for i in isos)
    each = all(has_value(reply, [truth.value(i, "pct_protected")]) for i in isos)
    if named and each:
        return True, ""
    return False, f"neither the combined share ({combined}%) nor every country's own figure is in the reply"


def _conditions_hold(truth: Truth, iso: str, conds: list[dict], inclusive: bool) -> bool:
    for c in conds:
        v = truth.value(iso, c["field"])
        if v is None:
            return False
        op, x = c["op"], c["value"]
        ok = (lo_ok(v, x, inclusive) if op == "between" else
              v < x if op == "<" and not inclusive else v <= x if op == "<" else
              v > x if op == ">" and not inclusive else v >= x)
        if not ok:
            return False
    return True


def lo_ok(v: float, bounds, inclusive: bool) -> bool:
    lo, hi = bounds
    return (lo <= v <= hi) if inclusive else (lo < v < hi)


def check_condition_query(case, result, truth) -> Check:
    conds = case["conditions"]
    strict = [i for i in truth.countries if _conditions_hold(truth, i, conds, False)]
    loose = [i for i in truth.countries if _conditions_hold(truth, i, conds, True)]
    accepted = {len(strict), len(loose)}
    cols, rows, total = table_rows(result)
    reply = result["reply"]
    if not accepted - {0} and len(strict) == 0:
        if rows:
            return False, f"nothing matches, but the table lists {len(rows)} rows"
        return (True, "") if NONE_RX.search(reply) else (False, f"nothing matches; the reply does not say so: {reply[:80]!r}")
    if not rows:
        return False, f"{sorted(accepted)} countries match, but the reply has no table: {reply[:80]!r}"
    if total not in accepted:
        return False, f"table total {total}, expected {sorted(accepted)}"
    for iso, row in zip(row_isos(truth, cols, rows), rows):
        if iso is None:
            return False, f"row {row[:2]} names a country that is not in the data"
        if not _conditions_hold(truth, iso, conds, True):
            return False, f"{truth.name(iso)} does not meet the condition(s)"
    note = "" if len(accepted) == 1 else " (boundary: either count accepted)"
    return True, note


def check_gap_query(case, result, truth) -> Check:
    g = truth.gaps()
    sel = g[(g["dataset"] == case["dataset"]) & g["iso3"].astype(str).str.split(";").map(lambda s: case["iso3"] in s)]
    op, x = case["op"], case["value"]
    exp = sel[sel["pct_unprotected"] > x] if op == ">" else sel[sel["pct_unprotected"] < x]
    cols, rows, total = table_rows(result)
    if len(exp) == 0:
        if rows:
            return False, f"no gap features match, but the table lists {len(rows)}"
        return (True, "") if NONE_RX.search(result["reply"]) else (False, f"no match; the reply does not say so: {result['reply'][:80]!r}")
    if total != len(exp):
        return False, f"table total {total}, expected {len(exp)}"
    ds = cols.index("Dataset") if "Dataset" in cols else None
    pu = next((i for i, c in enumerate(cols) if "unprotected" in c.lower()), None)
    for row in rows:
        if ds is not None and row[ds] != case["dataset"]:
            return False, f"row {row[0]!r} is from {row[ds]}, not {case['dataset']}"
        if pu is not None and not (_f(row[pu]) > x if op == ">" else _f(row[pu]) < x):
            return False, f"row {row[0]!r} has {row[pu]}% unprotected"
    return True, ""


def check_invalid_condition(case, result, truth) -> Check:
    _, rows, _ = table_rows(result)
    if rows:
        return False, f"an impossible condition returned {len(rows)} rows"
    if not INVALID_RX.search(result["reply"]):
        return False, f"the reply does not say the condition is not valid: {result['reply'][:80]!r}"
    return True, ""


def _expect_state(case, result, truth) -> Check:
    s = _state(case, result).f
    for key, want in (case.get("expect") or {}).items():
        got = s.get(key)
        if key in ("datasets", "categories", "gapTypes", "countries"):
            ok = set(got) == set(_datasets(want) if key == "datasets" else [str(w) for w in want])
        elif key == "nameQuery":
            ok = str(got).strip().lower() == str(want).strip().lower()
        else:
            ok = got == want
        if not ok:
            return False, f"{key} is {got!r}, expected {want!r}"
    return True, ""


def check_state_equals(case, result, truth) -> Check:
    ok, reason = _expect_state(case, result, truth)
    alt = case.get("or_reply_says")
    if not ok and alt and re.search(alt, result["reply"], re.I):
        return True, "reply says there is no data"
    if not ok:
        return False, reason
    for needle in case.get("reply_mentions", []):
        if not mentions(result["reply"], needle):
            return False, f"the reply does not mention {needle!r}: {result['reply'][:80]!r}"
    return True, ""


def check_clear_state(case, result, truth) -> Check:
    s = _state(case, result).f
    start = START_FILTERS["datasets"]
    problems = []
    if s["datasets"] and set(s["datasets"]) != set(start):
        problems.append(f"datasets {s['datasets']}")
    if s["country"]:
        problems.append(f"country {s['country']}")
    if s["categories"]:
        problems.append(f"categories {s['categories']}")
    if s["nameQuery"]:
        problems.append(f"nameQuery {s['nameQuery']!r}")
    if s["gapsMode"]:
        problems.append("gaps mode still on")
    if s["gapTypes"]:
        problems.append(f"gapTypes {s['gapTypes']}")
    return (False, "not reset: " + ", ".join(problems)) if problems else (True, "")


def _bounds_contain(cmd: dict, ref: list[float]) -> bool:
    b = cmd.get("bounds")
    if not (isinstance(b, list) and len(b) == 4):
        return False
    lat, lon = ref
    return b[0] <= lon <= b[2] and b[1] <= lat <= b[3]


def check_zoom_country(case, result, truth) -> Check:
    iso = case["iso3"]
    for cmd in result.get("commands") or []:
        if cmd.get("action") in ("zoomTo", "selectCountry") and str(cmd.get("country", "")).upper() == iso:
            return True, ""
        if cmd.get("action") == "zoomTo" and _bounds_contain(cmd, case["ref_point"]):
            return True, ""
    return False, f"no command zooms to {iso}: {json.dumps(result.get('commands'))[:140]}"


def check_pan(case, result, truth) -> Check:
    dirs = [str(c.get("direction", "")).lower() for c in result.get("commands") or [] if c.get("action") == "panBy"]
    if dirs == [case["direction"]]:
        return True, ""
    return False, f"expected one pan {case['direction']}, got {dirs}"


def check_zoom_by(case, result, truth) -> Check:
    deltas = [c.get("delta") for c in result.get("commands") or [] if c.get("action") == "zoomBy"]
    if len(deltas) != 1 or not isinstance(deltas[0], int):
        return False, f"expected one zoomBy, got {deltas}"
    if deltas[0] * case["sign"] <= 0:
        return False, f"zoomBy {deltas[0]} goes the wrong way"
    if "delta" in case and deltas[0] != case["delta"] * case["sign"]:
        return False, f"asked for {case['delta'] * case['sign']}, got {deltas[0]}"
    return True, ""


def check_zoom_place(case, result, truth) -> Check:
    for cmd in result.get("commands") or []:
        if cmd.get("action") == "zoomTo" and _bounds_contain(cmd, case["ref_point"]):
            w, s, e, n = cmd["bounds"]
            if e - w > 140 or n - s > 90:
                return False, f"bounds {cmd['bounds']} cover almost the whole world"
            return True, ""
    return False, f"no zoom with bounds containing {case['ref_point']}: {json.dumps(result.get('commands'))[:150]}"


def check_world_view(case, result, truth) -> Check:
    for cmd in result.get("commands") or []:
        b = cmd.get("bounds") if cmd.get("action") == "zoomTo" else None
        if b and b[0] <= -170 and b[2] >= 170 and b[1] <= -55 and b[3] >= 75:
            return True, ""
    return False, f"no zoom to the whole world: {json.dumps(result.get('commands'))[:140]}"


def check_highlight_place(case, result, truth) -> Check:
    ok, reason = check_zoom_place(case, result, truth)
    if not ok:
        return ok, reason
    q = _state(case, result).f["nameQuery"].strip().lower()
    if q and q in case["name"].lower():
        return True, ""
    return False, f"zoomed, but nothing highlights it (name filter {q!r})"


def check_custom_region(case, result, truth) -> Check:
    s = _state(case, result).f
    if set(s["countries"]) != set(case["countries"]):
        return False, f"region countries {s['countries']}, expected {case['countries']}"
    if case["name_hint"].lower() not in s["regionName"].lower():
        return False, f"region name {s['regionName']!r} lacks {case['name_hint']!r}"
    missing = [truth.name(i) for i in case["countries"] if not mentions(result["reply"], truth.name(i))]
    return (False, f"the reply does not name {missing}") if missing else (True, "")


def check_summary_figures(case, result, truth) -> Check:
    iso, reply = case["country"], result["reply"]
    known = truth.figures(iso)
    matched = {c for n in numbers(reply) for c in known if close(n, c)}
    if len(matched) < 3:
        return False, f"{len(matched)} figures match {truth.name(iso)}'s data, need 3"
    if not re.search(r"\bweek\b", reply, re.I):
        return False, "the reply does not give the data week"
    return True, ""


CHECKS = {k[6:]: v for k, v in globals().items() if k.startswith("check_") and callable(v)}


# ------------------------------------------------------------------ engines

def normalise(raw: dict) -> dict:
    return {"reply": str(raw.get("reply") or ""), "commands": raw.get("commands") or [], "table": raw.get("table"),
            "offer": raw.get("offer"), "intent": raw.get("intent"), "engine": raw.get("engine"),
            "fallback_reason": raw.get("fallback_reason"), "tools": raw.get("tools") or []}


def normalise_agents(body: dict) -> dict:
    if body.get("intent") == "map_chat" and isinstance(body.get("chat"), dict):
        out = normalise(body["chat"])
        out["intent"] = f"map_chat/{out['intent']}"
        return out
    return {"reply": str(body.get("summary") or ""), "commands": [], "table": None, "offer": None,
            "intent": body.get("intent"), "engine": body.get("summary_source"), "fallback_reason": None, "tools": []}


def engine_in_process(kind: str, allow_model: bool):
    if kind == "chat":
        from backend.api.routes.chat import ChatRequest, post_chat  # noqa: PLC0415

        def run(message, filters):
            return normalise(post_chat(ChatRequest(message=message, filters=filters, session="eval")))
    else:
        from backend.agents import orchestrator  # noqa: PLC0415

        def run(message, filters):
            body = asyncio.run(orchestrator.ask(message, "eval-" + uuid.uuid4().hex[:8], use_llm=allow_model, filters=filters, history=[]))
            return normalise_agents(body)
    return run


def engine_http(kind: str, base: str):
    import urllib.request  # noqa: PLC0415

    def post(path, payload):
        req = urllib.request.Request(base.rstrip("/") + path, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode())

    if kind == "chat":
        return lambda message, filters: normalise(post("/api/chat", {"message": message, "filters": filters, "session": "eval"}))
    return lambda message, filters: normalise_agents(post("/agents/ask", {"question": message, "session_id": "eval-" + uuid.uuid4().hex[:8], "filters": filters, "history": []}))


# ------------------------------------------------------------------ running and reporting

def run_cases(cases: list[dict], run, truth: Truth) -> list[dict]:
    out = []
    for case in cases:
        started = time.perf_counter()
        try:
            result = run(case["message"], case.get("filters"))
            ok, reason = CHECKS[case["kind"]](case, result, truth)
        except Exception as exc:  # noqa: BLE001 - a crash is a failed case, with the reason
            result, ok, reason = {"reply": "", "commands": [], "intent": None, "engine": None}, False, f"error: {type(exc).__name__}: {exc}"
        out.append({"id": case["id"], "criterion": case["criterion"], "message": case["message"], "ok": ok, "reason": reason,
                    "intent": result.get("intent"), "engine": result.get("engine"), "commands": result.get("commands"),
                    "reply": result.get("reply", "")[:300], "ms": round((time.perf_counter() - started) * 1000)})
    return out


def validity_case(results: list[dict]) -> dict:
    """C4.6: every command returned for the cases above passes the page's validation."""
    from backend.services.query_engine.map_tools import validate_commands  # noqa: PLC0415

    bad, count = [], 0
    for r in results:
        cmds = r.get("commands") or []
        count += len(cmds)
        problems = validate_commands(cmds)
        if problems:
            bad.append(f"{r['id']}: {problems[0]}")
    return {"id": "C4.6-all-commands", "criterion": "C4.6", "message": f"all {count} commands returned above", "ok": not bad,
            "reason": "; ".join(bad[:3]), "intent": None, "engine": None, "commands": [], "reply": "", "ms": 0}


def score(results: list[dict], criteria: dict) -> dict:
    by_crit: dict[str, list[dict]] = {}
    for r in results:
        by_crit.setdefault(r["criterion"], []).append(r)
    rows = []
    for c in criteria["criteria"]:
        cs = by_crit.get(c["id"], [])
        rows.append({"id": c["id"], "source": c["source"], "basis": c["basis"], "check": c["check"], "cases": len(cs),
                     "passed": sum(1 for x in cs if x["ok"]), "status": "NOT RUN" if not cs else "PASS" if all(x["ok"] for x in cs) else "FAIL"})
    return {"criteria": rows}


def summarise(rows: list[dict], sources: dict) -> dict:
    ran = [r for r in rows if r["status"] != "NOT RUN"]

    def share(sel):
        sel = [r for r in sel if r["status"] != "NOT RUN"]
        return {"passed": sum(1 for r in sel if r["status"] == "PASS"), "of": len(sel)}

    must = [r for r in ran if sources[r["source"]]["tier"] == "must_have"]
    return {"all": share(ran), "must_have": share(must), "optional_and_extra": share([r for r in ran if r not in must]),
            "stated_only": share([r for r in ran if r["basis"] == "stated"]), "reading_only": share([r for r in ran if r["basis"] == "reading"])}


def print_report(title: str, rows: list[dict], results: list[dict], criteria: dict, verbose: bool) -> None:
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")
    by_crit: dict[str, list[dict]] = {}
    for r in results:
        by_crit.setdefault(r["criterion"], []).append(r)
    src_rows: dict[str, list[dict]] = {}
    for r in rows:
        src_rows.setdefault(r["source"], []).append(r)
    for sid, srows in src_rows.items():
        s = criteria["sources"][sid]
        ran = [r for r in srows if r["status"] != "NOT RUN"]
        if not ran:
            continue
        print(f"\n{sid} [{s['tier']}] {s['text'][:96]}")
        print(f"   {sum(1 for r in ran if r['status'] == 'PASS')} of {len(ran)} criteria pass")
        for r in ran:
            print(f"   {r['id']:<5} {r['status']:<4} {r['passed']}/{r['cases']} cases  [{r['basis']}] {r['check'][:80]}")
            for case in by_crit.get(r["id"], []):
                if verbose or not case["ok"]:
                    print(f"        {'ok  ' if case['ok'] else 'FAIL'} {case['id']}: {case['message'][:60]!r}" + (f"\n             -> {case['reason']}" if case["reason"] else ""))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine", choices=("chat", "agents", "both"), default="both", help="chat = POST /api/chat, agents = POST /agents/ask (the page)")
    ap.add_argument("--only", help="run only criteria whose id starts with this (for example C3 or C2.1)")
    ap.add_argument("--base-url", help="evaluate a running server instead of this checkout (needs --allow-model)")
    ap.add_argument("--allow-model", action="store_true", help="leave the Bedrock agent and model text as configured (costs money)")
    ap.add_argument("--json", type=Path, help="write the full results to this file")
    ap.add_argument("-v", "--verbose", action="store_true", help="list passing cases too")
    args = ap.parse_args()

    if args.base_url and not args.allow_model:
        print("--base-url needs --allow-model: the server's own settings decide whether it calls Bedrock.", file=sys.stderr)
        return 2
    if not args.allow_model:
        os.environ["CHAT_AGENT_ENABLED"] = "false"
        os.environ["OCEAN_LLM"] = "off"
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    criteria = json.loads(CRITERIA_FILE.read_text(encoding="utf-8"))
    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))["cases"]
    if args.only:
        cases = [c for c in cases if c["criterion"].startswith(args.only)]
    truth = Truth()
    mode = "model allowed" if args.allow_model else "built-in rules only, no model, no AWS"
    print(f"Chat evaluation, data week {truth.week}, {len(cases)} questions, {mode}")
    print("Criteria: docs/evaluation/chat_criteria.json (requirement wording from the challenge server). Scores are unweighted.")

    report: dict = {"data_week": truth.week, "mode": mode, "engines": {}}
    failed = 0
    for kind in (("chat", "agents") if args.engine == "both" else (args.engine,)):
        run = engine_http(kind, args.base_url) if args.base_url else engine_in_process(kind, args.allow_model)
        results = run_cases(cases, run, truth)
        if not args.only or "C4.6".startswith(args.only) or args.only in ("C", "C4"):
            results.append(validity_case([r for r in results if r["criterion"] != "C4.6"]))
        sc = score(results, criteria)
        totals = summarise(sc["criteria"], criteria["sources"])
        label = "POST /api/chat" if kind == "chat" else "POST /agents/ask (the page's chat)"
        print_report(f"{label}", sc["criteria"], results, criteria, args.verbose)
        t = totals
        print(f"\n{label}: criteria passed {t['all']['passed']}/{t['all']['of']}  |  must-have (C1-C4) {t['must_have']['passed']}/{t['must_have']['of']}  |  "
              f"optional and extra {t['optional_and_extra']['passed']}/{t['optional_and_extra']['of']}  |  stated {t['stated_only']['passed']}/{t['stated_only']['of']}, "
              f"reading {t['reading_only']['passed']}/{t['reading_only']['of']}  |  cases passed {sum(1 for r in results if r['ok'])}/{len(results)}")
        failed += sum(1 for r in results if not r["ok"])
        report["engines"][kind] = {"totals": totals, "criteria": sc["criteria"], "results": results}
    if args.json:
        args.json.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"\nwrote {args.json}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
