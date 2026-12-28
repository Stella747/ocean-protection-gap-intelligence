"""Risk Assessment Agent: weighted threat model, scored 1-10, with confidence.

    Threat = 1 + 9 * sum(w_i * f_i) / sum(w_i)      over factors WITH data
    Confidence = sum(w_i with data) / sum(all w_i)

Each factor f_i is 0..1 (higher = more threatened). A factor with no data for
a unit is excluded rather than guessed, so missing data never inflates or
deflates a score - it lowers the confidence instead. Weights are equal by
default (no WWF weighting has been agreed); override with RISK_WEIGHTS.

Units:
  habitats         important sites (KBA/EBSA/IMMA; ISRA once available)
  protected_areas  MPAs/OECMs overlapping important sites ("needs intervention")
  regions          IHO sea areas, UN regions or countries, aggregated from sites
"""
from __future__ import annotations

import json
import math
import os

import numpy as np
import pandas as pd

from backend.agents.base import Agent, Blackboard, register

FACTORS = ("fishing_pressure", "protection_gap", "species_sensitivity", "biodiversity_value", "human_impact")
DEFAULT_WEIGHTS = {f: 0.2 for f in FACTORS}


def weights() -> dict[str, float]:
    """Equal weights unless RISK_WEIGHTS='{"protection_gap": 0.3, ...}' is set."""
    w = dict(DEFAULT_WEIGHTS)
    if os.environ.get("RISK_WEIGHTS"):
        w.update({k: float(v) for k, v in json.loads(os.environ["RISK_WEIGHTS"]).items() if k in w})
    return w


def score(factors: dict[str, float | None], w: dict[str, float]) -> tuple[float | None, float]:
    avail = {k: v for k, v in factors.items() if v is not None and not (isinstance(v, float) and math.isnan(v))}
    total_w = sum(w.values())
    used_w = sum(w[k] for k in avail)
    if used_w == 0:
        return None, 0.0
    s = 1 + 9 * sum(w[k] * min(max(v, 0.0), 1.0) for k, v in avail.items()) / used_w
    return round(s, 1), round(used_w / total_w, 2)


# --- site-level factors ----------------------------------------------------------

def site_factors(sf: pd.DataFrame, fishing_by_site: dict | None = None) -> pd.DataFrame:
    """0..1 factors per important site."""
    out = sf.copy()
    out["f_protection_gap"] = 1 - out["pct_protected"].fillna(0) / 100
    # Biodiversity value: convergence with other important-area types, and
    # (for KBAs) how many species trigger the site - log-scaled, 20 species ~ 1.
    conv = out["n_converging"].clip(upper=2) / 2
    if "n_trigger_species" in out:
        rich = np.log1p(out["n_trigger_species"].fillna(0)) / np.log1p(20)
        rich = rich.clip(upper=1).where(out["dataset"] == "KBA")
        out["f_biodiversity_value"] = np.where(rich.notna(), 0.5 * conv + 0.5 * rich, conv)
        sens = out["max_iucn_weight"].where(out["n_trigger_species"] > 0)
        out["f_species_sensitivity"] = sens
    else:
        out["f_biodiversity_value"] = conv
        out["f_species_sensitivity"] = np.nan
    out["f_fishing_pressure"] = out["region_id"].map(fishing_by_site) if fishing_by_site else np.nan
    out["f_human_impact"] = np.nan
    return out


def _with_fishing_detail(df: pd.DataFrame, detail: dict | None) -> pd.DataFrame:
    """Add fishing_hours_per_km2 and main_gear (GFW, per site) for the explanation."""
    if not detail or "region_id" not in df:
        return df
    df = df.copy()
    df["fishing_hours_per_km2"] = df["region_id"].map(lambda r: (detail.get(r) or {}).get("fishing_hours_per_km2"))
    df["main_gear"] = df["region_id"].map(lambda r: (detail.get(r) or {}).get("main_gear"))
    df["fishing_scope"] = df["region_id"].map(lambda r: (detail.get(r) or {}).get("fishing_scope"))
    return df


