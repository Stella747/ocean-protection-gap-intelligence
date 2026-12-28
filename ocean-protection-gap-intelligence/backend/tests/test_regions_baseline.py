"""Baseline of the legacy GET /regions responses (spec regions-coverage, task 1.1).

Validates: Requirement 7.1 of spec regions-coverage.

The digests in fixtures/regions_baseline.json were recorded BEFORE the bbox and zoom
parameters were added. Each digest is a SHA-256 of the `features` and `matched` of the
response (sorted keys); the members added later (`in_view`, `visible`, ...) are additive
and are not part of it. A Legacy_Request (no `bbox`, no `zoom`) must keep returning the
same features in the same order with the same properties and `matched`.

The route function is called directly, with every parameter given, because the
parameters' defaults are FastAPI `Query` objects. Skips when the snapshots are absent.

Re-recorded 30 Nov: the 23 Nov digests could not be reproduced on any machine but the
recorder's, not even with the 23 Nov code (f7d13b8): that code and today's give identical
responses on the same data, so nothing regressed; the recorded digests belonged to a
different data build or library versions. Since then the fixture stores a fingerprint of
the snapshots it was recorded on (`_meta`); against other snapshots the test skips with a
clear reason instead of failing, and coordinates are rounded to 6 decimals (~0.1 m) before
hashing, so float formatting differences between geometry library versions do not count.
2 Dec: the 30 Nov digests were recorded with shapely 2.0.6 (GEOS 3.11); the live image installs 2.2.0
(GEOS 3.14), and the route simplifies shapes with GEOS, so outlines differ slightly between the two
on identical data (checked: the old baseline passes on 2.0.6, fails on 2.2.0). Now `shapely` is pinned
in backend/requirements.txt, the library versions are recorded here too, and the test is in two parts:
ids, order, properties and counts are compared on any machine; the geometry digest only when shapely and
GEOS match the recording (otherwise that part skips with the reason).
Re-record (only after checking the change is intended):
    python backend/tests/test_regions_baseline.py --record
"""
from __future__ import annotations

import hashlib
import inspect
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if __name__ == "__main__":  # run as a script (--record): make `backend` importable
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from backend.api.routes import regions as route  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "regions_baseline.json"
SNAPSHOTS = {week: ROOT / "data" / "processed" / "releases" / f"week{week}.parquet" for week in (1, 3)}
COORD_DECIMALS = 6
META = "_meta"

# name -> parameters of the call (week and limit are always given)
QUERIES = {
    "w3_limit300": {"week": 3, "limit": 300},
    "w3_wdpa_limit300": {"week": 3, "limit": 300, "datasets": "WDPA"},
    "w3_wdpa_ebsa_limit1000": {"week": 3, "limit": 1000, "datasets": "WDPA,EBSA"},
    "w3_fra_limit300": {"week": 3, "limit": 300, "iso3": "FRA"},
    "w3_important_limit300": {"week": 3, "limit": 300, "category": "important_area"},
    "w3_reef_limit50": {"week": 3, "limit": 50, "q": "reef"},
    "w1_limit300": {"week": 1, "limit": 300},
    "w3_dataset_imma_limit100": {"week": 3, "limit": 100, "dataset": "IMMA"},
}


def call(**given) -> dict:
    """Call the route with every parameter explicit (None unless given)."""
    names = inspect.signature(route.get_regions).parameters
    kwargs = {name: given.get(name) for name in names}
    return route.get_regions(**kwargs)


def _rounded(value):
    """Coordinates (any nested list of floats) rounded, so library float formatting does not matter."""
    if isinstance(value, float):
        return round(value, COORD_DECIMALS)
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    return value


def _normalised(features: list) -> list:
    out = []
    for f in features:
        geom = f.get("geometry")
        if isinstance(geom, dict) and "coordinates" in geom:
            geom = {**geom, "coordinates": _rounded(geom["coordinates"])}
        out.append({**f, "geometry": geom})
    return out


