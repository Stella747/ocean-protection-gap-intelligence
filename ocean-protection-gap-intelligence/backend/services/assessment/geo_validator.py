# backend/services/assessment/geo_validator.py

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.validation import explain_validity
from typing import Dict, List


class GeoValidator:
    """
    Validates geometric integrity of a geospatial dataset:
    validity, coordinate ranges, topology, geometry types,
    Z-coordinates, nulls, and geometric consistency.
    """

    def __init__(self, gdf: gpd.GeoDataFrame):
        """
        Args:
            gdf: GeoDataFrame to validate
        """
        self.gdf = gdf.copy()
        self.results = {}

    def check_geometry_validity(self) -> Dict:
        """
        Check each geometry against shapely's validity rules
        (self-intersections, malformed rings, etc.)

        Uses GeoSeries.is_valid (vectorized, compiled GEOS code operating on
        the whole column at once) to find invalid geometries, then only
        calls the relatively expensive explain_validity() on that small
        subset, instead of iterating every row in Python via iterrows(),
        which recreates a full row Series each time and dominates runtime
        on large real-world datasets (e.g. 300k+ features).
        """
        geom = self.gdf.geometry
        present_mask = geom.notna() & (~geom.is_empty)
        valid_mask = geom.is_valid

        valid_count = int((valid_mask & present_mask).sum())
        invalid_idx = self.gdf.index[present_mask & (~valid_mask)]

        invalid_geometries = []
        for idx in invalid_idx:
            row = self.gdf.loc[idx]
            invalid_geometries.append({
                'id': row.get('id', idx),
                'name': row.get('NAME', 'N/A'),
                'reason': self._explain_geometry_error(row.geometry)
            })

        total = len(self.gdf)
        self.results['geometry_validity'] = {
            'valid_count': valid_count,
            'invalid_count': len(invalid_geometries),
            'invalid_geometries': invalid_geometries,
            'validity_percentage': (valid_count / total * 100) if total > 0 else 0
        }

        return self.results['geometry_validity']

    def check_coordinate_ranges(self) -> Dict:
        """
        Check that all coordinates fall within valid lon/lat ranges
        and that bounding boxes are well-formed (minx <= maxx, miny <= maxy)

        Bounds and the range checks are computed as vectorized numpy arrays
        for the whole dataset at once; per-row lookups (id/name) are only
        done for the small subset that's actually flagged, avoiding a full
        iterrows() pass over every feature.
        """
        bounds_df = self.gdf.geometry.bounds
        minx, miny = bounds_df['minx'].to_numpy(), bounds_df['miny'].to_numpy()
        maxx, maxy = bounds_df['maxx'].to_numpy(), bounds_df['maxy'].to_numpy()

        issues_mask = (
            (minx < -180) | (maxx > 180) |
            (miny < -90) | (maxy > 90) |
            (minx > maxx) | (miny > maxy)
        )

        out_of_bounds_features = []
        flagged_positions = np.nonzero(issues_mask)[0]
        for pos in flagged_positions:
            idx = self.gdf.index[pos]
            row = self.gdf.loc[idx]
            bounds = tuple(bounds_df.iloc[pos])
            issues = self._identify_bound_issues(bounds)
            if issues:
                out_of_bounds_features.append({
                    'id': row.get('id', idx),
                    'name': row.get('NAME', 'N/A'),
                    'issues': issues,
                    'bounds': list(bounds)
                })

        self.results['coordinate_ranges'] = {
            'out_of_bounds_count': len(out_of_bounds_features),
            'out_of_bounds_features': out_of_bounds_features
        }

        return self.results['coordinate_ranges']

    def check_topology(self) -> Dict:
        """
        Check topological issues

        The self-intersection check is fully vectorized (GeoSeries.is_simple).
        The ring/duplicate-node checks need per-geometry access to the
        exterior ring, so they're restricted up front to just the Polygon
        subset via a vectorized geom_type mask, instead of running an
        iterrows() loop (with its per-row Series construction cost) over
        every feature in the dataset - including all the non-Polygon ones
        that would immediately be skipped anyway.
        """
        import shapely

        topology_issues = {
            'self_intersecting': [],
            'not_ring': [],
            'duplicate_nodes': []
        }

        geom = self.gdf.geometry
        poly_mask = (geom.geom_type == 'Polygon') & geom.notna() & (~geom.is_empty)

        simple_mask = geom.is_simple
        self_intersecting_idx = self.gdf.index[poly_mask & (~simple_mask)]
        for idx in self_intersecting_idx:
            row = self.gdf.loc[idx]
            topology_issues['self_intersecting'].append({
                'id': row.get('id', idx),
                'name': row.get('NAME', 'N/A')
            })

        poly_idx = self.gdf.index[poly_mask]
        if len(poly_idx) > 0:
            poly_geoms = geom.loc[poly_idx].values
            exteriors = shapely.get_exterior_ring(poly_geoms)
            is_ring_arr = shapely.is_ring(exteriors)

            for pos in np.nonzero(~is_ring_arr)[0]:
                idx = poly_idx[pos]
                row = self.gdf.loc[idx]
                topology_issues['not_ring'].append({
                    'id': row.get('id', idx),
                    'name': row.get('NAME', 'N/A')
                })

            for pos, ext in enumerate(exteriors):
                if ext is None:
                    continue
                coords = list(ext.coords)
                for i in range(len(coords) - 1):
                    if coords[i] == coords[i + 1]:
                        idx = poly_idx[pos]
                        row = self.gdf.loc[idx]
                        topology_issues['duplicate_nodes'].append({
                            'id': row.get('id', idx),
                            'name': row.get('NAME', 'N/A'),
                            'position': i
                        })
                        break

        self.results['topology'] = {
            'self_intersecting_count': len(topology_issues['self_intersecting']),
            'not_ring_count': len(topology_issues['not_ring']),
            'duplicate_nodes_count': len(topology_issues['duplicate_nodes']),
            'issues': topology_issues
        }

        return self.results['topology']

    def check_geometry_types(self) -> Dict:
        """
        Verify all geometries are expected type (Polygon, MultiPolygon)
        """
        geom_type_counts = self.gdf.geometry.geom_type.value_counts().to_dict()

        expected_types = ['Polygon', 'MultiPolygon']
        unexpected_types = []

        for geom_type, count in geom_type_counts.items():
            if geom_type not in expected_types:
                unexpected_types.append({
                    'type': geom_type,
                    'count': count,
                    'percentage': (count / len(self.gdf)) * 100
                })

        self.results['geometry_types'] = {
            'geom_type_distribution': geom_type_counts,
            'expected_types': expected_types,
            'unexpected_types': unexpected_types,
            'all_expected': len(unexpected_types) == 0
        }

        return self.results['geometry_types']

    def check_z_coordinates(self) -> Dict:
        """
        Check for Z coordinates and their validity

        has_z is checked as a vectorized GeoSeries property across the whole
        dataset at once; only the (typically small) subset of features that
        actually have Z coordinates is then iterated to pull out Z values -
        instead of an iterrows() loop over every feature.
        """
        geom = self.gdf.geometry
        has_z_mask = geom.notna() & geom.has_z
        has_z_idx = self.gdf.index[has_z_mask]

        has_z = [self.gdf.loc[idx].get('id', idx) for idx in has_z_idx]

        z_values = []
        for idx in has_z_idx:
            g = geom.loc[idx]
            if g.geom_type == 'Polygon':
                for coord in g.exterior.coords:
                    if len(coord) > 2:
                        z_values.append(coord[2])

        z_stats = {}
        if z_values:
            z_values = np.array(z_values)
            z_stats = {
                'min': float(np.min(z_values)),
                'max': float(np.max(z_values)),
                'mean': float(np.mean(z_values)),
                'std': float(np.std(z_values))
            }

        self.results['z_coordinates'] = {
            'features_with_z': len(has_z),
            'features_with_z_percentage': (len(has_z) / len(self.gdf)) * 100 if len(self.gdf) > 0 else 0,
            'z_statistics': z_stats,
            'note': 'Z coordinates detected; typically optional for marine features'
        }

        return self.results['z_coordinates']

    def check_null_geometries(self) -> Dict:
        """Check for null or missing geometries"""
        null_count = self.gdf.geometry.isna().sum()

        self.results['null_geometries'] = {
            'null_count': int(null_count),
            'null_percentage': (null_count / len(self.gdf)) * 100 if len(self.gdf) > 0 else 0
        }

        return self.results['null_geometries']

    def check_geometric_consistency(self) -> Dict:
        """
        Check for geometric inconsistencies across the dataset

        Aspect ratios are computed as vectorized numpy arrays from the bounds
        DataFrame instead of a Python loop over itertuples().
        """
        areas = self.gdf.geometry.area
        perimeters = self.gdf.geometry.length

        bounds_df = self.gdf.geometry.bounds
        width = (bounds_df['maxx'] - bounds_df['minx']).to_numpy()
        height = (bounds_df['maxy'] - bounds_df['miny']).to_numpy()
        valid_mask = (width > 0) & (height > 0)
        aspect_ratios = height[valid_mask] / width[valid_mask]

        self.results['geometric_consistency'] = {
            'area_statistics': {
                'min': float(areas.min()),
                'max': float(areas.max()),
                'mean': float(areas.mean()),
                'median': float(areas.median()),
                'std_dev': float(areas.std())
            },
            'perimeter_statistics': {
                'min': float(perimeters.min()),
                'max': float(perimeters.max()),
                'mean': float(perimeters.mean()),
                'median': float(perimeters.median()),
                'std_dev': float(perimeters.std())
            },
            'aspect_ratio_statistics': {
                'min': float(np.min(aspect_ratios)) if len(aspect_ratios) else 0,
                'max': float(np.max(aspect_ratios)) if len(aspect_ratios) else 0,
                'mean': float(np.mean(aspect_ratios)) if len(aspect_ratios) else 0
            }
        }

        return self.results['geometric_consistency']

    @staticmethod
    def _explain_geometry_error(geom) -> str:
        """Provide human-readable explanation of geometry errors"""
        if not geom.is_valid:
            explanation = explain_validity(geom)
            if 'Self-intersection' in explanation:
                return 'Polygon edges cross themselves'
            elif 'Ring' in explanation:
                return 'Ring structure is invalid'
            elif 'duplicate' in explanation.lower():
                return 'Duplicate coordinate points detected'
            else:
                return explanation
        return 'Unknown error'

    @staticmethod
    def _identify_bound_issues(bounds) -> List[str]:
        """Identify specific bound violations"""
        issues = []
        minx, miny, maxx, maxy = bounds

        if minx < -180 or maxx > 180:
            issues.append('Longitude out of range [-180, 180]')
        if miny < -90 or maxy > 90:
            issues.append('Latitude out of range [-90, 90]')
        if minx > maxx:
            issues.append('minx > maxx')
        if miny > maxy:
            issues.append('miny > maxy')

        return issues

    def validate_all(self) -> Dict:
        """
        Run every check in sequence and return the full validation report.
        This is the single entry point run_assessment.py calls.
        """
        self.check_geometry_validity()
        self.check_coordinate_ranges()
        self.check_topology()
        self.check_geometry_types()
        self.check_z_coordinates()
        self.check_null_geometries()
        self.check_geometric_consistency()

        return self.generate_validation_report()

    def generate_validation_report(self) -> Dict:
        """Generate comprehensive validation report"""

        # Calculate overall validity score
        valid_geoms = self.results.get('geometry_validity', {}).get('valid_count', 0)
        total_geoms = len(self.gdf)
        validity_percentage = (valid_geoms / total_geoms * 100) if total_geoms > 0 else 0

        # Determine grade
        if validity_percentage >= 99:
            grade = 'excellent'
        elif validity_percentage >= 95:
            grade = 'good'
        elif validity_percentage >= 90:
            grade = 'acceptable'
        else:
            grade = 'poor'

        return {
            'timestamp': pd.Timestamp.now().isoformat(),
            'overall_validity_percentage': round(validity_percentage, 2),
            'overall_grade': grade,
            'total_geometries': total_geoms,
            'geometry_validity': self.results.get('geometry_validity', {}),
            'coordinate_ranges': self.results.get('coordinate_ranges', {}),
            'topology': self.results.get('topology', {}),
            'geometry_types': self.results.get('geometry_types', {}),
            'z_coordinates': self.results.get('z_coordinates', {}),
            'null_geometries': self.results.get('null_geometries', {}),
            'geometric_consistency': self.results.get('geometric_consistency', {}),
            'recommendations': self._generate_recommendations(validity_percentage)
        }

    def _generate_recommendations(self, validity_percentage: float) -> List[str]:
        """Generate recommendations based on validation results"""
        recommendations = []

        if validity_percentage < 99:
            invalid_count = len(self.results.get('geometry_validity', {}).get('invalid_geometries', []))
            recommendations.append(
                f"Fix {invalid_count} invalid geometries using tools like QGIS or PostGIS ST_MakeValid()"
            )

        out_of_bounds = len(self.results.get('coordinate_ranges', {}).get('out_of_bounds_features', []))
        if out_of_bounds > 0:
            recommendations.append(
                f"Verify {out_of_bounds} features with out-of-bounds coordinates"
            )

        if not recommendations:
            recommendations.append("All geometries are valid and consistent")

        return recommendations