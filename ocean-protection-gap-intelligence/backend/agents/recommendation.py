"""Recommendation Agent: prioritised conservation actions.

Rule-based on purpose: every recommendation is tied to the factor that
triggered it, so it can be traced and challenged. Actions that need data we
don't have (enforcement targeting needs fishing data) are reported as data
gaps, not as recommendations. Indicative only - not a recommendation to
designate any specific area (see the site banner).
"""
from __future__ import annotations

import math

import pandas as pd

from backend.agents.base import Agent, Blackboard, register
from backend.agents.explanation import unit_label


def _v(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


def priority(score: float | None) -> str:
    if score is None:
        return "unknown"
    return "high" if score >= 7 else "medium" if score >= 5 else "low"


def unit_recommendations(unit: str, row: pd.Series, coverage: dict) -> list[dict]:
    recs = []
    gap = _v(row.get("f_protection_gap"))
    sens = _v(row.get("f_species_sensitivity"))
    p = priority(_v(row.get("threat_score")))

    if unit == "protected_areas":
        if row["region_type"] == "proposed_protected_area":
            recs.append({"type": "protection", "action": "Complete designation of this proposed site", "priority": p})
        elif gap is not None and gap >= 0.5:
            recs.append({"type": "protection", "priority": p,
                         "action": "Strengthen protection level (e.g. no-take or IUCN Ia-II zones) where it overlaps important areas"})
        recs.append({"type": "monitoring", "priority": p,
                     "action": "Monitor the condition of the overlapped important areas inside this site"})
    else:
        if gap is not None and gap >= 0.7:
            # Quote an area only for a single site. For regions gap_area_km2 is
            # a per-site sum in which overlapping KBA/EBSA/IMMA count more than
            # once, so it is not a real area of water.
            what = (f"the unprotected {row['gap_area_km2']:,.0f} km²"
                    if unit == "habitats" and _v(row.get("gap_area_km2")) else "the unprotected important areas")
            recs.append({"type": "new_protection", "priority": p,
                         "action": f"Assess new MPA/OECM coverage for {what}"})
        elif gap is not None and gap >= 0.3:
            recs.append({"type": "new_protection", "priority": p,
                         "action": "Extend existing protection to close the remaining gap"})
        if row.get("n_threatened_shark_ray", 0):
            recs.append({"type": "monitoring", "priority": p,
                         "action": "Prioritise monitoring and bycatch assessment for the threatened sharks and rays recorded here"})
        elif sens is not None and sens >= 0.8:
            recs.append({"type": "monitoring", "priority": p,
                         "action": "Prioritise monitoring of the Endangered / Critically Endangered trigger species"})
    if not coverage.get("fishing_pressure", {}).get("available"):
        recs.append({"type": "research_gap", "priority": "medium",
                     "action": "Obtain fishing-effort data (e.g. Global Fishing Watch) to assess pressure and target enforcement"})
    else:
        fish = _v(row.get("f_fishing_pressure"))
        gear = str(row.get("main_gear") or "").replace("_", " ")
        if fish is not None and fish >= 0.7:
            if unit == "protected_areas":
                recs.append({"type": "enforcement", "priority": p,
                             "action": "Review fishing rules and enforcement: heavy AIS fishing effort is recorded inside this site"
                                       + (f" (mainly {gear})" if gear and gear != "none" else "")})
            else:
                recs.append({"type": "fisheries_management", "priority": p,
                             "action": "Address fishing pressure in any new protection (gear restrictions or no-take zones)"
                                       + (f"; main gear: {gear}" if gear and gear != "none" else "")})
    return recs


def global_gaps(coverage: dict, unit: str, focus: str | None) -> list[dict]:
    gaps = []
    if focus == "sharks" and not coverage.get("isra", {}).get("available"):
        gaps.append({"type": "research_gap", "priority": "high",
                     "action": "Add ISRA (Important Shark and Ray Areas) data; shark habitat is currently "
                               "approximated by KBAs designated for threatened sharks/rays"})
    if not coverage.get("human_impact", {}).get("available"):
        gaps.append({"type": "research_gap", "priority": "low",
                     "action": "Add a human-pressure layer (shipping, coastal development) to the risk model"})
    sp = coverage.get("species_sensitivity", {})
    if sp.get("available") and unit != "protected_areas":
        gaps.append({"type": "research_gap", "priority": "low",
                     "action": "Species sensitivity covers KBAs only; EBSA/IMMA lack per-species Red List data"})
    return gaps


@register
class RecommendationAgent(Agent):
    name = "recommendation"
    role = "Prioritised interventions: new protection, monitoring, enforcement focus, research gaps."
    reads = ("ranking",)
    writes = ("recommendations", "research_gaps")

    async def run(self, bb: Blackboard) -> None:
        unit, cov = bb.get("unit", "habitats"), bb.get("coverage", {})
        per_unit = {unit_label(unit, r): unit_recommendations(unit, r, cov) for _, r in bb.get("ranking").iterrows()}
        bb.put("recommendations", per_unit, self.name)
        bb.put("research_gaps", global_gaps(cov, unit, bb.get("focus")), self.name)