def digest(result: dict) -> str:
    body = json.dumps({"features": _normalised(result["features"]), "matched": result["matched"]},
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def props_digest(result: dict) -> str:
    """Hash of everything except the geometry: region ids, their order, the properties and `matched`.
    It does not depend on the geometry library, so it can be compared on any machine."""
    body = json.dumps({"features": [{k: v for k, v in f.items() if k != "geometry"} for f in result["features"]],
                       "matched": result["matched"]}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def snapshot_fingerprints() -> dict:
    """SHA-256 of the snapshot files the baseline depends on (None when absent)."""
    out = {}
    for week, path in SNAPSHOTS.items():
        if not path.is_file():
            out[f"week{week}"] = None
            continue
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        out[f"week{week}"] = h.hexdigest()
    return out


def _versions() -> dict:
    import importlib.metadata as md

    import shapely

    out = {p: md.version(p) for p in ("shapely", "geopandas", "pyarrow", "pandas", "numpy")}
    out["geos"] = ".".join(str(n) for n in shapely.geos_version)  # the engine that simplifies the shapes
    return out


def record() -> dict:
    """The fixture: one entry per query plus `_meta` (what it was recorded against)."""
    out = {}
    for name, params in QUERIES.items():
        result = call(**params)
        out[name] = {"params": params, "digest": digest(result), "props_digest": props_digest(result),
                     "matched": result["matched"], "returned": len(result["features"])}
    out[META] = {"recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "snapshots_sha256": snapshot_fingerprints(), "versions": _versions(),
                 "digest": f"sha256 of features (coordinates rounded to {COORD_DECIMALS} decimals) and matched"}
    return out


needs_snapshots = pytest.mark.skipif(
    not (ROOT / "data" / "processed" / "releases" / "week3.parquet").is_file()
    or not (ROOT / "data" / "processed" / "releases" / "week1.parquet").is_file(),
    reason="release snapshots not present (not in git)",
)


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def test_fixture_lists_every_query():
    baseline = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert set(baseline) - {META} == set(QUERIES)
    assert all(len(v["digest"]) == 64 and len(v["props_digest"]) == 64 and v["returned"] >= 1
               for k, v in baseline.items() if k != META)
    meta = baseline[META]
    assert set(meta["snapshots_sha256"]) == {"week1", "week3"} and all(meta["snapshots_sha256"].values())
    assert meta["versions"].get("shapely") and meta["versions"].get("geos"), "the shapes' library versions are recorded"


@pytest.fixture(scope="module")
def same_snapshots():
    """Skip (with the reason) when the local snapshots are not the ones the baseline was recorded on."""
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))[META]["snapshots_sha256"]
    local = snapshot_fingerprints()
    different = [w for w in recorded if local.get(w) != recorded[w]]
    if different:
        pytest.skip(f"local {', '.join(different)} snapshot differs from the one the baseline was recorded on "
                    f"({FIXTURE.name} _meta); a different data build is not a regression. Re-record with "
                    "'python backend/tests/test_regions_baseline.py --record' if the new build is the reference.")


@pytest.fixture(scope="module")
def same_geometry_libraries():
    """Skip the geometry comparison when shapely or GEOS differ from the recorded run.

    The route simplifies the shapes with GEOS at request time and the algorithm changes between GEOS
    releases, so outlines move slightly (checked 2 Dec: the baseline recorded with shapely 2.0.6 and
    GEOS 3.11 passes there and fails with shapely 2.2.0 and GEOS 3.14, on identical data). That is
    not a regression in the route, so only the library-independent part is compared in that case.
    """
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))[META]["versions"]
    local = _versions()
    different = [f"{k} {recorded.get(k)} -> {local.get(k)}" for k in ("shapely", "geos") if recorded.get(k) != local.get(k)]
    if different:
        pytest.skip("geometry libraries differ from the recorded run (" + ", ".join(different) + "): outlines can differ slightly. "
                    "Ids, order, properties and counts are still checked. Re-record with "
                    "'python backend/tests/test_regions_baseline.py --record' after changing the pinned shapely on purpose.")


@needs_snapshots
@pytest.mark.parametrize("name", list(QUERIES))
def test_legacy_request_is_unchanged(name, same_snapshots):
    """Which regions come back, in which order, with which properties: independent of the geometry library."""
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))[name]
    result = call(**QUERIES[name])
    assert result["matched"] == expected["matched"]
    assert len(result["features"]) == expected["returned"]
    assert props_digest(result) == expected["props_digest"], f"/regions legacy ids, order or properties changed for {name}"


@needs_snapshots
@pytest.mark.parametrize("name", list(QUERIES))
def test_legacy_geometry_is_unchanged(name, same_snapshots, same_geometry_libraries):
    """The shapes themselves (simplified, coordinates rounded). Needs the same shapely and GEOS as the recording."""
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))[name]
    result = call(**QUERIES[name])
    assert digest(result) == expected["digest"], f"/regions legacy geometry changed for {name}"


def test_rounding_ignores_float_formatting_only():
    a = {"features": [{"type": "Feature", "properties": {"name": "x"},
                       "geometry": {"type": "Point", "coordinates": [1.00000000001, 2.0]}}], "matched": 1}
    b = {"features": [{"type": "Feature", "properties": {"name": "x"},
                       "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}}], "matched": 1}
    moved = {"features": [{**b["features"][0], "geometry": {"type": "Point", "coordinates": [1.00001, 2.0]}}], "matched": 1}
    renamed = {"features": [{**b["features"][0], "properties": {"name": "y"}}], "matched": 1}
    assert digest(a) == digest(b)
    assert digest(moved) != digest(b) and digest(renamed) != digest(b)


if __name__ == "__main__":
    if "--record" not in sys.argv:
        raise SystemExit("usage: python backend/tests/test_regions_baseline.py --record")
    import os

    os.chdir(ROOT)
    FIXTURE.write_text(json.dumps(record(), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {FIXTURE}")
