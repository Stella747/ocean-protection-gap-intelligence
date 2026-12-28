"""Explanation Agent: analytical outputs -> plain language.

Two layers, so the answer is always correct even without an LLM:
1. Deterministic "risk factors" per ranked unit, generated from the numbers
   (these are what the API returns in `risk_factors`).
2. An executive summary written by Claude on Bedrock from those same facts.
   It is rejected - and a template used instead - if it contains any number
   that isn't in the facts (backend/agents/llm.py:grounded).
"""
from __future__ import annotations

import json
import math

import pandas as pd

from backend.agents import llm
from backend.agents.base import Agent, Blackboard, register

FACTOR_LABELS = {
    "fishing_pressure": "fishing pressure",
    "protection_gap": "protection gap",
    "species_sensitivity": "species sensitivity",
    "biodiversity_value": "biodiversity value",
    "human_impact": "human activity pressure",
}


def _num(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else v


def unit_label(unit: str, row: pd.Series) -> str:
    if unit == "habitats":
        return f"{row['name']} ({row['dataset']})"
    if unit == "protected_areas":
        return f"{row['name']} ({row['dataset']}{', proposed' if row['region_type'] == 'proposed_protected_area' else ''})"
    return str(row["name"])


def reasons(unit: str, row: pd.Series, coverage: dict) -> list[str]:
    """Why this unit scores as it does - every phrase traceable to data."""
    out = []
    gap = _num(row.get("f_protection_gap"))
    if unit == "habitats":
        pct = _num(row.get("pct_protected"))
        if pct is not None:
            out.append("Entirely outside any MPA/OECM in force" if pct == 0 else
                       f"{100 - pct:.0f}% of the site lies outside any MPA/OECM in force")
        if row.get("n_threatened_shark_ray", 0):
            sp = row.get("shark_ray_species")
            names = ", ".join(sp[:3]) if isinstance(sp, list) else ""
            out.append(f"Designated for {int(row['n_threatened_shark_ray'])} threatened shark/ray species"
                       + (f": {names}" if names else ""))
        elif row.get("n_threatened", 0):
            out.append(f"{int(row['n_threatened'])} threatened trigger species"
                       + (f", {int(row['n_critically_endangered'])} Critically Endangered"
                          if row.get("n_critically_endangered", 0) else ""))
        conv = row.get("converging_types") or []
        if conv:
            out.append("Overlaps other important areas: " + ", ".join(conv))
    elif unit == "protected_areas":
        if row["region_type"] == "proposed_protected_area":
            out.append("Proposed but not yet in force")
        elif str(row.get("no_take")) != "All":
            cat = row.get("iucn_cat") or "not reported"
            out.append(f"Management category {cat}" + ("" if cat in ("Ia", "Ib", "II") else
                                                     " (not a highly/fully protected category)"))
        out.append(f"Overlaps {int(row['n_important_overlapped'])} important area(s)")
        if row.get("n_threatened_shark_ray", 0):
            out.append(f"Covers habitat of {int(row['n_threatened_shark_ray'])} threatened shark/ray species")
        sens = _num(row.get("f_species_sensitivity"))
        if sens is not None and sens >= 0.8:
            out.append("Overlapping KBAs hold Endangered or Critically Endangered species")
    else:
        if gap is not None:
            out.append(f"{gap * 100:.0f}% of important-area extent is outside MPAs/OECMs")
        out.append(f"{int(row['n_fully_unprotected'])} of {int(row['n_sites'])} important sites entirely unprotected")
        if row.get("n_threatened_shark_ray", 0):
            out.append(f"{int(row['n_threatened_shark_ray'])} threatened shark/ray trigger records in its KBAs")
        if row.get("n_threatened_species_sites", 0):
            out.append(f"{int(row['n_threatened_species_sites'])} sites with threatened trigger species")
    fishing = _fishing_reason(unit, row) if coverage.get("fishing_pressure", {}).get("available") else None
    if fishing:
        out.append(fishing)
    for f, label in FACTOR_LABELS.items():
        if not coverage.get(f, {}).get("available"):
            out.append(f"{label.capitalize()} not assessed (no data yet)")
    return out


def _fishing_reason(unit: str, row: pd.Series) -> str | None:
    """One phrase on fishing pressure (Global Fishing Watch AIS, 2024), from the data only."""
    f = _num(row.get("f_fishing_pressure"))
    if f is None:
        return "Fishing pressure not assessed here (the site touches no national waters covered by the AIS grid)"
    if unit == "regions":
        return f"Fishing pressure factor {f:.2f} of 1 on average across its sites (AIS fishing effort, 2024)"
    density = _num(row.get("fishing_hours_per_km2"))
    if density == 0:
        return "No AIS-recorded fishing in 2024 (small-scale fishing without AIS is not visible)"
    if row.get("fishing_scope") == "adjacent":
        where = "in the waters next to the site (within about 5 km)"
    else:
        where = "inside the protected area" if unit == "protected_areas" else "in the site"
    gear = str(row.get("main_gear") or "").replace("_", " ")
    level = "High" if f >= 0.7 else "Moderate" if f >= 0.4 else "Low"
    amount = f"{density:.2f} hours per km2" if density is not None else f"factor {f:.2f}"
    return f"{level} AIS fishing effort {where} in 2024: {amount}" + (f", mainly {gear}" if gear and gear != "none" else "")


def facts_for(unit: str, ranking: pd.DataFrame, coverage: dict, model: dict, scope: dict) -> dict:
    items = []
    for _, r in ranking.iterrows():
        items.append({
            "name": unit_label(unit, r),
            "threat_score": _num(r["threat_score"]),
            "confidence": _num(r["confidence"]),
            "factors": {FACTOR_LABELS[f]: (round(v, 2) if (v := _num(r.get(f"f_{f}"))) is not None else "no data")
                        for f in FACTOR_LABELS},
            "reasons": reasons(unit, r, coverage),
        })
    return {"unit": unit, "scope": {k: v.get("name") for k, v in scope.items() if isinstance(v, dict)},
            "top": items, "factors_without_data": model.get("factors_without_data", [])}


SYSTEM = (
    "You write short executive summaries for WWF conservation staff from computed facts. "
    "Use ONLY the facts provided. Do not add numbers, places, species or claims that are not in the facts. "
    "Do not recommend specific legal designations. Mention which factors were not assessed and that "
    "findings are indicative only. Plain language, no markdown headings, at most 120 words."
)


def template_summary(facts: dict) -> str:
    if not facts["top"]:
        return "No units matched this question in the selected scope."
    t = facts["top"][0]
    missing = ", ".join(FACTOR_LABELS.get(f, f) for f in facts["factors_without_data"])
    lines = [f"Highest-ranked: {t['name']} - threat score {t['threat_score']}/10 "
             f"(confidence {round(t['confidence'] * 100)}%)."]
    lines += [f"- {r}" for r in t["reasons"][:4]]
    if len(facts["top"]) > 1:
        lines.append("Next: " + "; ".join(f"{x['name']} ({x['threat_score']})" for x in facts["top"][1:4]) + ".")
    if missing:
        lines.append(f"Not assessed for lack of data: {missing}. Findings are indicative only.")
    return "\n".join(lines)


@register
class ExplanationAgent(Agent):
    name = "explanation"
    role = "Turn scores into reasons and an executive summary (LLM, strictly grounded in computed facts)."
    reads = ("ranking", "model")
    writes = ("facts", "summary", "summary_source")

    async def run(self, bb: Blackboard) -> None:
        unit = bb.get("unit", "habitats")
        facts = facts_for(unit, bb.get("ranking"), bb.get("coverage", {}), bb.get("model"), bb.get("scope", {}))
        bb.put("facts", facts, self.name)
        summary, source = template_summary(facts), "template"
        if facts["top"] and bb.get("use_llm", True):
            prompt = (f"Question: {bb.question}\n\nFacts (JSON):\n{json.dumps(facts, ensure_ascii=False)}\n\n"
                      "Write the executive summary.")
            reply = await self.offload(llm.converse, SYSTEM, prompt, max_tokens=400)
            if reply and llm.grounded(reply, facts):
                summary, source = reply, "llm"
            elif reply:
                bb.send(self.name, "orchestrator", "warning", "LLM summary rejected (ungrounded numbers); template used")
        bb.put("summary", summary, self.name)
        bb.put("summary_source", source, self.name)
