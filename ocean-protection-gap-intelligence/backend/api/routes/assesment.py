# backend/api/routes/assessment.py

from fastapi import APIRouter, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
import geopandas as gpd
import tempfile
import json
from pathlib import Path

from backend.services.assessment.duplicate_detector import DuplicateDetector
from backend.services.assessment.similarity_analyzer import SimilarityAnalyzer
from backend.services.assessment.geo_validator import GeoValidator
from backend.services.assessment.country_mapper import CountryMapper

router = APIRouter(prefix="/api/assessment", tags=["assessment"])

@router.get("/health")
def health_check():
    """Health check endpoint"""
    return {"status": "healthy"}

@router.post("/analyze")
async def analyze_dataset(file: UploadFile = File(...)):
    """
    Upload a GeoJSON/GeoPackage file and run full assessment
    """
    try:
        # Save temp file
        with tempfile.NamedTemporaryFile(delete=False, suffix='.geojson') as tmp:
            content = await file.read()
            tmp.write(content)
            tmp_path = tmp.name
        
        # Load data
        gdf = gpd.read_file(tmp_path)
        
        # Run all assessments
        results = {
            'timestamp': pd.Timestamp.now().isoformat(),
            'file_name': file.filename,
            'feature_count': len(gdf),
        }
        
        # 1. Duplicates
        dup_detector = DuplicateDetector(gdf, tolerance_meters=100)
        dup_detector.detect_exact_duplicates()
        dup_detector.detect_near_duplicates()
        dup_detector.detect_overlapping_features()
        results['duplicates'] = dup_detector.generate_report()
        
        # 2. Similarity
        sim_analyzer = SimilarityAnalyzer(gdf)
        sim_analyzer.analyze_attribute_similarity()
        sim_analyzer.analyze_spatial_clustering()
        sim_analyzer.analyze_workshop_patterns()
        sim_analyzer.analyze_property_distribution()
        results['similarity'] = sim_analyzer.generate_similarity_report()
        
        # 3. Geo-validity
        geo_validator = GeoValidator(gdf)
        results['geo_validity'] = geo_validator.validate_all()
        
        # 4. Country coverage
        country_mapper = CountryMapper(gdf)
        country_mapper.map_features_to_countries()
        country_mapper.analyze_country_coverage()
        results['country_coverage'] = country_mapper.results.get('country_coverage', {})
        
        return JSONResponse(content=results, status_code=200)
    
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        Path(tmp_path).unlink(missing_ok=True)

@router.get("/duplicates")
def get_duplicate_metrics():
    """Get cached duplicate detection metrics"""
    # Load from file or database
    try:
        with open('data/processed/duplicate_report.json') as f:
            return json.load(f)
    except:
        return {"error": "No report available. Run analysis first."}

@router.get("/similarity")
def get_similarity_metrics():
    """Get cached similarity analysis"""
    try:
        with open('data/processed/similarity_report.json') as f:
            return json.load(f)
    except:
        return {"error": "No report available. Run analysis first."}

@router.get("/geo-validity")
def get_geo_validity_metrics():
    """Get cached geo-validity report"""
    try:
        with open('data/processed/geo_validity_report.json') as f:
            return json.load(f)
    except:
        return {"error": "No report available. Run analysis first."}

@router.get("/countries")
def get_country_coverage():
    """Get country coverage metrics"""
    try:
        with open('data/processed/country_coverage_report.json') as f:
            return json.load(f)
    except:
        return {"error": "No report available. Run analysis first."}

@router.get("/summary")
def get_summary():
    """Get summary of all assessments"""
    summary = {
        'duplicates': None,
        'similarity': None,
        'geo_validity': None,
        'country_coverage': None
    }
    
    try:
        with open('data/processed/duplicate_report.json') as f:
            report = json.load(f)
            summary['duplicates'] = {
                'exact_duplicates': report.get('duplicate_analysis', {}).get('total_count'),
                'quality_grade': report.get('quality_grade')
            }
    except:
        pass
    
    return summary