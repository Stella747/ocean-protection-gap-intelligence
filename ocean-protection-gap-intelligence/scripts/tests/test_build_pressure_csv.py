"""Tests for scripts/build_pressure_csv.py. Tiny synthetic CSVs in temporary folders; no real data, no network, no AWS."""
import math
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_pressure_csv as bc  # noqa: E402

HEADER = "date,cell_ll_lat,cell_ll_lon,mmsi,hours,fishing_hours\n"


def write_day(folder: Path, day: str, rows: list[tuple]) -> Path:
    """rows: (lat, lon, hours, fishing_hours); the mmsi is a dummy."""
    p = folder / f"mmsi-daily-csvs-10-v3-{day}.csv"
    p.write_text(HEADER + "".join(f"{day},{la},{lo},123456789,{h},{f}\n" for la, lo, h, f in rows), encoding="utf-8")
    return p


def test_sums_fishing_hours_per_cell_across_files_and_chunks(tmp_path):
    a = write_day(tmp_path, "2024-01-01", [(-18.0, 178.0, 5.0, 2.0), (-18.0, 178.0, 3.0, 1.5), (10.0, -20.0, 4.0, 4.0)])
    b = write_day(tmp_path, "2024-01-02", [(-18.0, 178.0, 1.0, 0.5)])
    cells, st_ = bc.aggregate_csvs([a, b], chunksize=2)
    got = {(int(r.ilat), int(r.ilon)): (r.fishing_hours, r.hours) for r in cells.itertuples()}
    assert got[(-180, 1780)] == pytest.approx((4.0, 9.0))  # fishing_hours 2+1.5+0.5; hours is only reported
    assert got[(100, -200)] == pytest.approx((4.0, 4.0))
    assert len(cells) == 2 and st_["rows_read"] == 4 and st_["rows_used"] == 4
    assert st_["dates"] == ["2024-01-01", "2024-01-02"]


def test_mmsi_is_never_read_or_kept(tmp_path):
    a = write_day(tmp_path, "2024-01-01", [(1.0, 2.0, 1.0, 1.0)])
    cells, _ = bc.aggregate_csvs([a])
    assert "mmsi" not in cells.columns and "mmsi" not in bc.USECOLS


def test_bad_rows_are_dropped_and_counted(tmp_path):
    p = tmp_path / "mmsi-daily-csvs-10-v3-2024-03-01.csv"
    p.write_text(HEADER + "2024-03-01,1.0,2.0,1,1.0,1.0\n"
                 "2024-03-01,1.0,2.0,1,1.0,nan\n"
                 "2024-03-01,1.0,2.0,1,1.0,-3.0\n"
                 "2024-03-01,95.0,2.0,1,1.0,1.0\n"
                 "2024-03-02,3.0,4.0,1,1.0,1.0\n", encoding="utf-8")
    cells, s = bc.aggregate_csvs([p])
    assert s["rows_nan_fishing_hours"] == 1 and s["rows_negative_fishing_hours"] == 1 and s["rows_bad_coordinates"] == 1
    assert s["rows_date_differs_from_filename"] == 1
    assert cells["fishing_hours"].sum() == pytest.approx(2.0)
    problems, _ = bc.validate_inputs([p], s, 2024, partial=True)
    assert any("date differs" in x for x in problems)


def test_validate_day_count(tmp_path):
    files = [write_day(tmp_path, f"2024-01-{d:02d}", [(1.0, 1.0, 1.0, 1.0)]) for d in range(1, 4)]
    _, s = bc.aggregate_csvs(files)
    problems, _ = bc.validate_inputs(files, s, 2024, partial=False)
    assert any("3 day files, expected 366" in x for x in problems)
    assert not bc.validate_inputs(files, s, 2024, partial=True)[0]
    assert bc.expected_days(2024) == 366 and bc.expected_days(2023) == 365


def test_cell_corner_and_centre():
    lat, lon = bc.cell_centre(np.array([-740, 899, -900]), np.array([-1295, 1799, -1800]))
    assert lat.tolist() == [-73.95, 89.95, -89.95] and lon.tolist() == [-129.45, 179.95, -179.95]
    lat, lon = bc.cell_corner(np.array([-740]), np.array([-1295]))
    assert lat.tolist() == [-74.0] and lon.tolist() == [-129.5]


def test_grid_anchor_and_gear():
    import pandas as pd
    cells = pd.DataFrame({"ilat": [-180, 0], "ilon": [1780, 0], "fishing_hours": [4.0, 0.0], "hours": [9.0, 1.0]})
    corner = bc.build_grid(cells, "corner")
    centre = bc.build_grid(cells, "centre")
    assert len(corner) == 1  # the zero-fishing cell is not mapped
    assert (corner["lat"].iloc[0], corner["lon"].iloc[0]) == pytest.approx((-18.0, 178.0))
    assert (centre["lat"].iloc[0], centre["lon"].iloc[0]) == pytest.approx((-17.95, 178.05))
    assert set(corner["top_gear"]) == {"unknown"} and list(corner.columns) == ["lat", "lon", "hours", "top_gear"]


