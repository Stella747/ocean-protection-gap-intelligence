# backend/services/assessment/similarity_analyzer.py

import re
import geopandas as gpd
import pandas as pd
import numpy as np
from difflib import SequenceMatcher
from shapely.geometry import box
from typing import Dict, List


class SimilarityAnalyzer:
    """
    Finds attribute and spatial similarity patterns that fall short of
    exact/near duplicates but may still indicate data quality issues:
    fuzzy name matches, spatial clusters, workshop imbalances, and
    attribute value distributions.
    """

    def __init__(self, gdf: gpd.GeoDataFrame,
                 name_similarity_threshold: float = 0.7,
                 spatial_cluster_distance_km: float = 50):
        """
        Args:
            gdf: GeoDataFrame to analyze
            name_similarity_threshold: fuzzy-match ratio (0-1) above which two
                NAME values are considered "similar" (1.0 = identical strings,
                which are already caught by DuplicateDetector, so this looks
                for near-matches below that)
            spatial_cluster_distance_km: max centroid distance for two
                features to be grouped into the same spatial cluster
        """
        self.gdf = gdf.copy()
        self.name_similarity_threshold = name_similarity_threshold
        self.spatial_cluster_distance_km = spatial_cluster_distance_km
        self.results = {}

    def analyze_attribute_similarity(self) -> Dict:
        """
        Fuzzy-match the NAME field across all feature pairs to catch
        near-duplicate naming (typos, "DUPLICATE"/"COPY" suffixes,
        inconsistent capitalization, etc.) that exact hashing would miss.

        Comparing every possible pair with SequenceMatcher is O(n^2) - at
        real-world scale (e.g. WDPA, ~300k features) that's tens of billions
        of comparisons and effectively never finishes. Instead, names are
        blocked using a token-based inverted index: two names are only
        compared if they share at least one normalized word token (or a
        4-character token prefix, to also catch single-word typos). This
        still catches the common real-world cases - shared words, suffixes
        like "DUPLICATE"/"COPY", case differences - while skipping
        comparisons between names that have nothing in common. Pathologically
        common tokens (shared by huge numbers of names) are capped so a
        single block can't recreate the O(n^2) blowup on its own.
        """
        similar_pairs = []

        if 'NAME' not in self.gdf.columns:
            self.results['attribute_similarity'] = {
                'similar_pairs_count': 0,
                'pairs': [],
                'note': "No 'NAME' column present; attribute similarity skipped"
            }
            return self.results['attribute_similarity']

        names = self.gdf['NAME'].fillna('').astype(str)
        lower_names = names.str.lower()

        MAX_BLOCK_SIZE = 500

        token_index: Dict[str, List[int]] = {}
        for idx, name in enumerate(lower_names):
            if not name:
                continue
            tokens = set(re.findall(r'\w+', name))
            keys = set(tokens)
            keys.update(tok[:4] for tok in tokens if len(tok) >= 4)
            for key in keys:
                token_index.setdefault(key, []).append(idx)

        checked_pairs = set()
        for idxs in token_index.values():
            if len(idxs) < 2 or len(idxs) > MAX_BLOCK_SIZE:
                continue
            for i in range(len(idxs)):
                for j in range(i + 1, len(idxs)):
                    idx1, idx2 = idxs[i], idxs[j]
                    pair_key = (idx1, idx2) if idx1 < idx2 else (idx2, idx1)
                    if pair_key in checked_pairs:
                        continue
                    checked_pairs.add(pair_key)

                    name1, name2 = names.iloc[idx1], names.iloc[idx2]
                    if not name1 or not name2:
                        continue

                    ratio = SequenceMatcher(None, name1.lower(), name2.lower()).ratio()

                    # ratio == 1.0 means identical strings; that's exact-duplicate
                    # territory (DuplicateDetector's job), so only flag near-matches
                    if self.name_similarity_threshold <= ratio < 1.0:
                        row1 = self.gdf.iloc[idx1]
                        row2 = self.gdf.iloc[idx2]
                        similar_pairs.append({
                            'feature_1_id': row1.get('id', idx1),
                            'feature_1_name': name1,
                            'feature_2_id': row2.get('id', idx2),
                            'feature_2_name': name2,
                            'similarity_ratio': round(ratio, 4)
                        })

        self.results['attribute_similarity'] = {
            'similar_pairs_count': len(similar_pairs),
            'threshold': self.name_similarity_threshold,
            'pairs': sorted(similar_pairs, key=lambda p: p['similarity_ratio'], reverse=True)
        }

        return self.results['attribute_similarity']

    def analyze_spatial_clustering(self) -> Dict:
        if len(self.gdf) == 0:
            self.results['spatial_clustering'] = {'clusters_detected': 0, 'clusters': []}
            return self.results['spatial_clustering']

        # Reproject to a metric CRS so distance is in real meters, not degrees
        try:
            metric_gdf = self.gdf.to_crs(self.gdf.estimate_utm_crs())
        except Exception:
            # Fallback: global equal-area projection if UTM estimation fails
            # (e.g. dataset spans too wide an area for a single UTM zone)
            metric_gdf = self.gdf.to_crs('EPSG:6933')

        centroids = metric_gdf.geometry.centroid
        n = len(centroids)
        threshold_m = self.spatial_cluster_distance_km * 1000

        # Union-find clustering by centroid distance
        parent = list(range(n))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(i, j):
            ri, rj = find(i), find(j)
            if ri != rj:
                parent[ri] = rj

        # Comparing every pair of centroids is O(n^2) - infeasible at
        # real-world scale (e.g. n=300k -> ~4.5e10 distance calls). Instead,
        # use a spatial index: for each centroid, only check candidates whose
        # bounding box (expanded by threshold_m) could possibly be within
        # range, then confirm with the exact distance check (unchanged).
        sindex = centroids.sindex
        checked_pairs = set()
        for i in range(n):
            pt = centroids.iloc[i]
            if pt is None or pt.is_empty:
                continue
            query_box = box(
                pt.x - threshold_m, pt.y - threshold_m,
                pt.x + threshold_m, pt.y + threshold_m
            )
            candidates = sindex.query(query_box, predicate='intersects')
            for j in candidates:
                if j <= i:
                    continue
                pair_key = (i, j)
                if pair_key in checked_pairs:
                    continue
                checked_pairs.add(pair_key)
                if centroids.iloc[i].distance(centroids.iloc[j]) <= threshold_m:
                    union(i, j)

        groups = {}
        for i in range(n):
            root = find(i)
            groups.setdefault(root, []).append(i)

        clusters = []
        for members in groups.values():
            if len(members) > 1:
                clusters.append({
                    'size': len(members),
                    'feature_ids': [
                        self.gdf.iloc[m].get('id', m) for m in members
                    ],
                    'feature_names': [
                        self.gdf.iloc[m].get('NAME', 'N/A') for m in members
                    ]
                })

        self.results['spatial_clustering'] = {
            'clusters_detected': len(clusters),
            'distance_threshold_km': self.spatial_cluster_distance_km,
            'clusters': sorted(clusters, key=lambda c: c['size'], reverse=True)
        }

        return self.results['spatial_clustering']

    def analyze_workshop_patterns(self) -> Dict:
        
        if 'Workshop' not in self.gdf.columns:
            self.results['workshop_patterns'] = {
                'workshop_count': 0,
                'note': "No 'Workshop' column present; workshop analysis skipped"
            }
            return self.results['workshop_patterns']

        workshop_counts = self.gdf['Workshop'].fillna('Unknown').value_counts().to_dict()
        total = len(self.gdf)

        dominant_workshop = None
        if workshop_counts:
            top_name, top_count = max(workshop_counts.items(), key=lambda x: x[1])
            if top_count / total >= 0.5:
                dominant_workshop = {'workshop': top_name, 'share_percent': round(top_count / total * 100, 2)}

        self.results['workshop_patterns'] = {
            'workshop_count': len(workshop_counts),
            'features_per_workshop': workshop_counts,
            'features_without_workshop': int(self.gdf['Workshop'].isna().sum()),
            'dominant_workshop': dominant_workshop
        }

        return self.results['workshop_patterns']

    def analyze_property_distribution(self) -> Dict:
       
        columns_summary = {}
        attribute_cols = [c for c in self.gdf.columns if c != self.gdf.geometry.name]

        for col in attribute_cols:
            series = self.gdf[col]
            null_count = int(series.isna().sum())
            summary = {
                'dtype': str(series.dtype),
                'null_count': null_count,
                'null_percentage': round(null_count / len(self.gdf) * 100, 2) if len(self.gdf) > 0 else 0,
                'unique_count': int(series.nunique(dropna=True))
            }

            if pd.api.types.is_numeric_dtype(series):
                non_null = series.dropna()
                if len(non_null) > 0:
                    summary['numeric_stats'] = {
                        'min': float(non_null.min()),
                        'max': float(non_null.max()),
                        'mean': float(non_null.mean()),
                        'median': float(non_null.median())
                    }
            else:
                top_values = series.fillna('(null)').astype(str).value_counts().head(10).to_dict()
                summary['top_values'] = top_values

            columns_summary[col] = summary

        self.results['property_distribution'] = {
            'columns_analyzed': len(columns_summary),
            'columns': columns_summary
        }

        return self.results['property_distribution']

    def generate_similarity_report(self) -> Dict:
        """Generate comprehensive similarity analysis report"""

        # Ensure every analysis has run at least once
        if 'attribute_similarity' not in self.results:
            self.analyze_attribute_similarity()
        if 'spatial_clustering' not in self.results:
            self.analyze_spatial_clustering()
        if 'workshop_patterns' not in self.results:
            self.analyze_workshop_patterns()
        if 'property_distribution' not in self.results:
            self.analyze_property_distribution()

        return {
            'timestamp': pd.Timestamp.now().isoformat(),
            'total_features': len(self.gdf),
            'attribute_similarity': self.results['attribute_similarity'],
            'spatial_clustering': self.results['spatial_clustering'],
            'workshop_patterns': self.results['workshop_patterns'],
            'property_distribution': self.results['property_distribution'],
            'recommendations': self._generate_recommendations()
        }

    def _generate_recommendations(self) -> List[str]:
        """Generate recommendations based on similarity analysis"""
        recommendations = []

        similar_count = self.results.get('attribute_similarity', {}).get('similar_pairs_count', 0)
        if similar_count > 0:
            recommendations.append(
                f"Review {similar_count} near-duplicate name pairs; "
                "may indicate typos or unresolved duplicate submissions"
            )

        cluster_count = self.results.get('spatial_clustering', {}).get('clusters_detected', 0)
        if cluster_count > 0:
            recommendations.append(
                f"Review {cluster_count} spatial clusters of nearby features "
                "for possible redundant or overlapping submissions"
            )

        dominant = self.results.get('workshop_patterns', {}).get('dominant_workshop')
        if dominant:
            recommendations.append(
                f"'{dominant['workshop']}' accounts for {dominant['share_percent']}% of features; "
                "verify this reflects real coverage and not a data collection imbalance"
            )

        if not recommendations:
            recommendations.append("No significant similarity or distribution issues detected")

        return recommendations