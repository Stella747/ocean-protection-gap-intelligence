"""Glossary for the page (week 4 extra "explain what each dataset or region type means").

    build_glossary() -> {"groups": [{"id", "label", "terms": [{"id", "label", "definition"}]}]}

Every term comes from backend/config/ontology.json, the same vocabulary the chat uses, so
the page and the chat never disagree. A concept may carry an optional `glossary` text:
the plain-language wording for visitors, used instead of `definition` when present (the
`definition` stays as the precise one for the chat and the knowledge base). Synonyms,
sources and internal fields are not sent. Read-only.
"""
from __future__ import annotations

from backend.services.query_engine import ontology

# Display order and group headings. Every group in the ontology appears once.
GROUPS: tuple[tuple[str, str], ...] = (
    ("dataset", "Datasets"),
    ("region_type", "Region types"),
    ("category", "Filter categories"),
    ("metric", "Statistics"),
    ("protection_level", "MPAtlas protection levels"),
    ("establishment_stage", "MPAtlas establishment stages"),
    ("site_type", "WDPA site types"),
    ("wdpa_status", "WDPA status"),
    ("iucn_category", "IUCN management categories"),
)


class GlossaryUnavailable(Exception):
    """The ontology file is missing or not valid."""


def _term(concept: dict) -> dict:
    text = concept.get("glossary") or concept["definition"]
    return {"id": str(concept["id"]), "label": str(concept["label"]), "definition": str(text)}


def build_glossary() -> dict:
    try:
        groups = ontology.load_ontology()["concepts"]
        out = []
        for group_id, heading in GROUPS:
            if group_id in groups:
                out.append({"id": group_id, "label": heading, "terms": [_term(c) for c in groups[group_id]]})
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise GlossaryUnavailable(str(exc)) from exc
    return {"groups": out}