def _apply_scores(df: pd.DataFrame, w: dict) -> pd.DataFrame:
    res = [score({f: (None if pd.isna(r[f"f_{f}"]) else float(r[f"f_{f}"])) for f in FACTORS}, w)
           for _, r in df.iterrows()]
    df = df.copy()
    df["threat_score"] = [s for s, _ in res]
    df["confidence"] = [c for _, c in res]
    return df.sort_values(["threat_score", "confidence"], ascending=False)


# --- protected areas: which need intervention? -----------------------------------

def _protection_weakness(row) -> float:
    """0..1: how weakly an MPA/OECM protects what it overlaps."""
    if row["region_type"] == "proposed_protected_area":
        return 1.0                      # not in force at all
    if str(row.get("no_take")) == "All":
        return 0.1                      # fully no-take
    cat = row.get("iucn_cat")
    if cat in ("Ia", "Ib", "II"):
        return 0.2
    if cat == "III":
        return 0.5
    if cat in ("IV", "V", "VI"):
        return 0.6
    return 0.8                          # Not Reported / Not Applicable / Not Assigned


def mpa_factors(mf: pd.DataFrame, sites: pd.DataFrame, fishing_by_site: dict | None = None) -> pd.DataFrame:
    """Vectorised: one (MPA, overlapped site) row per pair, then group by MPA
    (a per-MPA lookup loop took ~16 s for the global set)."""
    out = mf.copy()
    out["f_protection_gap"] = out.apply(_protection_weakness, axis=1)
    pairs = out[["region_id", "important_sites"]].explode("important_sites").rename(
        columns={"region_id": "mpa", "important_sites": "site"})
    cols = ["region_id", "dataset"] + [c for c in ("max_iucn_weight", "n_threatened_shark_ray") if c in sites]
    pairs = pairs.merge(sites[cols], left_on="site", right_on="region_id", how="inner")
    g = pairs.groupby("mpa")
    agg = pd.DataFrame({
        "n_important_overlapped": g.size(),
        "n_types": g["dataset"].nunique(),
        "sens": g["max_iucn_weight"].max() if "max_iucn_weight" in pairs else np.nan,
        "sharks": g["n_threatened_shark_ray"].sum() if "n_threatened_shark_ray" in pairs else 0,
    })
    out = out.merge(agg, left_on="region_id", right_index=True, how="left")
    out["n_important_overlapped"] = out["n_important_overlapped"].fillna(0).astype(int)
    out["f_biodiversity_value"] = (0.5 * out["n_types"].fillna(0) / 3
                                   + 0.5 * (out["n_important_overlapped"] / 5).clip(upper=1))
    out["f_species_sensitivity"] = out["sens"]
    out["n_threatened_shark_ray"] = out["sharks"].fillna(0).astype(int)
    out = out.drop(columns=["n_types", "sens", "sharks"])
    # Fishing inside a protected area: AIS fishing effort within its own boundary (GFW grid).
    out["f_fishing_pressure"] = out["region_id"].map(fishing_by_site) if fishing_by_site else np.nan
    out["f_human_impact"] = np.nan
    return out


# --- regions: aggregate sites ---------------------------------------------------

MIN_SITES_PER_REGION = 3


