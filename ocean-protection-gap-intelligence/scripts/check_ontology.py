"""Validate backend/config/ontology.json (spec knowledge-and-agent, task 2.2).

    python scripts/check_ontology.py [--file PATH] [--metrics PATH]

Checks: every concept has an id, label, definition, synonyms and a source; ids are
unique within a group; no synonym belongs to two concepts (after the chat's
normalisation) unless the concepts list it under `ambiguous_synonyms`; every
relationship points to an existing id; the ontology agrees with
backend/config/metrics.json (highly protected levels, excluded statuses, metric
sections, dataset lists); and every dataset and region type of
backend/core/schema.py is present with the same region type.

Exit code 0 when valid, 1 with one line per problem otherwise. Read-only.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_ONTOLOGY = ROOT / "backend" / "config" / "ontology.json"
DEFAULT_METRICS = ROOT / "backend" / "config" / "metrics.json"

REQUIRED_GROUPS = ("region_type", "category", "dataset", "metric", "protection_level", "iucn_category", "wdpa_status", "site_type")
METRIC_UNITS = ("percent", "km2", "level")
METRIC_SCOPES = ("country", "gap")
METRICS_SECTIONS_IGNORED = ("version", "area_crs")


def _normalise(text: str) -> str:
    from backend.services.chat.entities import normalise  # the chat's own rule

    return normalise(text)


def check(onto: dict, metrics: dict, schema_datasets: dict[str, str], schema_region_types: tuple[str, ...]) -> list[str]:
    """Return a list of problems (empty when valid)."""
    errors: list[str] = []
    groups = onto.get("concepts")
    if not isinstance(groups, dict):
        return ["concepts must be an object of groups"]
    for g in REQUIRED_GROUPS:
        if g not in groups:
            errors.append(f"missing group '{g}'")

    ids: dict[str, set[str]] = {}
    for gname, items in groups.items():
        if not isinstance(items, list) or not items:
            errors.append(f"{gname}: must be a non-empty list")
            ids[gname] = set()
            continue
        seen: set[str] = set()
        for i, c in enumerate(items):
            where = f"{gname}[{i}]"
            if not isinstance(c, dict):
                errors.append(f"{where}: must be an object")
                continue
            cid = c.get("id")
            if not isinstance(cid, str) or not cid.strip():
                errors.append(f"{where}: missing id")
                continue
            where = f"{gname}:{cid}"
            if cid in seen:
                errors.append(f"{where}: duplicate id in group '{gname}'")
            seen.add(cid)
            for field in ("label", "definition"):
                if not isinstance(c.get(field), str) or not c[field].strip():
                    errors.append(f"{where}: missing {field}")
            syn = c.get("synonyms")
            if not isinstance(syn, list) or not all(isinstance(s, str) and s.strip() for s in syn):
                errors.append(f"{where}: synonyms must be a list of non-empty strings")
            src = c.get("source")
            if not isinstance(src, dict) or not any(isinstance(src.get(k), str) and src[k].strip() for k in ("doc", "decision")):
                errors.append(f"{where}: source must name a 'doc' or a 'decision'")
        ids[gname] = seen

    # --- synonyms: one concept only, unless marked ambiguous
    owners: dict[str, list[str]] = defaultdict(list)
    ambiguous: set[str] = set()
    for gname, items in groups.items():
        for c in items if isinstance(items, list) else []:
            if not isinstance(c, dict) or not isinstance(c.get("id"), str):
                continue
            ref = f"{gname}:{c['id']}"
            ambiguous.update(_normalise(a) for a in c.get("ambiguous_synonyms", []) if isinstance(a, str))
            for s in c.get("synonyms", []) if isinstance(c.get("synonyms"), list) else []:
                if isinstance(s, str) and s.strip():
                    owners[_normalise(s)].append(ref)
    for phrase, refs in sorted(owners.items()):
        if len(refs) > 1 and phrase not in ambiguous:
            errors.append(f"synonym '{phrase}' belongs to {len(refs)} concepts: {', '.join(refs)}")

    # --- relationships
    for c in groups.get("dataset", []):
        if c.get("region_type") not in ids.get("region_type", set()):
            errors.append(f"dataset:{c.get('id')}: region_type '{c.get('region_type')}' is not a region_type id")
    for c in groups.get("category", []):
        rts = c.get("region_types")
        if not isinstance(rts, list) or not rts:
            errors.append(f"category:{c.get('id')}: region_types must be a non-empty list")
        else:
            for rt in rts:
                if rt not in ids.get("region_type", set()):
                    errors.append(f"category:{c.get('id')}: region type '{rt}' does not exist")
    sections = {k for k in metrics if k not in METRICS_SECTIONS_IGNORED}
    referenced: set[str] = set()
    for c in groups.get("metric", []):
        ref = c.get("definition_ref")
        if not (isinstance(ref, str) and ref.startswith("metrics.json#") and ref.split("#", 1)[1] in sections):
            errors.append(f"metric:{c.get('id')}: definition_ref '{ref}' does not point to a section of metrics.json ({', '.join(sorted(sections))})")
        else:
            referenced.add(ref.split("#", 1)[1])
        if c.get("unit") not in METRIC_UNITS:
            errors.append(f"metric:{c.get('id')}: unit must be one of {', '.join(METRIC_UNITS)}")
        if c.get("scope") not in METRIC_SCOPES:
            errors.append(f"metric:{c.get('id')}: scope must be one of {', '.join(METRIC_SCOPES)}")
        if not isinstance(c.get("imma_derived"), bool):
            errors.append(f"metric:{c.get('id')}: imma_derived must be true or false")
    for s in sorted(sections - referenced):
        errors.append(f"metrics.json section '{s}' is not the definition_ref of any metric")

    # --- agreement with metrics.json
    high = metrics.get("highly_protected", {}).get("levels", [])
    for lvl in high:
        if lvl not in ids.get("protection_level", set()):
            errors.append(f"metrics.json highly_protected level '{lvl}' is not a protection_level id")
    for c in groups.get("protection_level", []):
        flag = c.get("counts_as_highly_protected")
        if not isinstance(flag, bool):
            errors.append(f"protection_level:{c.get('id')}: counts_as_highly_protected must be true or false")
        elif flag != (c.get("id") in high):
            errors.append(f"protection_level:{c.get('id')}: counts_as_highly_protected is {flag} but metrics.json highly_protected.levels is {high}")
    excluded = metrics.get("protected", {}).get("exclude_statuses", [])
    for st in excluded:
        if st not in ids.get("wdpa_status", set()):
            errors.append(f"metrics.json excluded status '{st}' is not a wdpa_status id")
    for c in groups.get("wdpa_status", []):
        flag = c.get("excluded_from_protected")
        if not isinstance(flag, bool):
            errors.append(f"wdpa_status:{c.get('id')}: excluded_from_protected must be true or false")
        elif flag != (c.get("id") in excluded):
            errors.append(f"wdpa_status:{c.get('id')}: excluded_from_protected is {flag} but metrics.json protected.exclude_statuses is {excluded}")
    ds_ids = ids.get("dataset", set())
    for where, listed in (("protected.datasets", metrics.get("protected", {}).get("datasets", [])),
                          ("important.datasets", metrics.get("important", {}).get("datasets", [])),
                          ("highly_protected.source_dataset", [metrics.get("highly_protected", {}).get("source_dataset")])):
        for d in listed:
            if d is not None and d not in ds_ids:
                errors.append(f"metrics.json {where} lists '{d}', which is not a dataset id")

    # --- agreement with backend/core/schema.py
    for d, rt in schema_datasets.items():
        concept = next((c for c in groups.get("dataset", []) if c.get("id") == d), None)
        if concept is None:
            errors.append(f"dataset '{d}' from backend/core/schema.py is missing")
        elif concept.get("region_type") != rt:
            errors.append(f"dataset:{d}: region_type is '{concept.get('region_type')}' but schema.py says '{rt}'")
    for d in ds_ids - set(schema_datasets):
        errors.append(f"dataset '{d}' is not in backend/core/schema.py")
    for rt in schema_region_types:
        if rt not in ids.get("region_type", set()):
            errors.append(f"region type '{rt}' from backend/core/schema.py is missing")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the ontology.")
    parser.add_argument("--file", type=Path, default=DEFAULT_ONTOLOGY)
    parser.add_argument("--metrics", type=Path, default=DEFAULT_METRICS)
    args = parser.parse_args(argv)
    try:
        onto = json.loads(args.file.read_text(encoding="utf-8"))
        metrics = json.loads(args.metrics.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"error: cannot read {exc.__class__.__name__}", file=sys.stderr)
        return 1
    from backend.core.schema import Dataset, RegionType

    errors = check(onto, metrics, dict(Dataset.REGION_TYPE), tuple(RegionType.ALL))
    if errors:
        for e in errors:
            print(f"FAIL  {e}")
        print(f"{len(errors)} problem(s) in {args.file.name}")
        return 1
    groups = onto["concepts"]
    print(f"OK  {args.file.name}: {sum(len(v) for v in groups.values())} concepts in {len(groups)} groups, no problems")
    return 0


if __name__ == "__main__":
    sys.exit(main())
