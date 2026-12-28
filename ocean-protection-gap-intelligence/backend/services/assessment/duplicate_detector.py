# backend/services/assessment/duplicate_detector.py

import geopandas as gpd
import numpy as np
from shapely.geometry import shape, box
from shapely.errors import GEOSException
import hashlib
from typing import Dict, List, Tuple
import pandas as pd

class DuplicateDetector:
    """
    Detects exact, near, and overlapping duplicates in geospatial datasets
    """
    
    def __init__(self, gdf: gpd.GeoDataFrame, tolerance_meters: float = 100):
        """
        Args:
            gdf: GeoDataFrame with polygon geometries
            tolerance_meters: Distance threshold for near-duplicate detection
        """
        self.gdf = gdf.copy()
        self.tolerance_meters = tolerance_meters
        self.results = {}

        # Distance/area/buffer operations need a metric (meters-based) CRS -
        # the source data is typically lon/lat degrees, where "100" units is
        # not 100 meters but ~100 degrees (a third of the globe). Using a
        # global equal-area projection keeps distance/buffer operations
        # meaningful at any latitude/longitude, unlike the raw degree CRS.
        # This is a best-effort global projection, not survey-accurate -
        # fine for duplicate/overlap detection, not for precise area stats.
        if self.gdf.crs is not None and self.gdf.crs.is_geographic:
            print(f"  [DuplicateDetector] Reprojecting {len(self.gdf)} features to metric CRS...", flush=True)
            import time as _time
            _t0 = _time.time()
            self.gdf_metric = self.gdf.to_crs('EPSG:6933')
            print(f"  [DuplicateDetector] Reprojection done in {_time.time()-_t0:.1f}s", flush=True)
        else:
            self.gdf_metric = self.gdf

        # Repair invalid geometries (self-intersections etc.) up front.
        # Real-world data (e.g. WDPA) contains a small number of malformed
        # geometries; without this, intersection()/union() calls later
        # (in _calculate_iou, overlap detection) throw
        # shapely.errors.GEOSException: TopologyException and kill the
        # entire run partway through, often after the slow steps have
        # already completed. make_valid() is vectorized/compiled so this
        # is cheap even at full dataset scale.
        import shapely as _shapely
        import time as _time
        invalid_count = int((~self.gdf_metric.geometry.is_valid).sum())
        if invalid_count > 0:
            print(f"  [DuplicateDetector] Repairing {invalid_count} invalid geometries...", flush=True)
            _t0 = _time.time()
            self.gdf_metric = self.gdf_metric.copy()
            self.gdf_metric['geometry'] = _shapely.make_valid(self.gdf_metric.geometry.values)
            print(f"  [DuplicateDetector] Repair done in {_time.time()-_t0:.1f}s", flush=True)

        # Simplified geometry variant, used ONLY for the expensive
        # intersection()/union() calls in near-duplicate and overlap
        # detection (never for exact-hash matching or final reporting,
        # which use full-precision self.gdf_metric). Real-world boundaries
        # (coastlines, administrative borders) can have thousands of
        # vertices; computing intersection/union at full precision across
        # tens of thousands of candidate pairs is what actually dominates
        # runtime on datasets like WDPA (measured: ~400ms per pair at full
        # complexity vs ~15-30ms simplified). Tolerance is tied to
        # tolerance_meters itself - since near-duplicate detection already
        # only cares about matches within that distance, simplifying below
        # that same scale doesn't lose meaningful precision for this
        # purpose specifically.
        simplify_tolerance = max(self.tolerance_meters / 2, 10)
        print(f"  [DuplicateDetector] Simplifying geometries for comparison (tolerance={simplify_tolerance:.0f}m)...", flush=True)
        _t0 = _time.time()
        self.gdf_simplified = self.gdf_metric.copy()
        self.gdf_simplified['geometry'] = _shapely.simplify(
            self.gdf_metric.geometry.values, simplify_tolerance, preserve_topology=True
        )
        print(f"  [DuplicateDetector] Simplification done in {_time.time()-_t0:.1f}s", flush=True)
    
    def detect_exact_duplicates(self) -> Dict:
        import shapely
        import time as _time

        def geometry_hash(geom):
            if geom is None or geom.is_empty:
                return hashlib.md5(b'empty').hexdigest()
            return hashlib.md5(shapely.to_wkb(geom)).hexdigest()

        print(f"  [DuplicateDetector] Hashing {len(self.gdf)} geometries...", flush=True)
        _t0 = _time.time()
        # Vectorized WKB conversion for the whole column at once, then hash
        # each result - much faster than calling a Python function per row
        wkb_values = shapely.to_wkb(self.gdf.geometry.values)
        self.gdf['_geo_hash'] = [
            hashlib.md5(w).hexdigest() if w is not None else hashlib.md5(b'empty').hexdigest()
            for w in wkb_values
        ]
        print(f"  [DuplicateDetector] Hashing done in {_time.time()-_t0:.1f}s", flush=True)
        
        # Find duplicates
        duplicated_mask = self.gdf.duplicated(subset=['_geo_hash'], keep=False)
        duplicates = self.gdf[duplicated_mask].sort_values('_geo_hash')
        
        duplicate_groups = []
        for hash_val, group in duplicates.groupby('_geo_hash'):
            if len(group) > 1:
                duplicate_groups.append({
                    'hash': hash_val,
                    'count': len(group),
                    'feature_ids': group['id'].tolist() if 'id' in group.columns else group.index.tolist(),
                    'feature_names': group['NAME'].tolist() if 'NAME' in group.columns else [],
                    'workshops': group['Workshop'].tolist() if 'Workshop' in group.columns else []
                })
        
        self.results['exact_duplicates'] = {
            'total_count': len(duplicates),
            'duplicate_groups': len(duplicate_groups),
            'percentage_of_dataset': (len(duplicates) / len(self.gdf)) * 100,
            'groups': duplicate_groups,
            'severity': self._assess_severity(len(duplicates) / len(self.gdf))
        }
        
        return self.results['exact_duplicates']
    
    def detect_near_duplicates(self, 
                               area_threshold_percent: float = 1.0,
                               iou_threshold: float = 0.9) -> Dict:
        """
        Find geometries that are nearly identical (same area, similar shape)
        
        Args:
            area_threshold_percent: Max % difference in area
            iou_threshold: Intersection over Union threshold

        Uses a spatial index to only compare features whose bounding boxes
        (expanded by tolerance_meters) are actually near each other, instead
        of comparing every possible pair. This is what makes it feasible on
        real-world datasets (e.g. WDPA-scale, 100k+ features) - brute-force
        all-pairs comparison is O(n^2) and becomes infeasible past a few
        thousand features.
        """
        print(f"  [DuplicateDetector] Checking near-duplicates for {len(self.gdf)} features...", flush=True)
        import time as _time
        _t0 = _time.time()
        self.gdf['_area_m2'] = self.gdf_metric.geometry.area

        near_dupes = []
        checked_pairs = set()

        # Use bounding-box expansion (cheap) instead of a true geometric
        # buffer (expensive) to find candidates. A true .buffer() recomputes
        # an offset curve around every vertex - for complex real-world
        # polygons (e.g. WDPA multi-part country/EEZ boundaries with
        # thousands of vertices) across hundreds of thousands of features,
        # this becomes a major bottleneck. Expanding the bounding box by the
        # tolerance is nearly free and gives the same candidate set for
        # index lookup purposes; the exact distance check below (unchanged)
        # still confirms real matches, so correctness is unaffected.
        bounds = self.gdf_metric.geometry.bounds
        expanded_boxes = [
            box(
                row.minx - self.tolerance_meters, row.miny - self.tolerance_meters,
                row.maxx + self.tolerance_meters, row.maxy + self.tolerance_meters
            )
            for row in bounds.itertuples(index=False)
        ]
        sindex = self.gdf_metric.sindex

        for idx1 in range(len(self.gdf)):
            geom1_metric = self.gdf_metric.geometry.iloc[idx1]
            if geom1_metric is None or geom1_metric.is_empty:
                continue

            candidate_positions = list(sindex.query(expanded_boxes[idx1], predicate='intersects'))

            for idx2 in candidate_positions:
                if idx2 <= idx1:
                    continue
                pair_key = (idx1, idx2)
                if pair_key in checked_pairs:
                    continue
                checked_pairs.add(pair_key)

                row1 = self.gdf.iloc[idx1]
                row2 = self.gdf.iloc[idx2]
                geom1_m = self.gdf_metric.geometry.iloc[idx1]
                geom2_m = self.gdf_metric.geometry.iloc[idx2]

                if geom1_m.is_empty or geom2_m.is_empty:
                    continue

                area1 = row1['_area_m2']
                area2 = row2['_area_m2']

                # Points/lines have zero area - area-ratio comparison is
                # meaningless (and max(0,0) would divide by zero), so skip
                if area1 == 0 or area2 == 0:
                    continue

                area_diff = abs(area1 - area2)
                area_diff_pct = (area_diff / max(area1, area2)) * 100

                if area_diff_pct > area_threshold_percent:
                    continue

                distance = geom1_m.distance(geom2_m)

                if distance > self.tolerance_meters:
                    continue

                # Use simplified geometries for the expensive intersection/
                # union math - this is what actually dominates runtime on
                # complex real-world polygons (see class docstring note)
                geom1_s = self.gdf_simplified.geometry.iloc[idx1]
                geom2_s = self.gdf_simplified.geometry.iloc[idx2]
                iou = self._calculate_iou(geom1_s, geom2_s)

                if iou > iou_threshold:
                    near_dupes.append({
                        'feature_1_id': row1.get('id', idx1),
                        'feature_1_name': row1.get('NAME', 'N/A'),
                        'feature_1_workshop': row1.get('Workshop', 'N/A'),
                        'feature_2_id': row2.get('id', idx2),
                        'feature_2_name': row2.get('NAME', 'N/A'),
                        'feature_2_workshop': row2.get('Workshop', 'N/A'),
                        'area_diff_percent': round(area_diff_pct, 2),
                        'spatial_distance_m': round(distance, 2),
                        'intersection_over_union': round(iou, 4),
                        'risk_level': 'high' if iou > 0.95 else 'medium'
                    })
        
        print(f"  [DuplicateDetector] Near-duplicate check done in {_time.time()-_t0:.1f}s ({len(near_dupes)} found)", flush=True)
        self.results['near_duplicates'] = {
            'total_count': len(near_dupes),
            'area_threshold_percent': area_threshold_percent,
            'iou_threshold': iou_threshold,
            'distance_threshold_m': self.tolerance_meters,
            'candidates': near_dupes,
            'severity': self._assess_severity(len(near_dupes) / len(self.gdf))
        }
        
        return self.results['near_duplicates']
    
    def detect_overlapping_features(self, 
                                   overlap_threshold_percent: float = 10) -> Dict:
        """
        Identify significantly overlapping features

        Uses a spatial index (same reasoning as detect_near_duplicates) to
        avoid O(n^2) all-pairs comparison on large real-world datasets.
        """
        print(f"  [DuplicateDetector] Checking overlaps for {len(self.gdf)} features...", flush=True)
        import time as _time
        _t0 = _time.time()
        overlaps = []
        checked_pairs = set()
        sindex = self.gdf_metric.sindex

        for idx1 in range(len(self.gdf)):
            geom1_m = self.gdf_metric.geometry.iloc[idx1]
            if geom1_m is None or geom1_m.is_empty:
                continue

            candidate_positions = list(sindex.query(geom1_m, predicate='intersects'))

            for idx2 in candidate_positions:
                if idx2 <= idx1:
                    continue
                pair_key = (idx1, idx2)
                if pair_key in checked_pairs:
                    continue
                checked_pairs.add(pair_key)

                row1 = self.gdf.iloc[idx1]
                row2 = self.gdf.iloc[idx2]
                # Use simplified geometries for the expensive intersects()/
                # intersection() calls - see class __init__ docstring note
                # on why full-precision geometry ops dominate runtime here
                geom1 = self.gdf_simplified.geometry.iloc[idx1]
                geom2 = self.gdf_simplified.geometry.iloc[idx2]

                # Points/lines have zero area - "overlap" as a % of area is
                # meaningless for them, so skip
                if geom1.area == 0 or geom2.area == 0:
                    continue

                # GEOS overlay ops can occasionally raise GEOSException on
                # certain vertex configurations even for .is_valid geometries
                # (see _calculate_iou docstring) - skip the pair rather than
                # crashing a run that may have taken tens of minutes so far.
                try:
                    if not geom1.intersects(geom2):
                        continue
                    intersection_area = geom1.intersection(geom2).area
                except GEOSException as e:
                    print(f"  [DuplicateDetector] Skipped overlap check for a "
                          f"geometry pair after GEOS error: {e}", flush=True)
                    continue

                if intersection_area == 0:
                    continue

                overlap_pct_1 = (intersection_area / geom1.area) * 100
                overlap_pct_2 = (intersection_area / geom2.area) * 100
                max_overlap = max(overlap_pct_1, overlap_pct_2)

                if max_overlap >= overlap_threshold_percent:
                    overlaps.append({
                        'feature_1_id': row1.get('id', idx1),
                        'feature_1_name': row1.get('NAME', 'N/A'),
                        'feature_1_workshop': row1.get('Workshop', 'N/A'),
                        'feature_2_id': row2.get('id', idx2),
                        'feature_2_name': row2.get('NAME', 'N/A'),
                        'feature_2_workshop': row2.get('Workshop', 'N/A'),
                        'overlap_area_m2': round(intersection_area, 2),
                        'overlap_percent_of_f1': round(overlap_pct_1, 2),
                        'overlap_percent_of_f2': round(overlap_pct_2, 2),
                        'reason': self._infer_overlap_reason(
                            row1.get('Workshop'), row2.get('Workshop')
                        )
                    })
        
        print(f"  [DuplicateDetector] Overlap check done in {_time.time()-_t0:.1f}s ({len(overlaps)} found)", flush=True)
        self.results['overlaps'] = {
            'total_count': len(overlaps),
            'threshold_percent': overlap_threshold_percent,
            'pairs': overlaps,
            'severity': self._assess_severity(len(overlaps) / len(self.gdf))
        }
        
        return self.results['overlaps']
    
    @staticmethod
    def _calculate_iou(geom1, geom2) -> float:
        """
        Calculate Jaccard Index (Intersection over Union)

        GEOS overlay operations (intersection/union) can occasionally raise
        GEOSException (e.g. "TopologyException: side location conflict")
        even on geometries that pass .is_valid - this is a known GEOS
        numerical-robustness limitation on certain vertex configurations,
        not something the earlier make_valid() repair pass can guarantee
        against. Retrying with a fresh make_valid() resolves most cases;
        if it still fails, the pair is skipped (treated as not a near-
        duplicate) instead of crashing a run that may have taken tens of
        minutes to reach this point.
        """
        import shapely
        from shapely.errors import GEOSException

        try:
            intersection = geom1.intersection(geom2).area
            union = geom1.union(geom2).area
        except GEOSException as e:
            try:
                geom1_fixed = shapely.make_valid(geom1)
                geom2_fixed = shapely.make_valid(geom2)
                intersection = geom1_fixed.intersection(geom2_fixed).area
                union = geom1_fixed.union(geom2_fixed).area
            except GEOSException:
                print(f"  [DuplicateDetector] Skipped IoU for a geometry pair "
                      f"after GEOS error: {e}", flush=True)
                return 0
        return intersection / union if union > 0 else 0
    
    @staticmethod
    def _assess_severity(ratio: float) -> str:
        """Assess data quality severity"""
        if ratio < 0.001:
            return 'excellent'
        elif ratio < 0.01:
            return 'good'
        elif ratio < 0.05:
            return 'acceptable'
        else:
            return 'poor'
    
    @staticmethod
    def _infer_overlap_reason(workshop1: str, workshop2: str) -> str:
        """Suggest why features overlap"""
        if workshop1 != workshop2 and workshop1 and workshop2:
            return f"Different workshops: {workshop1} vs {workshop2}"
        return "Same workshop or unknown"
    
    def generate_report(self) -> Dict:
        """Generate comprehensive duplicate detection report"""
        
        # Calculate overall quality score
        exact_dup_ratio = len(self.gdf[self.gdf.duplicated(subset=['_geo_hash'], keep=False)]) / len(self.gdf)
        near_dup_count = len(self.results.get('near_duplicates', {}).get('candidates', []))
        overlap_count = len(self.results.get('overlaps', {}).get('pairs', []))
        
        total_issues = (
            exact_dup_ratio * len(self.gdf) +
            near_dup_count * 0.5 +
            overlap_count * 0.3
        )
        
        quality_score = max(0, 100 - (total_issues / len(self.gdf) * 100))
        
        return {
            'timestamp': pd.Timestamp.now().isoformat(),
            'dataset_summary': {
                'total_features': len(self.gdf),
                'total_features_with_issues': (
                    self.results.get('exact_duplicates', {}).get('total_count', 0)
                    + len(self.results.get('near_duplicates', {}).get('candidates', []))
                    + len(self.results.get('overlaps', {}).get('pairs', []))
                )
            },
            'duplicate_analysis': self.results.get('exact_duplicates', {}),
            'near_duplicate_analysis': self.results.get('near_duplicates', {}),
            'overlap_analysis': self.results.get('overlaps', {}),
            'overall_quality_score': round(quality_score, 2),
            'quality_grade': self._assess_severity(total_issues / len(self.gdf)),
            'recommendations': self._generate_recommendations()
        }
    
    def _generate_recommendations(self) -> List[str]:
        """Generate data quality recommendations"""
        recommendations = []
        
        exact_dup_count = len(self.gdf[self.gdf.duplicated(subset=['_geo_hash'], keep=False)])
        if exact_dup_count > 0:
            recommendations.append(
                f"Remove {exact_dup_count} exact duplicate geometries"
            )
        
        near_dup_count = len(self.results.get('near_duplicates', {}).get('candidates', []))
        if near_dup_count > 5:
            recommendations.append(
                f"Review {near_dup_count} near-duplicates; may indicate data entry errors"
            )
        
        overlap_count = len(self.results.get('overlaps', {}).get('pairs', []))
        if overlap_count > 10:
            recommendations.append(
                f"Reconcile {overlap_count} overlapping features across workshops"
            )
        
        if not recommendations:
            recommendations.append("Dataset quality is excellent; no major issues detected")
        
        return recommendations