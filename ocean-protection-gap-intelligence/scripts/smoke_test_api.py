"""Smoke-test the running API against real data: geographic regions, the
multi-agent system and country search / protection.

/regions, /gaps and the other team endpoints are covered by backend/tests
(pytest) and scripts/smoke_check.py.

Start the API first:  python -m uvicorn backend.api.main:app --port 8000
Then run:             python scripts/smoke_test_api.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from urllib.parse import quote

BASE = os.environ.get("SMOKE_BASE", "http://localhost:8000")
failures = 0


def get(path: str):
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(BASE + path, timeout=300) as resp:
            body = resp.read()
            return resp.status, json.loads(body), len(body), time.perf_counter() - start
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:  # e.g. plain-text "Internal Server Error"
            body = {"detail": raw.decode("utf-8", "replace")}
        return err.code, body, 0, time.perf_counter() - start


def post(path: str, payload: dict):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return resp.status, json.loads(resp.read()), time.perf_counter() - start
    except urllib.error.HTTPError as err:
        return err.code, {}, time.perf_counter() - start


def check(label: str, ok: bool, detail: str) -> None:
    global failures
    failures += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {label}: {detail}")


# --- geographic regions (WWF's "regions": groupings like Arctic / Latin America) ---
s, body, _, _ = get("/geo-regions")
kinds = Counter(r["kind"] for r in body.get("regions", []))
check("/geo-regions catalogue: sea areas + UN regions", s == 200 and kinds["sea"] >= 100 and kinds["un"] >= 25, str(dict(kinds)))

for text, expected in [
    ("Arctic", "sea-arctic-ocean"), ("Latin America", "un-latin-america-and-the-caribbean"),
    ("Mediterranean", "sea-mediterranean-sea"), ("coral sea", "sea-coral-sea"), ("Melanesia", "un-melanesia"),
    ("Caribbean Sea (sea area)", "sea-caribbean-sea"), ("Caribbean (UN region)", "un-caribbean"),
]:
    s, body, _, _ = get(f"/geo-regions/search?q={quote(text)}")
    got = (body.get("match") or {}).get("id")
    check(f"region search '{text}'", s == 200 and got == expected, f"-> {got}")

s, body, _, _ = get("/geo-regions/search?q=Pacific")
check("'Pacific' is ambiguous -> both oceans", body.get("match") is None and
      {"sea-north-pacific-ocean", "sea-south-pacific-ocean"} <= {c["id"] for c in body.get("candidates", [])},
      str([c["id"] for c in body.get("candidates", [])]))

s, body, _, _ = get("/geo-regions/un-latin-america-and-the-caribbean")
st = body.get("stats") or {}
check("UN region details: countries + rolled-up stats", s == 200 and len(body.get("countries", [])) >= 40
      and st.get("pct_protected") is not None and 0 <= st["pct_protected"] <= 100,
      f"{len(body.get('countries', []))} countries, {body.get('site_count')} sites, protected {st.get('pct_protected')}%")

s, body, _, _ = get("/geo-regions/sea-arctic-ocean")
check("sea area includes its high seas", s == 200 and body.get("high_seas_km2", 0) > 1e6 and body.get("stats") is None,
      f"national {body.get('national_waters_km2')} high seas {body.get('high_seas_km2')}")

s, body, size, _ = get("/geo-regions/sea-mediterranean-sea/geometry")
check("region outline is GeoJSON", s == 200 and body.get("type") == "FeatureCollection" and body.get("features"),
      f"{len(body.get('features', []))} pieces, {size / 1e6:.2f} MB")

s, body, _, _ = get("/geo-regions/sea-black-sea")
check("disputed sovereignty keeps its waters (Ukraine in the Black Sea)",
      any(c["iso3"] == "UKR" for c in body.get("countries", [])), str([c["iso3"] for c in body.get("countries", [])]))

s, _, _, _ = get("/geo-regions/nope")
check("unknown region -> 404", s == 404, f"status {s}")

# --- multi-agent system (use_llm=false: deterministic and free to run) ---
s, body, _, _ = get("/agents")
names = {a["name"] for a in body.get("agents", [])}
check("/agents lists the specialised agents", s == 200 and {"data_collection", "spatial_analysis", "risk_assessment",
      "explanation", "recommendation", "mapping"} <= names, str(sorted(names)))

FORMAT = ("location", "threat_score", "confidence", "risk_factors", "recommendations")
sid = None
for q, intent in [("Which shark habitats are most threatened?", "threatened_habitats"),
                  ("Which protected areas require conservation intervention?", "protected_area_intervention"),
                  ("What regions have the highest biodiversity risk?", "regional_biodiversity_risk")]:
    s, r, secs = post("/agents/ask", {"question": q, "session_id": sid, "use_llm": False})
    sid = r.get("session_id", sid)
    ok = (s == 200 and r.get("intent") == intent and all(k in r for k in FORMAT)
          and 1 <= (r["threat_score"] or 0) <= 10 and 0 < r["confidence"] <= 1
          and r["ranking"] and all(1 <= x["threat_score"] <= 10 for x in r["ranking"])
          and [x["threat_score"] for x in r["ranking"]] == sorted((x["threat_score"] for x in r["ranking"]), reverse=True)
          # fishing pressure is assessed since 30 Nov (GFW); human pressure still has no data
          and "fishing pressure" not in r.get("not_assessed", [])
          and "human activity pressure" in r.get("not_assessed", []))
    check(f"agents: '{q[:40]}...'", ok,
          f"{r.get('location')} {r.get('threat_score')}/10 conf {r.get('confidence')} ({secs:.1f}s)")

s, r, _ = post("/agents/ask", {"question": "Which ISRAs overlap with intense fishing activity?", "use_llm": False})
check("agents: ISRA x fishing is 'not assessed', nothing estimated",
      s == 200 and r.get("threat_score") is None and r.get("confidence") == 0 and r.get("ranking") == []
      and "ISRA" in r.get("not_assessed", []), str(r.get("not_assessed")))

s, r, _ = post("/agents/ask", {"question": "Show evidence supporting the risk assessment.", "session_id": sid,
                               "use_llm": False})
check("agents: evidence follow-up uses the session's previous answer",
      s == 200 and r.get("intent") == "evidence" and r.get("about_question", "").startswith("What regions")
      and r.get("evidence", {}).get("model", {}).get("weights"), r.get("about_question", ""))

s, r, _ = post("/agents/ask", {"question": "Which shark habitats are most threatened in Indonesia?", "use_llm": False})
check("agents: scope extracted (country)", s == 200 and r.get("scope", {}).get("country") == "Indonesia",
      str(r.get("scope")))
s, r, _ = post("/agents/ask", {"question": "x"})
check("agents: too-short question -> 422", s == 422, f"status {s}")
# The week 3+ chat must-haves, through the one chat on the page (map_chat -> team chat engine).
FILTERS = {"datasets": ["MPA", "OECM", "EBSA", "IMMA"], "country": None, "countries": [], "categories": [],
           "nameQuery": "", "gapsMode": False, "gapTypes": []}
for q, want, label in [
    ("How protected is Fiji?", None, "insight for a country"),
    ("countries with less than 10% protected", "table", "query by conditions"),
    ("show only KBAs", "setFilters", "change filters"),
    ("zoom to the Sargasso Sea", "zoomTo", "move the map"),
]:
    s, r, _ = post("/agents/ask", {"question": q, "filters": FILTERS, "use_llm": False})
    c = r.get("chat") or {}
    actions = [x.get("action") for x in c.get("commands", [])]
    ok = (s == 200 and r.get("intent") == "map_chat" and c.get("reply")
          and (want is None or (want == "table" and c.get("table")) or want in actions))
    check(f"chat must-have: {label} ('{q}')", ok, f"{actions} | {str(c.get('reply'))[:70]}")

for q in ("how are you", "tell me a joke"):
    s, r, _ = post("/agents/ask", {"question": q, "use_llm": False})
    check(f"agents: '{q}' is conversation, not a ranking",
          s == 200 and r.get("intent") == "general" and r.get("ranking") == [] and r.get("map") is None
          and r.get("summary"), str(r.get("summary"))[:80])

# --- /countries/{iso3}/protection ---
for iso3 in ("FRA", "AUS", "PHL", "GBR", "USA", "CAN", "fra"):
    s, body, _, secs = get(f"/countries/{iso3}/protection")
    check(f"protection {iso3} is fast (precomputed)", secs < 2, f"{secs:.2f}s")
    keys = ("pct_protected", "pct_highly_protected", "pct_proposed", "pct_important_protected")
    vals = {k: body.get(k) for k in keys}
    in_range = all(v is None or 0 <= v <= 100 for v in vals.values())
    check(
        f"protection {iso3}",
        s == 200 and in_range and body.get("name") and "pct_proposed" in body,
        f"{body.get('name')} datasets={body.get('datasets')} {vals} eez={body.get('eez_area_km2')} ({secs:.1f}s)",
    )

# --- country search by name or code ---
for text, expected in [
    ("FRA", "FRA"), ("fra", "FRA"), ("France", "FRA"), ("Russia", "RUS"),
    ("Ivory Coast", "CIV"), ("côte d'ivoire", "CIV"), ("United Kingdom", "GBR"),
    ("UK", "GBR"), ("Philippines (PHL)", "PHL"), ("germ", "DEU"),
    # "high seas" -> ABNJ is not expected: build_data.py ignores ABNJ as a country (team convention).
]:
    s, body, _, _ = get(f"/countries/search?q={quote(text)}")
    got = (body.get("match") or {}).get("iso3")
    check(f"search '{text}'", s == 200 and got == expected, f"-> {got} (expected {expected})")

s, body, _, _ = get("/countries/search?q=new")
cands = {c["iso3"] for c in body.get("candidates", [])}
check("ambiguous 'new' -> candidates", body.get("match") is None and {"NZL", "NCL"} <= cands, str(sorted(cands)))

s, body, _, _ = get("/countries/search?q=Bolivia")
check("landlocked 'Bolivia' -> no_data", body.get("match") is None and (body.get("no_data") or {}).get("iso3") == "BOL", str(body.get("no_data")))

s, body, _, _ = get("/countries/search?q=zzz")
check("gibberish -> nothing", body.get("match") is None and not body.get("candidates") and not body.get("no_data"), "ok")

s, _, _, _ = get("/countries/search?q=")
check("empty query -> 422", s == 422, f"status {s}")

s, body, _, _ = get("/countries")
details = body.get("details", [])
check(
    "/countries keeps code list + adds names",
    isinstance(body.get("countries"), list) and body["countries"] and isinstance(body["countries"][0], str)
    and any(d == {"iso3": "FRA", "name": "France"} for d in details),
    f"{len(body.get('countries', []))} codes, {len(details)} named",
)

s, _, _, _ = get("/countries/XXX/protection")
check("protection unknown country -> 404", s == 404, f"status {s}")

print(f"\n{failures} failure(s)")
sys.exit(1 if failures else 0)