def test_eez_assignment_first_piece_wins_and_outside_is_minus_one():
    geoms = [box(0, 0, 10, 10), box(5, 5, 15, 15), box(100, 0, 110, 10)]
    lat = [1.0, 7.0, 12.0, 5.0, 50.0]
    lon = [1.0, 7.0, 12.0, 105.0, 50.0]
    idx, multi = bc.assign_cells_to_pieces(lat, lon, geoms)
    assert idx.tolist() == [0, 0, 1, 2, -1]  # (7,7) is in pieces 0 and 1: the first wins
    assert multi == 1


def test_eez_totals_per_sovereign_and_high_seas_excluded():
    import pandas as pd
    cells = pd.DataFrame({"fishing_hours": [10.0, 5.0, 7.0, 100.0]})
    piece_idx = np.array([0, 1, 2, -1])
    per_eez, hours = bc.eez_totals(cells, piece_idx, [11, 12, 13], ["AAA", "AAA", "BBB"], ["a1", "a2", "b"], {11: 100.0, 12: 50.0, 13: 10.0})
    assert hours == {"AAA": 15.0, "BBB": 7.0}  # the 100 h cell outside any EEZ is not in a country
    assert per_eez[11]["by_gear"] == {"unknown": 10.0} and per_eez[13]["eez_km2"] == 10.0


def test_dry_run_writes_nothing(tmp_path, monkeypatch, capsys):
    for d in range(1, 4):
        write_day(tmp_path, f"2024-01-{d:02d}", [(1.0, 1.0, 1.0, 1.0)])
    sq = [box(0, 0, 5, 5)]
    monkeypatch.setattr(bc, "load_eez_polygons", lambda: (sq, np.array([1]), np.array(["AAA"], dtype=object), np.array(["a"], dtype=object)))
    import pandas as pd
    monkeypatch.setattr(bc.bp, "eez_list", lambda: pd.DataFrame({"eez_id": [1], "eez": ["a"], "iso3": ["AAA"], "km2": [1000.0]}))
    monkeypatch.setattr(bc.pr, "country_pressure", lambda h, a, y: {"thresholds_per_1000km2": [0, 0], "countries": {
        "AAA": {"fishing_hours": 3.0, "fishing_hours_per_1000km2": 3.0, "pressure_level": "low", "pressure_year": y}}})
    monkeypatch.setattr(bc.pr, "PRESSURE_DIR", tmp_path / "out")
    monkeypatch.setattr(bc.pr, "PRESSURE_PATH", tmp_path / "out" / "gfw_pressure.json")
    rc = bc.main(["--dir", str(tmp_path), "--dry-run"])
    assert rc == 0 and not (tmp_path / "out").exists()
    assert "Nothing written" in capsys.readouterr().out


@settings(max_examples=150, deadline=None)
@given(files=st.lists(st.lists(st.tuples(st.integers(-900, 899), st.integers(-1800, 1799),
                                         st.floats(0, 50, allow_nan=False).map(lambda x: round(x, 3))),
                               max_size=15), min_size=1, max_size=3),
       chunk=st.integers(1, 8))
def test_property_total_preserved_and_centres_in_range(files, chunk):
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        paths, total, seen = [], 0.0, set()
        for i, rows in enumerate(files, 1):
            paths.append(write_day(folder, f"2024-02-{i:02d}", [(a / 10, o / 10, f + 1.0, f) for a, o, f in rows]))
            total += sum(f for _, _, f in rows)
            seen |= {(a, o) for a, o, _ in rows}
        cells, s = bc.aggregate_csvs(paths, chunksize=chunk)
    assert math.isclose(float(cells["fishing_hours"].sum()), total, rel_tol=1e-9, abs_tol=1e-9)  # no hours lost or invented
    assert len(cells) == len(seen) and not cells.duplicated(["ilat", "ilon"]).any()
    assert s["rows_used"] == s["rows_read"] == sum(len(r) for r in files)
    lat, lon = bc.cell_centre(cells["ilat"].to_numpy(), cells["ilon"].to_numpy())
    clat, clon = bc.cell_corner(cells["ilat"].to_numpy(), cells["ilon"].to_numpy())
    assert ((lat >= -90) & (lat <= 90)).all() and ((lon >= -180) & (lon <= 180)).all()
    assert np.allclose(lat - clat, 0.05) and np.allclose(lon - clon, 0.05)
