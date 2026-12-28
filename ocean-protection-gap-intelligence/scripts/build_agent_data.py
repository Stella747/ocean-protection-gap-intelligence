"""Build the agents' precomputed inputs (data/processed/agents/).

The deployed ECS task has 512 MB and no data/raw/, so the agents read these
small files instead of loading geometry or the raw KBA workbook at runtime:

  kba_species.parquet          per KBA: trigger-species counts, threatened
                               counts, max IUCN weight, threatened sharks/rays
                               (up to five names), from data/raw/KBA/
  overlaps_week{N}.json        which important-site types converge and which
                               protected areas touch which important sites,
                               plus every site's bounding box
  site_points_week{N}.parquet  a representative point per important site
  protected_areas_week{N}.parquet  MPAs/OECMs with IUCN category, status
                               (proposed relabelled), no-take, highly protected
  fishing_week{N}.parquet      per site: AIS fishing hours per km2, main gear and the
                               0..1 fishing-pressure factor (needs scripts/build_pressure.py)

Needs the newest release and its display copies (scripts/build_display.py).
Run from solution/:  python scripts/build_agent_data.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    os.chdir(ROOT)
    import pandas as pd

    from backend.agents import data_collection as dc
    from backend.agents.spatial_analysis import compute_overlap_index
    from backend.core import display_store as ds
    from backend.core.sources import SOURCES

    week = ds.newest_week()
    ds.AGENTS_DIR.mkdir(parents=True, exist_ok=True)

    if SOURCES["kba_species"].available():
        table = dc._species(dc._src_stamp("kba_species") + (0.0,))
        table.to_parquet(dc.SPECIES_CACHE, index=False)
        kba_ids = set(pd.read_parquet(ds.release_path(week), columns=["region_id", "dataset"])
                      .query("dataset == 'KBA'")["region_id"])
        print(f"wrote {dc.SPECIES_CACHE}: {len(table)} KBAs with trigger species, "
              f"{int(table['region_id'].isin(kba_ids).sum())} match a KBA in week {week}")
    else:
        print("KBA trigger-species workbook not under data/raw/KBA/ - kba_species.parquet not rebuilt")

    idx = compute_overlap_index(week)
    out = {
        "week": week,
        "convergence": {k: sorted(v) for k, v in idx["convergence"].items()},
        "mpa_to_sites": idx["mpa_to_sites"],
        "site_to_mpas": idx["site_to_mpas"],
        "bounds": {k: [round(x, 4) for x in b] for k, b in idx["bounds"].items()},
    }
    path = ds.overlaps_path(week)
    path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {path}: {len(out['convergence'])} converging sites, "
          f"{len(out['mpa_to_sites'])} protected areas touching important sites, {len(out['bounds'])} boxes")

    points = dc.compute_site_points(week)
    points.to_parquet(ds.site_points_path(week), index=False)
    print(f"wrote {ds.site_points_path(week)}: {len(points)} points")

    mpas = dc.compute_mpas()
    mpas.to_parquet(ds.mpas_path(week), index=False)
    print(f"wrote {ds.mpas_path(week)}: {len(mpas)} protected areas "
          f"({int((mpas['region_type'] == 'proposed_protected_area').sum())} proposed)")

    # Fishing pressure per site from the GFW grid (scripts/build_pressure.py), if built.
    from backend.services.fishing_grid import grid_path

    grid = grid_path()
    if grid is None:
        print("fishing grid not built (scripts/build_pressure.py) - fishing_week{N}.parquet not written")
    else:
        fishing = dc.compute_site_fishing(week, grid, ROOT / "data" / "processed" / "eez.parquet")
        fishing.to_parquet(ds.fishing_path(week), index=False)
        print(f"wrote {ds.fishing_path(week)}: {int(fishing['f_fishing_pressure'].notna().sum())} of {len(fishing)} "
              f"sites with a value ({int((fishing['fishing_hours_per_km2'] == 0).sum())} with no AIS-recorded fishing; "
              f"the rest are outside every EEZ)")


if __name__ == "__main__":
    main()
