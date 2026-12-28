"""Loads and indexes backend/config/ontology.json (spec knowledge-and-agent, task 2.x).

The ontology defines the project's terms once. This module gives the rest of the
code the lists it needs, so the Tool schemas, the chat entity finder and the
knowledge base agree: ids per group, synonym tables, and metric lists by scope.

Pure standard library. The file is read once per process (restart after an edit,
like the other config files). Group names: region_type, category, dataset, metric,
protection_level, establishment_stage, iucn_category, wdpa_status, site_type.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ONTOLOGY_PATH = Path(__file__).resolve().parents[2] / "config" / "ontology.json"


@lru_cache(maxsize=1)
def load_ontology() -> dict:
    return json.loads(ONTOLOGY_PATH.read_text(encoding="utf-8"))


def concepts(group: str) -> list[dict]:
    """All concepts of a group, in file order. Unknown group: KeyError."""
    return load_ontology()["concepts"][group]


def ids(group: str) -> list[str]:
    return [c["id"] for c in concepts(group)]


def get(group: str, concept_id: str) -> dict:
    for c in concepts(group):
        if c["id"] == concept_id:
            return c
    raise KeyError(f"{group}:{concept_id}")


def synonym_table(group: str, value_of=lambda c: c["id"]) -> dict[str, str]:
    """{synonym: value} for a group, in file order; `value_of` picks the value.

    Synonyms are returned as written; callers normalise them (the entity finder
    does). A synonym in two concepts of the group is a validation error, so the
    table never silently overwrites.
    """
    table: dict[str, str] = {}
    for c in concepts(group):
        for s in c.get("synonyms", []):
            table[s] = value_of(c)
    return table


def metrics(scope: str | None = None, unit: str | None = None) -> list[str]:
    """Metric ids in file order, optionally only one scope ('country' or 'gap') and unit."""
    return [
        m["id"]
        for m in concepts("metric")
        if (scope is None or m["scope"] == scope) and (unit is None or m["unit"] == unit)
    ]


def imma_derived_metrics() -> set[str]:
    return {m["id"] for m in concepts("metric") if m.get("imma_derived")}


def datasets_of_region_type(region_type: str) -> list[str]:
    return [d["id"] for d in concepts("dataset") if d["region_type"] == region_type]


def category_to_region_type() -> dict[str, str]:
    """Synonym phrase -> region_type, as the chat's category finder used to read from chat.json."""
    return synonym_table("category", lambda c: c["region_types"][0])
