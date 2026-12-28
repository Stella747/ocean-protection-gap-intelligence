# backend/services/assessment/pipeline_quality_scorer.py

"""
Scores a participant's ingested/cleaned dataset against a DefectSeeder
manifest, implementing the Tech/Data rubric item: "Pipeline data quality:
deterministic assertions against the seeded dirt in the corpus
(completeness, uniqueness, referential consistency, outlier handling) -
scored as the fraction of seeded defects correctly handled."

Deliberately reuses the existing assessment services (GeoValidator) as the
ground-truth checker for the outlier/geometry category, rather than
reimplementing validity/bounds logic - the same tool used for internal
data-quality analysis doubles as the automated grader here.

NOTE: the exact point weighting of "Pipeline data quality" within the
150-point Tech/Data dimension is not specified in the rubric document we
have - `total_points` and `category_weights` below are placeholders,
easy to adjust once that split is confirmed (e.g. from the base "Rules &
Mechanism" document).
"""

from typing import Dict, List, Optional, Set

import geopandas as gpd
import pandas as pd

from backend.services.assessment.geo_validator import GeoValidator

DEFAULT_CATEGORY_WEIGHTS = {
    'uniqueness': 0.25,
    'completeness': 0.25,
    'referential_consistency': 0.25,
    'outlier_handling': 0.25,
}


class PipelineQualityScorer:
    def __init__(self, manifest: pd.DataFrame, participant_gdf: gpd.GeoDataFrame,
                 name_field: str = 'NAME', country_field: str = 'ISO3',
                 valid_country_codes: Optional[Set[str]] = None,
                 category_weights: Optional[Dict[str, float]] = None,
                 total_points: float = 150.0):
        self.manifest = manifest.copy()
        self.participant_gdf = participant_gdf.copy()
        if 'id' not in self.participant_gdf.columns:
            raise ValueError("participant_gdf must have an 'id' column matching the seeded corpus")
        self.participant_gdf['id'] = self.participant_gdf['id'].astype(str)
        self.name_field = name_field
        self.country_field = country_field
        self.valid_country_codes = valid_country_codes
        self.category_weights = category_weights or DEFAULT_CATEGORY_WEIGHTS
        self.total_points = total_points
        self._by_id = self.participant_gdf.set_index('id', drop=False)

    # ------------------------------------------------------------------
    # Per-defect "was this handled correctly?" checks
    # ------------------------------------------------------------------
    def _handled_uniqueness(self, row: pd.Series) -> bool:
        # Correctly handled = the injected duplicate no longer appears in
        # the participant's output (it was deduplicated away).
        return row['feature_id'] not in self._by_id.index

    def _handled_completeness(self, row: pd.Series) -> bool:
        if row['feature_id'] not in self._by_id.index:
            # Dropping the incomplete row entirely is also an acceptable
            # way to handle a completeness gap (excluded, not silently wrong).
            return True
        field = row.get('field', self.name_field)
        value = self._by_id.loc[row['feature_id'], field]
        return pd.notna(value) and str(value).strip() != ''

    def _handled_referential(self, row: pd.Series) -> bool:
        if row['feature_id'] not in self._by_id.index:
            return True
        field = row.get('field', self.country_field)
        value = self._by_id.loc[row['feature_id'], field]
        if pd.isna(value):
            return False
        if self.valid_country_codes is not None:
            return value in self.valid_country_codes
        # Fall back to "no longer equal to the injected garbage value"
        return value != row.get('injected_value')

    def _score_outlier_handling(self, outl: pd.DataFrame) -> Dict:
        present_mask = outl['feature_id'].isin(self._by_id.index)
        present = outl[present_mask]
        dropped_count = len(outl) - len(present)
        handled_count = dropped_count  # dropping a bad geometry counts as handled

        if len(present):
            present_gdf = self._by_id.loc[present['feature_id'].tolist()]
            gv = GeoValidator(present_gdf)
            validity = gv.check_geometry_validity()
            invalid_ids = {g['id'] for g in validity['invalid_geometries']}
            bounds = gv.check_coordinate_ranges()
            oob_ids = {f['id'] for f in bounds['out_of_bounds_features']}
            bad_ids = invalid_ids | oob_ids
            handled_count += len(present[~present['feature_id'].isin(bad_ids)])

        return {'seeded': len(outl), 'handled': handled_count, 'fraction': handled_count / len(outl)}

    # ------------------------------------------------------------------
    def score(self) -> Dict:
        if self.manifest.empty:
            return {'category_scores': {}, 'overall_fraction': 1.0,
                    'points_awarded': self.total_points, 'total_points': self.total_points}

        results: Dict[str, Dict] = {}

        uniq = self.manifest[self.manifest['category'] == 'uniqueness']
        if len(uniq):
            handled = uniq.apply(self._handled_uniqueness, axis=1)
            results['uniqueness'] = {'seeded': len(uniq), 'handled': int(handled.sum()),
                                      'fraction': float(handled.mean())}

        comp = self.manifest[self.manifest['category'] == 'completeness']
        if len(comp):
            handled = comp.apply(self._handled_completeness, axis=1)
            results['completeness'] = {'seeded': len(comp), 'handled': int(handled.sum()),
                                        'fraction': float(handled.mean())}

        ref = self.manifest[self.manifest['category'] == 'referential_consistency']
        if len(ref):
            handled = ref.apply(self._handled_referential, axis=1)
            results['referential_consistency'] = {'seeded': len(ref), 'handled': int(handled.sum()),
                                                    'fraction': float(handled.mean())}

        outl = self.manifest[self.manifest['category'] == 'outlier_handling']
        if len(outl):
            results['outlier_handling'] = self._score_outlier_handling(outl)

        weight_sum = sum(self.category_weights.get(cat, 0) for cat in results)
        overall_fraction = (
            sum(self.category_weights.get(cat, 0) * data['fraction'] for cat, data in results.items()) / weight_sum
            if weight_sum else 1.0
        )

        return {
            'category_scores': results,
            'category_weights': self.category_weights,
            'overall_fraction': round(overall_fraction, 4),
            'points_awarded': round(overall_fraction * self.total_points, 2),
            'total_points': self.total_points,
        }
