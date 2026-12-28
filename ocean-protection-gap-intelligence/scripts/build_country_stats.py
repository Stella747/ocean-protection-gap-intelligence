"""Precompute per-country marine protection stats (see
backend/services/protection_stats.py for the method).

Needs the newest data/processed/releases/week{N}.parquet (scripts/build_data.py)
and the Marine Regions EEZ x IHO shapefile under data/raw/EEZ/.

The team's snapshots keep WDPA as one dataset with proposed sites as
protected_area; here they are relabelled from metadata (SITE_TYPE -> MPA/OECM,
STATUS "Proposed" -> proposed_protected_area) so proposed sites are not counted
as protected and the MPA/OECM counts are filled.

Run from solution/:
    python scripts/build_country_stats.py              # all countries
    python scripts/build_country_stats.py FRA AUS GBR  # just these (for testing)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import geopandas as gpd  # noqa: E402

from backend.core.schema import Dataset, RegionType  # noqa: E402
from backend.services import protection_stats as ps  # noqa: E402


def relabel_wdpa(regions: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    meta = regions["metadata"].map(lambda s: json.loads(s) if s else {})
    wdpa = regions["dataset"] == Dataset.WDPA
    proposed = wdpa & meta.map(lambda m: str(m.get("STATUS", "")).lower() == "proposed")
    oecm = wdpa & meta.map(lambda m: str(m.get("SITE_TYPE", "")).upper() == "OECM")
    regions = regions.copy()
    regions.loc[wdpa, "dataset"] = Dataset.MPA
    regions.loc[oecm, "dataset"] = Dataset.OECM
    regions.loc[proposed, "region_type"] = RegionType.PROPOSED_PROTECTED_AREA
    print(f"WDPA: {int(wdpa.sum())} sites, {int(oecm.sum())} OECM, {int(proposed.sum())} proposed", flush=True)
    return regions


def main() -> None:
    os.chdir(ROOT)  # protection_stats paths are relative to the repo root
    from backend.core.display_store import newest_week, release_path

    only = [c.upper() for c in sys.argv[1:]] or None
    path = release_path(newest_week())
    ps.RELEASE_PATH = path  # cache fingerprint follows the release actually used
    print(f"release: {path}", flush=True)
    regions = relabel_wdpa(gpd.read_parquet(path))
    result = ps.build_all(regions, only=only)
    out = ROOT / ps.STATS_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(f"wrote {out} ({len(result['countries'])} countries)")


if __name__ == "__main__":
    main()
