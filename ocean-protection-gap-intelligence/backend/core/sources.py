"""Dataset registry: find the newest release of every source in data/raw/.

WWF re-releases datasets (a new WDPA month, a new KBA drop, a new EEZ
version...). Nothing in the pipeline hard-codes a file name; each source is
found by pattern, and when several versions sit side by side the newest wins:

    1. a date in the file/folder name (Nov2026, 2026_March_01, 20241010,
       2026-09-14), else
    2. the file's modification time.

Each source also declares the columns the loaders rely on, so a renamed or
dropped column fails loudly with a clear message instead of producing empty
fields. `fingerprint()` identifies a version (path + size + mtime), which the
refresh script uses to rebuild only what changed and to invalidate caches.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

RAW_DIR = Path("data/raw")

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


class SourceMissing(FileNotFoundError):
    pass


class SchemaChanged(ValueError):
    """A new release dropped or renamed a column the loaders need."""


def release_date(name: str) -> date | None:
    """Best-effort release date from a file/folder name, or None."""
    s = name.lower()
    m = re.search(r"(20\d\d)(\d\d)(\d\d)", s)  # 20241010
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", s)  # 2026-09-14
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"(20\d\d)[_ -]([a-z]{3})[a-z]*[_ -]?(\d\d)?", s)  # 2026_March_01
    if m and m[2] in MONTHS:
        return date(int(m[1]), MONTHS[m[2]], int(m[3] or 1))
    m = re.search(r"([a-z]{3})[a-z]*[_ -]?(20\d\d)", s)  # Nov2026
    if m and m[1] in MONTHS:
        return date(int(m[2]), MONTHS[m[1]], 1)
    return None


def _newest(paths: list[Path]) -> Path:
    def key(p: Path):
        d = release_date(p.name) or release_date(p.parent.name)
        return (d or date.min, p.stat().st_mtime)
    return max(paths, key=key)


@dataclass(frozen=True)
class Source:
    key: str                 # e.g. "wdpa"
    label: str               # shown in the UI / manifest
    folder: str              # under data/raw/
    patterns: tuple[str, ...]  # glob patterns, searched recursively
    required_fields: tuple[str, ...] = ()
    optional: bool = False   # pending datasets (ISRA, fishing) may be absent
    is_dir: bool = False     # e.g. .gdb folders
    # A *set* of files that together form the dataset (EBSA: one shapefile per
    # CBD workshop region). The version is the whole folder, not one file.
    multi: bool = False
    layer_hint: str | None = None  # gdb layer containing the fields to check
    extra_check: Callable[[Path], None] | None = field(default=None, compare=False)

    def candidates(self, raw_dir: Path = RAW_DIR) -> list[Path]:
        base = raw_dir / self.folder
        if not base.exists():
            return []
        found = []
        for pattern in self.patterns:
            for p in base.rglob(pattern):
                if p.is_dir() == self.is_dir:
                    found.append(p)
        return sorted(set(found))

    def latest(self, raw_dir: Path = RAW_DIR) -> Path:
        """Newest version; for a multi-file set, the folder holding the set."""
        found = self.candidates(raw_dir)
        if not found:
            raise SourceMissing(
                f"{self.label}: nothing matching {list(self.patterns)} under {raw_dir / self.folder}"
            )
        return raw_dir / self.folder if self.multi else _newest(found)

    def available(self, raw_dir: Path = RAW_DIR) -> bool:
        return bool(self.candidates(raw_dir))


def _fields_of(path: Path, layer: str | None = None) -> list[str]:
    import pyogrio

    if layer is None and path.suffix.lower() == ".gdb":
        names = [n for n, _ in pyogrio.list_layers(str(path))]
        layer = next((n for n in names if "_poly_" in n), names[0])
    elif layer is not None and path.suffix.lower() == ".gdb":
        names = [n for n, _ in pyogrio.list_layers(str(path))]
        layer = next((n for n in names if layer in n), names[0])
    return list(pyogrio.read_info(str(path), layer=layer)["fields"])


def check_schema(source: Source, path: Path) -> None:
    """Raise SchemaChanged if a field the loaders need is missing."""
    if not source.required_fields:
        return
    fields = _fields_of(path, source.layer_hint)
    missing = [f for f in source.required_fields if f not in fields]
    if missing:
        raise SchemaChanged(
            f"{source.label} ({path.name}) no longer has field(s) {missing}. "
            f"Available: {fields}. Update the loader's column mapping "
            f"(backend/core/loaders.py) for this release."
        )


def fingerprint(path: Path) -> dict:
    """Identifies one version of a source. For folders (gdb, EBSA set),
    covers every file inside."""
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    if path.suffix.lower() == ".shp":  # a shapefile is several sibling files
        files = sorted(p for p in path.parent.glob(path.stem + ".*") if p.is_file())
    released = release_date(path.name) or release_date(path.parent.name)
    return {
        "path": str(path).replace("\\", "/"),
        "release_date": released.isoformat() if released else None,
        "bytes": sum(p.stat().st_size for p in files),
        "mtime": max((p.stat().st_mtime for p in files), default=0.0),
        "files": len(files),
    }


WDPA_FIELDS = (
    "SITE_ID", "SITE_PID", "SITE_TYPE", "NAME", "ISO3", "STATUS", "STATUS_YR", "DESIG",
    "DESIG_TYPE", "IUCN_CAT", "REALM", "GOV_TYPE", "OWN_TYPE", "MANG_AUTH",
    "NO_TAKE", "OECM_ASMT", "REP_AREA", "GIS_AREA",
)

SOURCES: dict[str, Source] = {s.key: s for s in (
    Source("wdpa", "WDPA / WD-OECM (marine)", "WPDA", ("*.gdb",), WDPA_FIELDS, is_dir=True),
    Source("kba", "Key Biodiversity Areas", "KBA", ("*_POL.shp", "*poly*.shp", "*polygon*.shp")),
    Source("kba_species", "KBA trigger species", "KBA", ("*Trigger_Species*.xlsx",), optional=True),
    Source("imma", "Important Marine Mammal Areas", "IMMA", ("*imma*.geojson", "*imma*.gpkg"),
           ("Ident Code", "Title", "Jurisdiction Code", "Area Sqkm")),
    Source("ebsa", "EBSAs (CBD workshops)", "EBSA", ("*.shp",), multi=True),
    Source("eez", "EEZ x IHO sea areas (Marine Regions)", "EEZ", ("Intersect_EEZ_IHO_*.shp",),
           ("IHO_Sea", "EEZ", "ISO_TER1", "ISO_TER2", "ISO_SOV1", "AREA_KM2")),
    Source("m49", "UN M49 country groupings", "M49", ("m49*.csv",), optional=True),
    # Pending datasets (expected from WWF). The agents report them as "not
    # assessed" until files appear here; drop them in and run refresh_pipeline.
    Source("isra", "Important Shark and Ray Areas (ISRA)", "ISRA",
           ("*.shp", "*.geojson", "*.gpkg"), optional=True),
    Source("fishing", "Fishing activity (e.g. Global Fishing Watch)", "GFW",
           ("*.shp", "*.geojson", "*.gpkg", "*.csv", "*.parquet", "*.tif"), optional=True),
)}


def eez_shapefile(raw_dir: Path = RAW_DIR) -> Path:
    """The newest EEZ x IHO shapefile - used by stats, regions and the map."""
    return SOURCES["eez"].latest(raw_dir)
