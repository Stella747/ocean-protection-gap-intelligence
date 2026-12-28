# backend/services/assessment/defect_seeder.py

"""
Four categories, matching the rubric exactly:
    - uniqueness              -> duplicate / near-duplicate rows
    - completeness             -> nulled-out required fields
    - referential_consistency -> invalid/unknown country codes
    - outlier_handling        -> invalid geometry / out-of-range coordinates
"""

import random
import uuid
from typing import Dict, List, Optional

import geopandas as gpd
import pandas as pd
from shapely.affinity import translate
from shapely.geometry import Polygon


class DefectSeeder:
    """
    Args:
        gdf: clean GeoDataFrame to seed defects into (not mutated - a copy
            is made internally, and every seeding method returns self so
            calls can be chained)
        seed: RNG seed, for reproducible corpora across runs
    """

    def __init__(self, gdf: gpd.GeoDataFrame, seed: int = 42):
        self.gdf = gdf.copy().reset_index(drop=True)
        if 'id' not in self.gdf.columns:
            self.gdf['id'] = self.gdf.index.astype(str)
        self.gdf['id'] = self.gdf['id'].astype(str)
        self.rng = random.Random(seed)
        self.manifest: List[Dict] = []

    def _pick_rows(self, n: int) -> List[int]:
        n = min(n, len(self.gdf))
        return self.rng.sample(list(self.gdf.index), n)

    def _record(self, category: str, defect_type: str, feature_id: str, **extra) -> None:
        entry = {
            'defect_id': str(uuid.uuid4()),
            'category': category,
            'defect_type': defect_type,
            'feature_id': feature_id,
        }
        entry.update(extra)
        self.manifest.append(entry)

    def _append_rows(self, new_rows: List[pd.Series]) -> None:
        if not new_rows:
            return
        new_df = gpd.GeoDataFrame(new_rows, geometry='geometry', crs=self.gdf.crs)
        self.gdf = gpd.GeoDataFrame(
            pd.concat([self.gdf, new_df], ignore_index=True), geometry='geometry', crs=self.gdf.crs
        )

    # ------------------------------------------------------------------
    # Uniqueness
    # ------------------------------------------------------------------
    def seed_exact_duplicates(self, n: int = 5) -> 'DefectSeeder':
        """Append verbatim copies of n random rows under a new id."""
        new_rows = []
        for i in self._pick_rows(n):
            original = self.gdf.loc[i]
            dup = original.copy()
            dup['id'] = f"{original['id']}_DUPE_{uuid.uuid4().hex[:6]}"
            new_rows.append(dup)
            self._record('uniqueness', 'exact_duplicate', dup['id'], original_id=original['id'])
        self._append_rows(new_rows)
        return self

    def seed_near_duplicates(self, n: int = 5, offset_degrees: float = 0.0005) -> 'DefectSeeder':
        """
        Append near-identical copies of n random rows: geometry shifted by a
        tiny offset (within typical near-duplicate tolerance) and the name
        given a common near-duplicate suffix, rather than an exact copy.
        """
        new_rows = []
        for i in self._pick_rows(n):
            original = self.gdf.loc[i]
            dup = original.copy()
            dup['id'] = f"{original['id']}_NEARDUPE_{uuid.uuid4().hex[:6]}"
            dup['geometry'] = translate(original.geometry, xoff=offset_degrees, yoff=offset_degrees)
            self._record('uniqueness', 'near_duplicate', dup['id'], original_id=original['id'])
            new_rows.append(dup)
        self._append_rows(new_rows)
        return self

    # ------------------------------------------------------------------
    # Completeness
    # ------------------------------------------------------------------
    def seed_missing_field(self, field: str, n: int = 5) -> 'DefectSeeder':
        """Null out `field` on n random existing rows."""
        if field not in self.gdf.columns:
            print(f"  [DefectSeeder] Column '{field}' not present; skipping completeness seeding")
            return self
        for i in self._pick_rows(n):
            feature_id = self.gdf.loc[i, 'id']
            self.gdf.loc[i, field] = None
            self._record('completeness', f'missing_{field.lower()}', feature_id, field=field)
        return self

    # ------------------------------------------------------------------
    # Referential consistency
    # ------------------------------------------------------------------
    def seed_invalid_country_code(self, field: str = 'ISO3', n: int = 5,
                                   garbage_value: str = 'ZZZ') -> 'DefectSeeder':
        """Overwrite `field` on n random rows with an unrecognized code."""
        if field not in self.gdf.columns:
            print(f"  [DefectSeeder] Column '{field}' not present; skipping referential seeding")
            return self
        for i in self._pick_rows(n):
            feature_id = self.gdf.loc[i, 'id']
            self.gdf.loc[i, field] = garbage_value
            self._record('referential_consistency', 'invalid_country_code', feature_id,
                          field=field, injected_value=garbage_value)
        return self

    # ------------------------------------------------------------------
    # Outlier handling
    # ------------------------------------------------------------------
    def seed_invalid_geometry(self, n: int = 5) -> 'DefectSeeder':
        """
        Replace n random rows' geometry with a self-intersecting "bowtie"
        polygon spanning the original feature's bounding box - guaranteed
        invalid, at roughly the same location.
        """
        for i in self._pick_rows(n):
            feature_id = self.gdf.loc[i, 'id']
            minx, miny, maxx, maxy = self.gdf.loc[i, 'geometry'].bounds
            bowtie = Polygon([(minx, miny), (maxx, maxy), (minx, maxy), (maxx, miny), (minx, miny)])
            self.gdf.loc[i, 'geometry'] = bowtie
            self._record('outlier_handling', 'invalid_geometry', feature_id)
        return self

    def seed_out_of_range_coordinates(self, n: int = 5, target_minx: float = 200.0) -> 'DefectSeeder':
        """
        Shift n random rows' geometry so longitude exceeds the valid
        [-180, 180] range. The offset is computed per-feature (rather than
        a fixed constant) so the result is guaranteed out of range
        regardless of the feature's starting longitude - e.g. a fixed
        +200deg offset would NOT push a feature starting at -170deg out of
        range (-170 + 200 = 30, still valid).
        """
        for i in self._pick_rows(n):
            feature_id = self.gdf.loc[i, 'id']
            geom = self.gdf.loc[i, 'geometry']
            xoff = target_minx - geom.bounds[0]
            self.gdf.loc[i, 'geometry'] = translate(geom, xoff=xoff)
            self._record('outlier_handling', 'out_of_range_coordinate', feature_id, xoff=xoff)
        return self

    def get_manifest(self) -> pd.DataFrame:
        return pd.DataFrame(self.manifest)
