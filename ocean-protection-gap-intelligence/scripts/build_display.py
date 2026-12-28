"""Build the map-display geometry (three detail levels) from a release.

Display only: see backend/core/display.py. Reads the existing release, so it
takes minutes, not the ~25 min of scripts/build_data.py. Re-run it after
every build_data.py run.

Run from solution/:
    python scripts/build_display.py          # newest weekly release
    python scripts/build_display.py 2        # another week's release
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import geopandas as gpd  # noqa: E402

import os  # noqa: E402

from backend.core.display import build_all_levels  # noqa: E402


def main() -> None:
    os.chdir(ROOT)  # display_store paths are relative to the repo root
    from backend.core.display_store import newest_week

    week = int(sys.argv[1]) if len(sys.argv) > 1 else newest_week()
    release = gpd.read_parquet(ROOT / "data" / "processed" / "releases" / f"week{week}.parquet")
    print(f"week {week}: {len(release)} regions", flush=True)
    build_all_levels(release, week)


if __name__ == "__main__":
    main()
