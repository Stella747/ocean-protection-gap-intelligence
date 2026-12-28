"""ISRA loader: synthetic fixture only (real ISRA data is licence-restricted
and must never be committed)."""
import geopandas as gpd
from shapely.geometry import Polygon

from backend.core.loaders import _isra_iso3, load_all, load_isra
from backend.core.schema import CANONICAL_COLUMN_NAMES
from scripts.build_isra_figures import figures


def _square(x, y, s=1.0):
    return Polygon([(x, y), (x + s, y), (x + s, y + s), (x, y + s)])


def _fixture(tmp_path):
    bowtie = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])  # self-intersecting
    gdf = gpd.GeoDataFrame(
        {
            "isra_code": ["ISRA1", "ISRA1", "ISRA2", "ISRA3"],
            "Status": ["ISRA"] * 4,
            "Name": ["Alpha Bay", "recommended buffer", "Beta Sound", "Gamma Reef"],
            "Jurisdicti": [
                "Antarctica, Areas Beyond National Jurisdiction",
                "Antarctica",
                "Tanzania (United Republic of)",
                "Hawaii, Unknownland",
            ],
            "Region": ["R"] * 4,
            "Criteria": ["C"] * 4,
            "Subcriteri": ["C1"] * 4,
            "MinDepth": [1, 1, 2, 3],
            "MaxDepth": [5, 5, 6, 7],
            "Order": ["X"] * 4,
            "URL": ["u"] * 4,
        },
        geometry=[_square(0, 0), _square(0, 0, 2), bowtie, _square(5, 5)],
        crs="EPSG:4326",
    )
    path = tmp_path / "isra_all.shp"
    gdf.to_file(path, engine="pyogrio")
    return path


def test_load_isra_drops_buffers_repairs_and_maps_countries(tmp_path):
    out = load_isra(_fixture(tmp_path))
    assert list(out.columns) == list(CANONICAL_COLUMN_NAMES)
    assert len(out) == 3  # buffer dropped
    assert out.geometry.is_valid.all()
    assert set(out["region_type"]) == {"important_area"}
    assert set(out["dataset"]) == {"ISRA"}
    by_code = dict(zip(out["source_id"], out["iso3"]))
    assert by_code["ISRA1"] == "ATA;ABNJ"
    assert by_code["ISRA2"] == "TZA"
    assert by_code["ISRA3"] == "USA"  # unknown name dropped, not guessed


def test_load_isra_missing_file_is_empty(tmp_path):
    assert load_isra(raw_dir=tmp_path).empty


def test_isra_iso3_handles_missing():
    assert _isra_iso3(None) is None
    assert _isra_iso3(float("nan")) is None
    assert _isra_iso3("Joint regime area Japan-Korea") == "JPN;KOR"


def test_isra_is_not_in_load_all_source():
    """Licence guard: ISRA shapes must not flow into the published pipeline."""
    import inspect

    assert "load_isra" not in inspect.getsource(load_all)


def test_figures_counts_shared_areas_per_jurisdiction(tmp_path):
    fig = figures(load_isra(_fixture(tmp_path)))
    assert fig["ATA"]["areas"] == 1 and fig["ABNJ"]["areas"] == 1
    assert fig["TZA"]["areas"] == 1
    assert "geometry" not in fig["TZA"]


# ------------------------------------------------------------------ where the ISRA files are kept (7 Dec)

def test_isra_dir_order_explicit_then_env_then_home_then_old_place(tmp_path, monkeypatch):
    from backend.core import loaders

    home_default = tmp_path / "home" / "isra-private" / "ISRA"
    monkeypatch.setattr(loaders, "ISRA_HOME_DEFAULT", home_default)
    monkeypatch.delenv("ISRA_DIR", raising=False)
    assert loaders.isra_dir() == loaders.RAW_DIR / "ISRA"  # nothing configured: the old place
    home_default.mkdir(parents=True)
    assert loaders.isra_dir() == home_default  # the home-folder default, when it exists
    elsewhere = tmp_path / "elsewhere"
    monkeypatch.setenv("ISRA_DIR", str(elsewhere))
    assert loaders.isra_dir() == elsewhere  # the environment variable wins over the default
    assert loaders.isra_dir(tmp_path / "raw") == tmp_path / "raw" / "ISRA"  # an explicit raw_dir wins over both


def test_load_isra_finds_the_files_in_the_configured_folder(tmp_path, monkeypatch):
    from backend.core import loaders

    folder = tmp_path / "private" / "ISRA" / "isra_all"
    folder.mkdir(parents=True)
    shp = _fixture(folder)
    assert shp.exists()
    monkeypatch.setenv("ISRA_DIR", str(tmp_path / "private" / "ISRA"))
    assert loaders.find_isra_shapefile() == shp
    assert len(loaders.load_isra()) == 3


def test_the_project_folder_holds_no_original_isra_files():
    """Term 5: the original files must not travel with the project folder (zipped, synced, uploaded)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    originals = [p for p in (root / "data").rglob("*") if p.is_file() and p.name.lower() in {"isra_all.zip", "isra_all.shp", "isra_all.dbf", "isra_all.csv"}]
    assert originals == [], f"move these out of the project folder (see backend/core/loaders.isra_dir): {originals}"
