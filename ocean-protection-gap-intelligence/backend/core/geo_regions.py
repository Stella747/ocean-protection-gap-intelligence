"""Geographic regions: named groupings of national waters (EEZs).

WWF uses "region" for geographic groupings ("Arctic", "Latin America", or a
custom "Pacific" made of chosen countries' EEZs) - not for individual sites
and not for categories. Two official kinds are built here from the Marine
Regions EEZ x IHO v5 pieces, i.e. the same waters as the country view and
the country stats (attribution rule: backend/core/eez_rules.py):

- kind "sea":  IHO sea areas ("Caribbean Sea", "Arctic Ocean", ...): all of
  the sea - national waters, waters shared by two countries, and high seas.
  Sea basins sharing a name prefix ("Mediterranean Sea - Eastern/Western
  Basin") also get a parent region.
- kind "un":   UN M49 geographic groupings ("Latin America and the Caribbean",
  "Oceania", "Melanesia", ...): their member countries' own EEZs only.

A region's shape is never dissolved: it is the set of its EEZ pieces. That
avoids slow, fragile polygon unions (GEOS topology errors on this data), and
its area comes from the source's AREA_KM2. Built by scripts/build_geo_regions.py.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import geopandas as gpd

from backend.core.country_names import display_name, normalize

GEO_REGIONS_DIR = Path("data/processed/geo_regions")
CATALOG_PATH = GEO_REGIONS_DIR / "catalog.json"
PIECES_PATH = GEO_REGIONS_DIR / "pieces.parquet"
MEMBERSHIP_PATH = GEO_REGIONS_DIR / "site_membership.json"

KIND_LABELS = {"sea": "sea area", "un": "UN region"}

# Everyday names -> region id. Kept small and obvious; ambiguous words like
# "Caribbean" (a sea and a UN region) deliberately stay ambiguous.
ALIASES = {
    "arctic": "sea-arctic-ocean",
    "the arctic": "sea-arctic-ocean",
    "latin america": "un-latin-america-and-the-caribbean",
    "lac": "un-latin-america-and-the-caribbean",
    "med": "sea-mediterranean-sea",
    "mediterranean": "sea-mediterranean-sea",
    "north america": "un-northern-america",
    "pacific islands": "un-oceania",
    "southeast asia": "un-south-eastern-asia",
    "south east asia": "un-south-eastern-asia",
    "middle east": "un-western-asia",
}

MAX_CANDIDATES = 8


def slug(kind: str, name: str) -> str:
    return f"{kind}-" + re.sub(r"[^a-z0-9]+", "-", normalize(name)).strip("-")


# ---------------------------------------------------------------------------
# Read side (API)
# ---------------------------------------------------------------------------

class GeoRegionsUnavailable(RuntimeError):
    pass


def _mtime(path: Path) -> float:
    if not path.exists():
        raise GeoRegionsUnavailable(f"{path} not found - run 'python scripts/build_geo_regions.py' first")
    return path.stat().st_mtime


@lru_cache(maxsize=2)
def _catalog(mtime: float) -> dict[str, dict[str, Any]]:
    regions = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["regions"]
    return {r["id"]: r for r in regions}


def catalog() -> dict[str, dict[str, Any]]:
    """Cached by file mtime, so a rebuild is picked up without a restart."""
    return _catalog(_mtime(CATALOG_PATH))


@lru_cache(maxsize=2)
def _pieces(mtime: float) -> gpd.GeoDataFrame:
    return gpd.read_parquet(PIECES_PATH)


def region_pieces(region: dict[str, Any]) -> gpd.GeoDataFrame:
    pieces = _pieces(_mtime(PIECES_PATH))
    return pieces.iloc[region["piece_index"]]


@lru_cache(maxsize=2)
def _membership(mtime: float) -> dict[str, frozenset[str]]:
    raw = json.loads(MEMBERSHIP_PATH.read_text(encoding="utf-8"))
    return {rid: frozenset(ids) for rid, ids in raw.items()}


def site_ids_in(region_id: str) -> frozenset[str]:
    return _membership(_mtime(MEMBERSHIP_PATH)).get(region_id, frozenset())


def summary(region: dict[str, Any]) -> dict[str, Any]:
    return {"id": region["id"], "name": region["name"], "kind": region["kind"],
            "kind_label": KIND_LABELS[region["kind"]]}


def resolve(query: str) -> dict[str, Any]:
    """Free text -> one region, or candidates when ambiguous.

    Order: exact id, exact name or alias, a single name starting with the
    text (3+ chars), else candidates whose name starts with / contains it.
    """
    regions = catalog()
    raw = (query or "").strip()
    result: dict[str, Any] = {"query": raw, "match": None, "candidates": [], "also": []}
    q = normalize(raw)
    if not q:
        return result
    if raw in regions:
        result["match"] = summary(regions[raw])
        return result
    # Suggestions read "Caribbean Sea (sea area)" / "Caribbean (UN region)":
    # the suffix also tells us which kind was picked.
    suffix = re.search(r"\s*\((sea area|un region)\)\s*$", raw, flags=re.I)
    wanted_kind = None
    if suffix:
        wanted_kind = "sea" if suffix.group(1).lower() == "sea area" else "un"
        q = normalize(raw[: suffix.start()]) or q

    exact = [r for r in regions.values() if normalize(r["name"]) == q
             and (wanted_kind is None or r["kind"] == wanted_kind)]
    if q in ALIASES and ALIASES[q] in regions and not exact:
        exact = [regions[ALIASES[q]]]
    if len(exact) == 1:
        result["match"] = summary(exact[0])
        # e.g. "Caribbean" (UN region) also has a "Caribbean Sea": offer it.
        result["also"] = [summary(r) for r in sorted(regions.values(), key=lambda r: r["name"])
                          if r["id"] != exact[0]["id"] and normalize(r["name"]).startswith(q)][:3]
        return result

    prefix = [r for r in regions.values() if normalize(r["name"]).startswith(q)]
    if len(prefix) == 1 and len(q) >= 3 and not exact:
        result["match"] = summary(prefix[0])
        return result
    pool = exact or prefix or [r for r in regions.values() if q in normalize(r["name"])]
    result["candidates"] = [summary(r) for r in sorted(pool, key=lambda r: r["name"])][:MAX_CANDIDATES]
    return result


def aggregate_stats(region: dict[str, Any], country_stats: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """Protection stats for a UN region, rolled up from its countries.

    Exact, not an approximation: member EEZs don't overlap (shared zones are
    attributed to no country, everywhere), so areas simply add up. Sea areas
    cut across countries and include high seas, so they'd need their own
    geometry run - None for now.
    """
    if region["kind"] != "un":
        return None
    members = [country_stats[c] for c in region["countries"] if c in country_stats]
    if not members:
        return None
    eez = sum(s["eez_area_km2"] for s in members)
    prot = sum(s["protected_area_km2"] for s in members)
    high = sum(s["highly_protected_area_km2"] for s in members)
    proposed = sum(s.get("proposed_area_km2", 0.0) for s in members)
    imp = sum(s["important_area_km2"] for s in members)
    # imp∩protected per country is stored as a percentage of its important area
    imp_prot = sum((s["pct_important_protected"] or 0) / 100 * s["important_area_km2"] for s in members)

    def pct(part: float, whole: float) -> float | None:
        return round(min(part / whole * 100, 100.0), 2) if whole > 0 else None

    return {
        "countries_with_stats": len(members),
        "eez_area_km2": round(eez, 1),
        "pct_protected": pct(prot, eez),
        "pct_highly_protected": pct(high, eez),
        "pct_proposed": pct(proposed, eez),
        "pct_important_protected": pct(imp_prot, imp),
        "pressure_level": None,
    }


def country_list(region: dict[str, Any]) -> list[dict[str, str]]:
    """Member countries with names, sorted by name (not by ISO code)."""
    named = [{"iso3": c, "name": display_name(c)} for c in region["countries"]]
    return sorted(named, key=lambda c: normalize(c["name"]))
