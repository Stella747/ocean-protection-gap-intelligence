"""Refresh the whole data pipeline after WWF releases updated datasets.

    python scripts/refresh_pipeline.py              # rebuild what changed
    python scripts/refresh_pipeline.py --dry-run    # only show the plan
    python scripts/refresh_pipeline.py --force      # rebuild everything

Steps:
 1. Unpack new zips dropped into data/raw/ (WDPA, KBA, IMMA, EBSA, EEZ, and the
    pending ISRA / fishing datasets) into a versioned folder per release.
    Zips already unpacked - including by hand before this script existed -
    are recognised and skipped.
 2. Find the newest version of every source (backend/core/sources.py) and
    check the columns the loaders rely on, so a renamed field stops the run
    with a clear message before anything is overwritten.
 3. Compare with the previous run (data/processed/refresh_manifest.json) and
    run only the build steps whose inputs changed (or whose outputs are
    missing), in dependency order. Caches tied to old inputs are invalidated
    by the steps.
 4. Write the refresh manifest: dataset versions, record counts, and what
    changed. It is a separate file: data/processed/manifest.json belongs to
    scripts/build_data.py (read by /sources, /releases and build_stats.py).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.sources import SOURCES, SchemaChanged, SourceMissing, check_schema, fingerprint, release_date  # noqa: E402

RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
MANIFEST = PROCESSED / "refresh_manifest.json"

# Which data/raw/<folder> a dropped zip belongs to (first match wins).
ZIP_TARGETS = [
    (r"wdpa|wdoecm", "WPDA"),
    (r"kba", "KBA"),
    (r"imma", "IMMA"),
    (r"ebsa", "EBSA"),
    (r"eez", "EEZ"),
    (r"isra|shark", "ISRA"),
    (r"gfw|fishing", "GFW"),
]

# Build steps: (name, command, sources it reads, outputs it writes, steps it needs).
STEPS = [
    ("data", ["scripts/build_data.py"], ["wdpa", "kba", "imma", "ebsa", "eez"],
     ["data/processed/releases/week1.parquet", "data/processed/ground_truth.json"], []),
    ("display", ["scripts/build_display.py"], [],
     ["data/processed/display"], ["data"]),
    ("eez_map", ["scripts/build_eez.py", "--retag"], ["eez"],
     ["frontend/data/eez.geojson"], []),
    ("geo_regions", ["scripts/build_geo_regions.py"], ["eez", "m49"],
     ["data/processed/geo_regions/catalog.json"], ["display"]),
    ("country_stats", ["scripts/build_country_stats.py"], ["eez"],
     ["data/processed/country_protection.json"], ["data"]),
    # Team pipeline: EEZ layers (eez.parquet, used by build_gaps for iso3), then
    # gap shapes per week (gaps/week{N}.parquet + well_protected_week{N}.parquet).
    ("eez_layers", ["scripts/build_eez_layers.py"], ["eez"],
     ["data/processed/eez.parquet"], []),
    ("gaps", ["scripts/build_gaps.py"], [],
     ["data/processed/gaps/manifest.json"], ["data", "eez_layers"]),
    # Agents' precomputed inputs (species summary, overlaps, points, protected areas).
    ("agent_data", ["scripts/build_agent_data.py"], ["kba_species"],
     ["data/processed/agents/kba_species.parquet"], ["display"]),
]


def log(msg: str) -> None:
    print(msg, flush=True)


# --- 1. unpack new zips ------------------------------------------------------

def _zip_marker(target: Path) -> Path:
    return target / ".extracted_from.json"


def unpack_new_zips(dry_run: bool) -> list[str]:
    done = []
    for zp in sorted(RAW.glob("*.zip")):
        folder = next((f for pat, f in ZIP_TARGETS if re.search(pat, zp.stem, re.I)), None)
        if folder is None:
            log(f"  skip {zp.name}: not a dataset the pipeline uses")
            continue
        stamp = {"zip": zp.name, "bytes": zp.stat().st_size, "mtime": zp.stat().st_mtime}
        target = RAW / folder / zp.stem
        marker = _zip_marker(target)
        if marker.exists():
            seen = json.loads(marker.read_text(encoding="utf-8"))
            if all(seen.get(k) == v for k, v in stamp.items()):  # ignore extra keys like "adopted"
                continue
        # Unpacked by hand earlier (before this script): same release already
        # present in the folder, so adopt it instead of unpacking 100s of MB again.
        if not marker.exists() and _already_unpacked(folder, zp):
            if not dry_run:
                target.mkdir(parents=True, exist_ok=True)
                marker.write_text(json.dumps({**stamp, "adopted": True}), encoding="utf-8")
            continue
        log(f"  unpack {zp.name} -> data/raw/{folder}/{zp.stem}/" + (" (dry run)" if dry_run else ""))
        if not dry_run:
            with zipfile.ZipFile(zp) as zf:
                zf.extractall(target)
            for inner in target.rglob("*.zip"):  # e.g. EBSA regional zips inside
                with zipfile.ZipFile(inner) as zf:
                    zf.extractall(inner.with_suffix(""))
            marker.write_text(json.dumps(stamp), encoding="utf-8")
        done.append(zp.name)
    return done


def _already_unpacked(folder: str, zp: Path) -> bool:
    """Was this zip already unpacked (by hand) into data/raw/<folder>?

    Compares contents, not timestamps: unpacked files keep the archive's
    internal dates (e.g. March 2026 for KBA), which are older than the
    downloaded zip, so a timestamp check wrongly says "not unpacked".
    The zip's data files (largest first) must exist under the folder with the
    same name and size. Nested zips (EBSA regions) count via their unpacked
    contents.
    """
    base = RAW / folder
    if not base.exists():
        return False
    on_disk: dict[str, set[int]] = {}
    for p in base.rglob("*"):
        if p.is_file():
            on_disk.setdefault(p.name.lower(), set()).add(p.stat().st_size)
    with zipfile.ZipFile(zp) as zf:
        entries = [i for i in zf.infolist() if not i.is_dir() and i.file_size > 0]
        data_entries = [i for i in entries if not i.filename.lower().endswith(".zip")]
        nested = [i for i in entries if i.filename.lower().endswith(".zip")]
        if not data_entries and nested:  # e.g. EBSA_Workshop.zip = zips of regions
            return all(any(n.lower().startswith(Path(i.filename).stem.lower()) for n in on_disk)
                       for i in nested)
    def present(i) -> bool:
        return i.file_size in on_disk.get(Path(i.filename).name.lower(), set())

    # Preferred test: the file(s) the pipeline actually loads from this zip
    # (e.g. iucn-imma.geojson out of a zip that also has .kml/.gpkg/.csv
    # copies, of which only the geojson was unpacked).
    patterns = [pat for s in SOURCES.values() if s.folder == folder for pat in s.patterns]
    used = [i for i in data_entries if any(fnmatch.fnmatch(Path(i.filename).name.lower(), p.lower())
                                           for p in patterns)]
    if used:
        # any(): a source's patterns can match alternative formats of the same
        # data (iucn-imma.geojson and .gpkg); the loader needs only one.
        return any(present(i) for i in used)
    largest = sorted(data_entries, key=lambda i: i.file_size, reverse=True)[:5]
    return bool(largest) and all(present(i) for i in largest)


# --- 2. discover + validate ---------------------------------------------------

def discover() -> tuple[dict, list[str]]:
    found, problems = {}, []
    for key, src in SOURCES.items():
        try:
            path = src.latest(RAW)
        except SourceMissing as exc:
            if not src.optional:
                problems.append(str(exc))
            found[key] = None
            continue
        try:
            check_schema(src, path)
        except SchemaChanged as exc:
            problems.append(str(exc))
        others = [] if src.multi else [
            str(p.relative_to(ROOT)).replace("\\", "/") for p in src.candidates(RAW) if p != path]
        found[key] = {**fingerprint(path), "path": str(path.relative_to(ROOT)).replace("\\", "/"),
                      "label": src.label, "older_versions_present": others}
        if src.multi:
            found[key]["set_size"] = len(src.candidates(RAW))
    return found, problems


# --- 3. plan + run ------------------------------------------------------------

def _changed(key: str, now: dict, before: dict) -> bool:
    a, b = now.get(key), before.get(key)
    if a is None or b is None:
        return a != b
    return (a["path"], a["bytes"], a["mtime"]) != (b["path"], b["bytes"], b["mtime"])


def plan(now: dict, before: dict, force: bool) -> list[tuple[str, str]]:
    to_run: dict[str, str] = {}
    for name, _cmd, inputs, outputs, needs in STEPS:
        reason = None
        if force:
            reason = "--force"
        elif any(_changed(k, now, before) for k in inputs):
            reason = "new version of " + ", ".join(k for k in inputs if _changed(k, now, before))
        elif any(not (ROOT / o).exists() for o in outputs):
            reason = "output missing"
        elif any(n in to_run for n in needs):
            reason = "depends on " + ", ".join(n for n in needs if n in to_run)
        if reason:
            to_run[name] = reason
    return [(n, to_run[n]) for n, *_ in STEPS if n in to_run]


def run_step(name: str) -> None:
    cmd = next(c for n, c, *_ in STEPS if n == name)
    t0 = time.perf_counter()
    log(f"\n=== {name}: {' '.join(cmd)}")
    subprocess.run([sys.executable, "-u", "-W", "ignore", *cmd], cwd=ROOT, check=True)
    log(f"=== {name} done in {time.perf_counter() - t0:.0f}s")


# --- 4. manifest ---------------------------------------------------------------

def record_counts() -> dict:
    gt = PROCESSED / "ground_truth.json"
    if not gt.exists():
        return {}
    data = json.loads(gt.read_text(encoding="utf-8"))
    return {k: v.get("record_count") for k, v in data.get("sources", {}).items()} | {
        "total": data.get("totals", {}).get("record_count")}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="show what would run, change nothing")
    ap.add_argument("--force", action="store_true", help="rebuild every step")
    ap.add_argument("--adopt", action="store_true",
                    help="record the current raw data + processed outputs as the baseline without "
                         "rebuilding (first run, when the outputs are known to be up to date)")
    args = ap.parse_args()

    before = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    log("1. Unpacking new dataset zips in data/raw/")
    unpacked = unpack_new_zips(args.dry_run)
    log(f"   {len(unpacked)} new" if unpacked else "   nothing new")

    log("2. Finding the newest version of each source")
    now, problems = discover()
    for key, info in now.items():
        if info is None:
            log(f"   {key:13s} not present" + (" (pending - agents report it as 'not assessed')"
                                               if SOURCES[key].optional else ""))
        else:
            flag = " <- CHANGED" if _changed(key, now, before.get("sources", {})) else ""
            log(f"   {key:13s} {info['path']}  [{info['release_date'] or 'undated'}]{flag}")
            for old in info["older_versions_present"]:
                log(f"   {'':13s} (older, ignored: {old})")
    if problems:
        log("\nStopping - fix these first (nothing was rebuilt):")
        for p in problems:
            log(f" - {p}")
        sys.exit(2)

    steps = plan(now, before.get("sources", {}), args.force)
    if args.adopt:
        missing = [o for *_, outs, _n in STEPS for o in outs if not (ROOT / o).exists()]
        if missing:
            log(f"\nCan't adopt: outputs missing {missing} - run without --adopt to build them.")
            sys.exit(2)
        log("3. Adopting current outputs as the baseline (no rebuild)")
        steps = []
    log("3. Build plan" + (" (dry run)" if args.dry_run else ""))
    for name, reason in steps or [("-", "everything is up to date")]:
        log(f"   {name:14s} {reason}")
    if args.dry_run:
        return

    t0 = time.perf_counter()
    for name, _ in steps:
        run_step(name)

    counts = record_counts()
    old_counts = before.get("record_counts", {})
    manifest = {
        "refreshed_at": datetime.now(timezone.utc).isoformat(),
        "sources": now,
        "record_counts": counts,
        "changes_since_previous": {
            k: {"before": old_counts.get(k), "after": v} for k, v in counts.items() if old_counts.get(k) != v
        },
        "steps_run": [n for n, _ in steps],
    }
    PROCESSED.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    log(f"\n4. Wrote {MANIFEST.relative_to(ROOT)} ({time.perf_counter() - t0:.0f}s of building)")
    for k, ch in manifest["changes_since_previous"].items():
        log(f"   {k}: {ch['before']} -> {ch['after']}")


if __name__ == "__main__":
    main()
