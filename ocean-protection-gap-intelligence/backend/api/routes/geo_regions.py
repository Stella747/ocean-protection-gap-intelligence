"""Geographic regions: named groupings of national waters (and, for sea
areas, the high seas). See backend/core/geo_regions.py for what they are.

Separate from /regions, which (despite its historical name) serves the sites
drawn on the map. Use /regions?geo_region=<id> to get the sites in a region.

  GET /geo-regions                 catalogue (id, name, kind, country count)
  GET /geo-regions/search?q=       free text -> one region, or candidates
  GET /geo-regions/{id}            details: countries, areas, site counts, stats
  GET /geo-regions/{id}/geometry   GeoJSON outline (its EEZ / sea pieces)
"""
from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, HTTPException, Query, Response

from backend.core import geo_regions as gr
from backend.core.display import layer_of
from backend.services.protection_stats import load_country_stats

router = APIRouter(prefix="/geo-regions", tags=["geographic regions"])


def _catalog() -> dict:
    try:
        return gr.catalog()
    except gr.GeoRegionsUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def _region(region_id: str) -> dict:
    region = _catalog().get(region_id)
    if region is None:
        raise HTTPException(status_code=404, detail=f"No geographic region '{region_id}'")
    return region


@router.get("")
def list_geo_regions() -> dict:
    return {
        "regions": [
            {**gr.summary(r), "level": r["level"], "country_count": len(r["countries"])}
            for r in sorted(_catalog().values(), key=lambda r: r["name"])
        ]
    }


@router.get("/search")
def search_geo_regions(
    q: str = Query(..., min_length=1, max_length=100, description="Region name, e.g. 'Arctic' or 'Latin America'"),
) -> dict:
    _catalog()  # 503 if not built
    return gr.resolve(q)


@router.get("/{region_id}")
def get_geo_region(region_id: str) -> dict:
    region = _region(region_id)
    # Site counts per map layer, from the precomputed membership.
    from backend.core import display_store as ds

    try:
        # attributes only: layer_of needs dataset + region_type, no geometry
        sites = ds.site_attributes(ds.newest_week(), ["region_id", "dataset", "region_type"])
    except (ds.DisplayDataUnavailable, FileNotFoundError) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    in_region = sites[sites["region_id"].isin(gr.site_ids_in(region_id))]
    by_layer = Counter(layer_of(in_region))
    stats = gr.aggregate_stats(region, load_country_stats())
    return {
        **gr.summary(region),
        "level": region["level"],
        "countries": gr.country_list(region),
        "member_count": region["member_count"],
        "national_waters_km2": region["national_waters_km2"],
        "shared_waters_km2": region["shared_waters_km2"],
        "high_seas_km2": region["high_seas_km2"],
        "site_count": int(len(in_region)),
        "sites_by_layer": dict(sorted(by_layer.items())),
        "stats": stats,
        "notes": [
            "Sea areas include their high seas and shared waters; UN regions only members' own EEZs."
            if region["kind"] == "sea"
            else "UN regions cover their member countries' own EEZs (landlocked members have none).",
            "Protection stats are not yet available for sea areas (they cut across countries)."
            if region["kind"] == "sea"
            else "Protection stats are rolled up exactly from the member countries' stats."
            if stats is not None
            else "No member country has marine protection stats.",
            "Indicative only; not a recommendation to protect an area.",
        ],
    }


@router.get("/{region_id}/geometry")
def get_geo_region_geometry(region_id: str) -> Response:
    pieces = gr.region_pieces(_region(region_id))[["iho_sea", "zone", "iso3", "area_km2", "geometry"]]
    return Response(content=pieces.to_json(), media_type="application/json")
