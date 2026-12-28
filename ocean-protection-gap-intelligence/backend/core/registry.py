"""Dataset registry: which datasets exist, when each is released, how to load it.

This is the one place to touch when a new dataset arrives (KBA data, an ISRA
loader, GFW ...): write the loader in loaders.py and add one line to REGISTRY.
scripts/build_data.py reads this list to build the weekly snapshots and the
ground-truth counts.

`week` is the portal release week (cumulative: week N includes every dataset
whose week is <= N). `None` means a supplementary dataset that is not part of
the weekly releases (MPAtlas).
`graded` datasets are counted in ground_truth.json totals and sources.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from backend.core import loaders
from backend.core.schema import Dataset


@dataclass(frozen=True)
class DatasetSpec:
    id: str
    loader: Callable
    week: int | None
    graded: bool
    inputs: Callable[[], list]


def _wdpa_inputs() -> list[Path]:
    return [loaders.find_wdpa_gdb()]


def _ebsa_inputs() -> list[Path]:
    return list(loaders._ebsa_regional_sources(loaders.RAW_DIR))


def _imma_inputs() -> list[Path]:
    return [loaders.RAW_DIR / "IMMA" / "iucn-imma.geojson"]


def _kba_inputs() -> list[Path]:
    kba = loaders.RAW_DIR / "KBA"
    return sorted(p for p in kba.rglob("*") if p.is_file())[:20] if kba.exists() else []


def _mpatlas_inputs() -> list[Path]:
    return [loaders.find_mpatlas_gdb()]


# Portal schedule: WDPA wk1 (4 Nov), EBSA wk2 (7 Nov), IMMA wk3 (14 Nov),
# KBA wk4 (21 Nov), ISRA wk5 (28 Nov), GFW wk6 (5 Dec, plus an updated WDPA).
# ISRA and GFW have no loader yet, so they are not registered.
REGISTRY: tuple[DatasetSpec, ...] = (
    DatasetSpec(Dataset.WDPA, loaders.load_wdpa, 1, True, _wdpa_inputs),
    DatasetSpec(Dataset.EBSA, loaders.load_ebsa, 2, True, _ebsa_inputs),
    DatasetSpec(Dataset.IMMA, loaders.load_imma, 3, True, _imma_inputs),
    DatasetSpec(Dataset.KBA, loaders.load_kba, 4, True, _kba_inputs),
    DatasetSpec(Dataset.MPATLAS, loaders.load_mpatlas, None, False, _mpatlas_inputs),
)