def region_units(kind: str, data: dict, scored_sites: pd.DataFrame) -> pd.DataFrame:
    """Aggregate site factors into regions (sea areas, UN sub-regions, countries)."""
    from backend.core.country_names import display_name
    from backend.core.geo_regions import site_ids_in

    units = []
    if kind == "countries":
        codes = scored_sites["iso3"].fillna("").str.split(";").explode()
        for code in sorted(set(codes) - {"", "ABNJ"}):
            members = scored_sites[scored_sites["iso3"].fillna("").str.split(";").apply(lambda cs: code in cs)]
            units.append((code, display_name(code), "country", members))
    else:
        want_kind, want_level = ("sea", "IHO sea area") if kind == "seas" else ("un", "UN M49 sub-region")
        for r in data["geo_regions"].values():
            if r["kind"] == want_kind and r["level"] == want_level:
                members = scored_sites[scored_sites["region_id"].isin(site_ids_in(r["id"]))]
                units.append((r["id"], r["name"], r["level"], members))

    rows = []
    for uid, name, level, m in units:
        if len(m) < MIN_SITES_PER_REGION:
            continue
        area = m["site_area_km2"].sum()
        kba = m[(m["dataset"] == "KBA") & m["f_species_sensitivity"].notna()]
        rows.append({
            "id": uid, "name": name, "level": level,
            "n_sites": int(len(m)),
            "n_fully_unprotected": int((m["pct_protected"] == 0).sum()),
            "gap_area_km2": round(float(m["gap_area_km2"].sum()), 1),
            "n_threatened_species_sites": int((m.get("n_threatened", 0) > 0).sum()) if "n_threatened" in m else 0,
            "n_threatened_shark_ray": int(m["n_threatened_shark_ray"].sum()) if "n_threatened_shark_ray" in m else 0,
            "f_protection_gap": float(m["gap_area_km2"].sum() / area) if area > 0 else np.nan,
            "f_biodiversity_value": float(m["f_biodiversity_value"].mean()),
            "f_species_sensitivity": float(kba["f_species_sensitivity"].mean()) if len(kba) else np.nan,
            # mean over the region's sites that have a value (NaN when none do: factor left out)
            "f_fishing_pressure": float(m["f_fishing_pressure"].mean()) if m["f_fishing_pressure"].notna().any() else np.nan,
            "f_human_impact": np.nan,
            "lon": float(m["lon"].median()), "lat": float(m["lat"].median()),
            "site_ids": m["region_id"].tolist(),
        })
    return pd.DataFrame(rows)


@register
class RiskAssessmentAgent(Agent):
    name = "risk_assessment"
    role = "Weighted threat model (1-10) with confidence; ranks habitats, protected areas or regions."
    reads = ("site_features",)
    writes = ("ranking", "scored", "model")

    async def run(self, bb: Blackboard) -> None:
        await self.offload(self._run, bb)

    def _run(self, bb: Blackboard) -> None:
        w = weights()
        unit = bb.get("unit", "habitats")
        data = bb.get("data") or {}
        fishing = data.get("fishing_by_site") or None  # GFW per-site factor (scripts/build_agent_data.py)
        sites = _with_fishing_detail(site_factors(bb.get("site_features"), fishing), data.get("fishing_detail"))
        if unit == "habitats":
            if bb.get("focus") == "sharks":
                # Stand-in for shark habitat until ISRA data lands: KBAs
                # designated for threatened sharks/rays (IUCN CR/EN/VU).
                has = "n_threatened_shark_ray" in sites
                sites = sites[sites["n_threatened_shark_ray"] > 0] if has else sites.iloc[0:0]
            scored = _apply_scores(sites, w)
        elif unit == "protected_areas":
            scored = _apply_scores(_with_fishing_detail(mpa_factors(bb.get("mpa_features"), sites, fishing),
                                                        data.get("fishing_detail")), w)
        else:
            scored = _apply_scores(region_units(bb.get("region_kind", "seas"), bb.get("data"), sites), w)

        cov = bb.get("coverage", {})
        bb.put("scored", scored, self.name)
        bb.put("ranking", scored.head(bb.get("top_n", 5)), self.name)
        bb.put("model", {
            "formula": "threat = 1 + 9 * sum(w*f) / sum(w) over factors with data; "
                       "confidence = sum(w with data) / sum(all w)",
            "weights": w,
            "factors_with_data": [f for f in FACTORS if cov.get(f, {}).get("available")],
            "factors_without_data": [f for f in FACTORS if not cov.get(f, {}).get("available")],
            "unit": unit,
        }, self.name)
        bb.send(self.name, "explanation", "result", f"ranked {len(scored)} {unit}")
