# backend/services/assessment/country_mapper.py

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point
import json
from typing import Dict, List, Set, Tuple
import warnings

warnings.filterwarnings('ignore')

class CountryMapper:
    """
    Maps geospatial features to countries and analyzes coverage
    """
    
    def __init__(self, gdf: gpd.GeoDataFrame, countries_geojson_path: str = None):
        """
        Args:
            gdf: GeoDataFrame with features to map
            countries_geojson_path: Path to world countries boundary file
                (e.g., Natural Earth 1:10m or GADM)
        """
        self.gdf = gdf.copy()
        self.countries_geojson_path = countries_geojson_path
        self.countries_gdf = None
        self.results = {}
        
        if countries_geojson_path:
            try:
                self.countries_gdf = gpd.read_file(countries_geojson_path)
            except Exception as e:
                print(f"Warning: Could not load countries file: {e}")
    
    def map_features_to_countries(self) -> Dict:
        """
        Map each feature to its country/countries
        Uses centroid + intersection methods
        """
        feature_countries = []
        
        for idx, row in self.gdf.iterrows():
            geom = row.geometry
            
            if geom.is_empty:
                continue
            
            # Method 1: Centroid lookup (fastest)
            centroid = geom.centroid
            countries = self._find_countries_by_centroid(centroid)
            
            # Method 2: If centroid misses, use intersection
            if not countries and self.countries_gdf is not None:
                countries = self._find_countries_by_intersection(geom)
            
            feature_countries.append({
                'feature_id': row.get('id', idx),
                'feature_name': row.get('NAME', 'N/A'),
                'workshop': row.get('Workshop', 'N/A'),
                'countries': countries,
                'country_count': len(countries),
                'centroid_lat': float(centroid.y),
                'centroid_lon': float(centroid.x)
            })
        
        self.results['feature_countries_mapping'] = feature_countries
        return feature_countries
    
    def _find_countries_by_centroid(self, centroid: Point) -> List[str]:
        """
        Find country containing a point (centroid)
        Uses pre-built country boundaries
        """
        if self.countries_gdf is None:
            return []
        
        points_gdf = gpd.GeoDataFrame(
            geometry=[centroid],
            crs=self.gdf.crs or 'EPSG:4326'
        )
        
        try:
            if self.countries_gdf.crs != points_gdf.crs:
                points_gdf = points_gdf.to_crs(self.countries_gdf.crs)
            
            result = gpd.sjoin(points_gdf, self.countries_gdf, how='inner', predicate='within')
            
            if len(result) > 0:
                country_col = 'ADMIN' if 'ADMIN' in self.countries_gdf.columns else 'NAME'
                countries = result[country_col].tolist()
                return list(set(countries))
            
            return []
        except Exception as e:
            print(f"Error in centroid lookup: {e}")
            return []
    
    def _find_countries_by_intersection(self, geom) -> List[str]:
        """
        Find countries intersecting a geometry
        More expensive but handles edge cases
        """
        if self.countries_gdf is None:
            return []
        
        intersecting = []
        
        try:
            for idx, country_row in self.countries_gdf.iterrows():
                if geom.intersects(country_row.geometry):
                    country_col = 'ADMIN' if 'ADMIN' in self.countries_gdf.columns else 'NAME'
                    intersecting.append(country_row[country_col])
            
            return intersecting
        except Exception as e:
            print(f"Error in intersection lookup: {e}")
            return []
    
    def analyze_country_coverage(self) -> Dict:
        """
        Analyze which countries are covered and coverage statistics
        """
        if 'feature_countries_mapping' not in self.results:
            self.map_features_to_countries()
        
        mapping = self.results['feature_countries_mapping']
        
        all_countries = []
        for item in mapping:
            all_countries.extend(item['countries'])
        
        country_counts = pd.Series(all_countries).value_counts().to_dict() if all_countries else {}
        
        unique_countries = set(all_countries)
        features_with_country = len([m for m in mapping if m['country_count'] > 0])
        features_without_country = len([m for m in mapping if m['country_count'] == 0])
        
        coverage_percentage = (features_with_country / len(mapping) * 100) if len(mapping) > 0 else 0
        
        self.results['country_coverage'] = {
            'total_countries': len(unique_countries),
            'countries_list': sorted(list(unique_countries)),
            'country_feature_counts': country_counts,
            'features_with_country_assigned': features_with_country,
            'features_without_country_assigned': features_without_country,
            'coverage_percentage': coverage_percentage,
            'top_countries': self._get_top_countries(country_counts, top_n=10)
        }
        
        return self.results['country_coverage']
    
    def _get_top_countries(self, country_counts: Dict, top_n: int = 10) -> List[Dict]:
        """Get top N countries by feature count"""
        sorted_countries = sorted(
            country_counts.items(),
            key=lambda x: x[1],
            reverse=True
        )
        
        return [
            {'country': country, 'feature_count': count}
            for country, count in sorted_countries[:top_n]
        ]
    
    def get_countries_by_criteria(self, 
                                  min_features: int = 1,
                                  countries_filter: List[str] = None) -> Dict:
        """
        Query countries by specific criteria
        """
        if 'country_coverage' not in self.results:
            self.analyze_country_coverage()
        
        country_counts = self.results['country_coverage']['country_feature_counts']
        
        filtered = {
            country: count 
            for country, count in country_counts.items()
            if count >= min_features
        }
        
        if countries_filter:
            filtered = {
                country: count
                for country, count in filtered.items()
                if country in countries_filter
            }
        
        return {
            'query_criteria': {
                'min_features': min_features,
                'countries_filter': countries_filter
            },
            'results': filtered,
            'total_countries_matching': len(filtered),
            'total_features_matching': sum(filtered.values())
        }
    
    def get_underprotected_areas(self, 
                                protection_threshold_percent: float = 50) -> Dict:
        """
        Identify areas with insufficient protection/coverage
        """
        if 'country_coverage' not in self.results:
            self.analyze_country_coverage()
        
        coverage = self.results['country_coverage']
        country_counts = coverage['country_feature_counts']
        
        median_count = pd.Series(country_counts.values()).median()
        
        underprotected = {
            country: count
            for country, count in country_counts.items()
            if count < (median_count * protection_threshold_percent / 100)
        }
        
        recommendations = self._generate_protection_recommendations(
            underprotected,
            median_count
        )
        
        self.results['underprotected_areas'] = {
            'threshold_percent': protection_threshold_percent,
            'median_features_per_country': float(median_count),
            'underprotected_countries': underprotected,
            'count': len(underprotected),
            'recommendations': recommendations
        }
        
        return self.results['underprotected_areas']
    
    def _generate_protection_recommendations(self, 
                                            underprotected: Dict,
                                            median_count: float) -> List[str]:
        """Generate recommendations for underprotected areas"""
        recommendations = []
        
        if not underprotected:
            recommendations.append("All countries meet protection thresholds")
            return recommendations
        
        for country, count in sorted(underprotected.items(), key=lambda x: x[1]):
            gap = median_count - count
            recommendations.append(
                f"{country}: {int(count)} features (gap: {gap:.0f}). "
                f"Recommend identifying {int(gap)} additional important areas."
            )
        
        return recommendations
    
    def generate_country_coverage_report(self) -> Dict:
        """Generate comprehensive country coverage report"""
        
        if 'country_coverage' not in self.results:
            self.analyze_country_coverage()
        
        underprotected = self.get_underprotected_areas(protection_threshold_percent=50)
        
        coverage_data = self.results['country_coverage']
        total_countries = coverage_data['total_countries']
        total_features = coverage_data['features_with_country_assigned']
        coverage_pct = coverage_data['coverage_percentage']
        
        if total_countries >= 100 and coverage_pct > 95:
            grade = 'excellent'
        elif total_countries >= 80 and coverage_pct > 90:
            grade = 'good'
        elif total_countries >= 50 and coverage_pct > 80:
            grade = 'acceptable'
        else:
            grade = 'limited'
        
        return {
            'timestamp': pd.Timestamp.now().isoformat(),
            'summary': {
                'total_countries': total_countries,
                'total_features_mapped': total_features,
                'coverage_percentage': round(coverage_pct, 2),
                'grade': grade
            },
            'country_coverage': coverage_data,
            'underprotected_areas': underprotected,
            'top_10_countries': coverage_data['top_countries'],
            'insights': self._generate_coverage_insights(coverage_data, underprotected)
        }
    
    def _generate_coverage_insights(self, coverage_data: Dict, underprotected: Dict) -> List[str]:
        """Generate insights from coverage analysis"""
        insights = []
        
        total_countries = coverage_data['total_countries']
        if total_countries < 50:
            insights.append(
                f"Limited geographic coverage: Only {total_countries} countries represented. "
                "Consider data expansion to other regions."
            )
        elif total_countries >= 100:
            insights.append(
                f"Excellent global coverage: {total_countries} countries with identified areas."
            )
        
        top_country = coverage_data['top_countries'][0] if coverage_data['top_countries'] else None
        if top_country:
            insights.append(
                f"Hotspot region: {top_country['country']} has {top_country['feature_count']} "
                f"identified areas. May warrant additional protection resources."
            )
        
        underprotected_count = len(underprotected.get('underprotected_countries', {}))
        if underprotected_count > 0:
            insights.append(
                f"Gap identified: {underprotected_count} countries below median coverage. "
                "Consider targeted expansion in these regions."
            )
        
        coverage_pct = coverage_data['coverage_percentage']
        if coverage_pct < 100:
            features_unmapped = coverage_data['features_without_country_assigned']
            insights.append(
                f"Unassigned features: {features_unmapped} features could not be mapped to countries. "
                "Review maritime/EEZ boundaries."
            )
        
        if not insights:
            insights.append("Dataset shows balanced geographic distribution")
        
        return insights
    
    def export_country_mapping_csv(self, output_path: str = 'data/processed/country_mapping.csv'):
        """
        Export feature-to-country mapping as CSV
        """
        if 'feature_countries_mapping' not in self.results:
            self.map_features_to_countries()
        
        mapping = self.results['feature_countries_mapping']
        
        rows = []
        for item in mapping:
            for country in item['countries']:
                rows.append({
                    'feature_id': item['feature_id'],
                    'feature_name': item['feature_name'],
                    'workshop': item['workshop'],
                    'country': country,
                    'centroid_lat': item['centroid_lat'],
                    'centroid_lon': item['centroid_lon']
                })
        
        df = pd.DataFrame(rows)
        df.to_csv(output_path, index=False)
        
        print(f"Exported country mapping to: {output_path}")
        return output_path