"""Tests for the ontology, its checker script and its users (knowledge-and-agent 2.1 to 2.3).

Validates: Requirements 2.1, 2.2, 2.3, 2.4, 2.5 of spec knowledge-and-agent.
Broken copies are made in memory or in temporary directories; the real files are only read.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from backend.core.schema import Dataset, RegionType
from backend.services.chat import entities
from backend.services.query_engine import ontology

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import check_ontology as co  # noqa: E402

ONTOLOGY_FILE = ROOT / "backend" / "config" / "ontology.json"
METRICS_FILE = ROOT / "backend" / "config" / "metrics.json"


@pytest.fixture(autouse=True)
def at_solution_root(monkeypatch):
    monkeypatch.chdir(ROOT)


def real() -> tuple[dict, dict]:
    return (json.loads(ONTOLOGY_FILE.read_text(encoding="utf-8")),
            json.loads(METRICS_FILE.read_text(encoding="utf-8")))


def problems(onto: dict, metrics: dict | None = None) -> list[str]:
    return co.check(onto, metrics if metrics is not None else real()[1], dict(Dataset.REGION_TYPE), tuple(RegionType.ALL))


# ------------------------------------------------------------------ the real ontology

def test_real_ontology_is_valid():
    assert problems(real()[0]) == []


def test_every_concept_names_its_source_and_has_the_required_fields():
    for group, items in real()[0]["concepts"].items():
        for c in items:
            assert c["id"] and c["label"] and c["definition"], (group, c.get("id"))
            assert isinstance(c["synonyms"], list)
            assert c["source"].get("doc") or c["source"].get("decision"), (group, c["id"])


def test_required_concepts_are_present():
    groups = real()[0]["concepts"]
    assert [c["id"] for c in groups["dataset"]] == list(Dataset.ALL)
    assert [c["id"] for c in groups["region_type"]] == list(RegionType.ALL)
    assert [c["id"] for c in groups["category"]] == ["already_protected", "should_be_protected", "pressure"]
    assert {c["id"] for c in groups["protection_level"]} == {"full", "high", "light", "minimal", "incompatible", "unknown"}
    assert [c["id"] for c in groups["iucn_category"]][:7] == ["Ia", "Ib", "II", "III", "IV", "V", "VI"]
    assert {c["id"] for c in groups["wdpa_status"]} == {"Proposed", "Inscribed", "Adopted", "Designated", "Established"}
    assert {c["id"] for c in groups["site_type"]} == {"PA", "OECM"}


def test_relationships_agree_with_metrics_json_and_the_schema():
    onto, metrics = real()
    high = set(metrics["highly_protected"]["levels"])
    assert {c["id"] for c in onto["concepts"]["protection_level"] if c["counts_as_highly_protected"]} == high
    excluded = set(metrics["protected"]["exclude_statuses"])
    assert {c["id"] for c in onto["concepts"]["wdpa_status"] if c["excluded_from_protected"]} == excluded
    for c in onto["concepts"]["dataset"]:
        assert c["region_type"] == Dataset.REGION_TYPE[c["id"]]
    sections = {k for k in metrics if k not in ("version", "area_crs")}
    assert {m["definition_ref"].split("#")[1] for m in onto["concepts"]["metric"]} == sections


# ------------------------------------------------------------------ the checker finds broken copies

def broken(mutate) -> list[str]:
    onto, metrics = real()
    onto = copy.deepcopy(onto)
    mutate(onto, metrics)
    return problems(onto, metrics)


def test_duplicate_id_is_reported():
    out = broken(lambda o, m: o["concepts"]["dataset"].append(copy.deepcopy(o["concepts"]["dataset"][0])))
    assert any("duplicate id in group 'dataset'" in p and "WDPA" in p for p in out)


def test_dangling_references_are_reported():
    out = broken(lambda o, m: (o["concepts"]["dataset"][1].update(region_type="nowhere"),
                               o["concepts"]["category"][0].update(region_types=["protected_area", "ghost"]),
                               o["concepts"]["metric"][0].update(definition_ref="metrics.json#nothing")))
    assert any("dataset:EBSA" in p and "'nowhere'" in p for p in out)
    assert any("category:already_protected" in p and "'ghost' does not exist" in p for p in out)
    assert any("metric:pct_protected" in p and "metrics.json#nothing" in p for p in out)


def test_missing_dataset_is_reported():
    out = broken(lambda o, m: o["concepts"].__setitem__("dataset", [d for d in o["concepts"]["dataset"] if d["id"] != "KBA"]))
    assert any("dataset 'KBA' from backend/core/schema.py is missing" in p for p in out)


def test_a_synonym_in_two_concepts_is_reported_unless_marked_ambiguous():
    def clash(o, m):
        o["concepts"]["dataset"][1]["synonyms"].append("Marine Protected Area")  # normalises to WDPA's synonym

    out = broken(clash)
    assert any("synonym 'marine protected area' belongs to 2 concepts" in p and "dataset:WDPA" in p and "dataset:EBSA" in p for p in out)

    def marked(o, m):
        clash(o, m)
        o["concepts"]["dataset"][1]["ambiguous_synonyms"] = ["marine protected area"]

    assert broken(marked) == []


def test_synonyms_clash_across_groups():
    out = broken(lambda o, m: o["concepts"]["site_type"][0]["synonyms"].append("oecm"))
    assert any("synonym 'oecm'" in p and "site_type:PA" in p and "dataset:WDPA" in p for p in out)


def test_missing_label_definition_or_source_is_reported():
    def strip(o, m):
        o["concepts"]["dataset"][2].pop("label")
        o["concepts"]["dataset"][3]["definition"] = " "
        o["concepts"]["dataset"][4]["source"] = {}

    out = broken(strip)
    assert any("dataset:IMMA: missing label" in p for p in out)
    assert any("dataset:KBA: missing definition" in p for p in out)
    assert any("dataset:ISRA: source must name a 'doc' or a 'decision'" in p for p in out)


def test_disagreement_with_metrics_json_is_reported():
    out = broken(lambda o, m: m["highly_protected"]["levels"].append("light"))
    assert any("protection_level:light" in p and "counts_as_highly_protected is False" in p for p in out)
    out = broken(lambda o, m: m["protected"]["exclude_statuses"].append("Established"))
    assert any("wdpa_status:Established" in p and "excluded_from_protected is False" in p for p in out)
    out = broken(lambda o, m: m.__setitem__("new_section", {}))
    assert any("section 'new_section' is not the definition_ref of any metric" in p for p in out)
    out = broken(lambda o, m: m["important"]["datasets"].append("XYZ"))
    assert any("important.datasets lists 'XYZ'" in p for p in out)


def test_region_type_disagreement_with_the_schema_is_reported():
    out = broken(lambda o, m: o["concepts"]["dataset"][0].update(region_type="pressure"))
    assert any("dataset:WDPA: region_type is 'pressure' but schema.py says 'protected_area'" in p for p in out)


# ------------------------------------------------------------------ the script

def run_script(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "check_ontology.py"), *args],
                          cwd=ROOT, capture_output=True, text=True)


def test_script_passes_on_the_real_file():
    r = run_script()
    assert r.returncode == 0 and r.stdout.startswith("OK  ontology.json: ") and "no problems" in r.stdout


def test_script_fails_on_a_broken_copy_with_three_clear_messages(tmp_path):
    onto, _ = real()
    onto["concepts"]["dataset"].append(copy.deepcopy(onto["concepts"]["dataset"][0]))            # duplicate id
    onto["concepts"]["category"][0]["region_types"] = ["ghost"]                                    # dangling reference
    onto["concepts"]["dataset"] = [d for d in onto["concepts"]["dataset"] if d["id"] != "KBA"]    # missing dataset
    bad = tmp_path / "ontology.json"
    bad.write_text(json.dumps(onto), encoding="utf-8")
    r = run_script("--file", str(bad))
    assert r.returncode == 1
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
    assert any("duplicate id" in ln for ln in lines)
    assert any("'ghost' does not exist" in ln for ln in lines)
    assert any("'KBA' from backend/core/schema.py is missing" in ln for ln in lines)


def test_script_reports_an_unreadable_file(tmp_path):
    r = run_script("--file", str(tmp_path / "nope.json"))
    assert r.returncode == 1 and r.stderr.startswith("error:")


# ------------------------------------------------------------------ the accessors the code uses

def test_accessors():
    assert ontology.ids("dataset") == list(Dataset.ALL)
    assert ontology.metrics(scope="country", unit="percent") == [
        "pct_protected", "pct_highly_protected", "pct_important_protected", "pct_important_unprotected"]
    assert ontology.metrics(scope="gap") == ["pct_unprotected", "gap_km2", "area_km2"]
    assert ontology.datasets_of_region_type("important_area") == ["EBSA", "IMMA", "KBA", "ISRA"]
    assert ontology.imma_derived_metrics() >= {"pct_important_protected", "unprotected_important_km2", "pct_unprotected"}
    assert "pct_protected" not in ontology.imma_derived_metrics()
    assert ontology.get("protection_level", "full")["counts_as_highly_protected"] is True
    with pytest.raises(KeyError):
        ontology.get("dataset", "NOPE")
    assert ontology.category_to_region_type()["should be protected"] == "important_area"


def test_tool_schemas_take_their_enums_from_the_ontology():
    from backend.services import query_engine as qe

    specs = {s["name"]: s["inputSchema"] for s in qe.specs()}
    cond = specs["filter_countries"]["properties"]["conditions"]["items"]["properties"]["field"]["enum"]
    assert cond == ontology.metrics(scope="country", unit="percent")
    assert specs["rank_countries"]["properties"]["metric"]["enum"][-3:] == ["unprotected_important_km2", "protected_km2", "eez_km2"]
    assert specs["category_summary"]["properties"]["category"]["enum"] == ontology.ids("category")
    assert specs["list_regions"]["properties"]["dataset"]["enum"] == ontology.ids("dataset")
    assert specs["map_set_filters"]["properties"]["categories"]["items"]["enum"] == ontology.ids("region_type")


# ------------------------------------------------------------------ the entity finder reads the ontology (task 2.3)

@pytest.mark.parametrize("message, datasets, categories, fields", [
    ("show sharks and rays in Brazil", ["ISRA"], [], []),
    ("marine mammals near Fiji", ["IMMA"], [], []),
    ("MPA atlas zones", ["MPATLAS"], [], []),
    ("global fishing watch", ["GFW"], [], []),
    # "protected areas" inside "marine protected areas" also matches the category phrase (unchanged behaviour)
    ("OECMs and marine protected areas", ["WDPA"], ["protected_area"], []),
    ("kba and isra", ["KBA", "ISRA"], [], []),
    ("already protected areas", [], ["protected_area"], []),
    ("areas that should be protected", [], ["important_area"], []),
    ("pressured areas", [], ["pressure"], []),
    ("countries fully protected above 30", [], [], ["pct_highly_protected"]),
    ("strictly protected below 5", [], [], ["pct_highly_protected"]),
    ("important areas protected at least 20 percent", [], ["important_area"], ["pct_important_protected"]),
    ("unprotected above 50", [], [], ["pct_unprotected"]),
    ("protection under 20 percent", [], [], ["pct_protected"]),
])
def test_entity_finder_results_are_unchanged(message, datasets, categories, fields):
    e = entities.extract(message)
    assert e.datasets == datasets
    assert e.categories == categories
    assert [c.field for c in e.conditions] == fields


def test_chat_json_keeps_only_chat_specific_lists():
    chat = json.loads((ROOT / "backend" / "config" / "chat.json").read_text(encoding="utf-8"))
    assert {"dataset_synonyms", "category_phrases", "metric_words"}.isdisjoint(chat)
    assert {"country_aliases", "comparators", "directions", "examples"} <= set(chat)
