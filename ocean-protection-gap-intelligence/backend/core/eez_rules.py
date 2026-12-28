"""Which Marine Regions EEZ pieces belong to a single country.

One rule, used everywhere EEZ pieces are attributed to a country: the
country stats, the geographic regions and the map's EEZ layer.

Marine Regions gives each piece up to three territories (ISO_TER1..3):
- ISO_TER2 empty                -> ordinary EEZ of ISO_TER1.
- ISO_TER2 == ISO_TER1          -> "Overlapping claim <territory>": the
  territory's *sovereignty* is disputed (Ukraine/Crimea, Falklands,
  Western Sahara, South Georgia, Mayotte, Taiwan, ...), but the waters are
  unambiguously that territory's own EEZ. Kept.
- ISO_TER2 != ISO_TER1          -> joint regime or waters claimed by two
  different territories (e.g. South Korea / Japan). Shared, so attributed to
  no single country. Excluded.

An earlier version excluded every piece with ISO_TER2 set, which silently
dropped ~3 M km2 and left Ukraine, Western Sahara, the Falklands, Mayotte and
South Georgia with no stats at all.
"""
from __future__ import annotations

import pandas as pd


def single_country_mask(ter1: pd.Series, ter2: pd.Series) -> pd.Series:
    """True for pieces attributable to exactly one territory (ISO_TER1)."""
    return ter2.isna() | (ter2 == ter1)
