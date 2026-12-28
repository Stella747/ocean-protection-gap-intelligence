"""Unit tests for the Query_Engine registry and validator (knowledge-and-agent 1.1).

Validates: Requirements 1.1, 1.2, 1.4, 1.9 of spec knowledge-and-agent.
Uses a private registry state per test so the real tools registered by later
tasks are not affected.
"""
from __future__ import annotations

import json
import sys

import pytest

from backend.services import query_engine as qe
from backend.services.query_engine import registry as reg

SCHEMA = {
    "type": "object",
    "properties": {
        "country": {"type": "string", "minLength": 2, "maxLength": 40},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        "order": {"type": "string", "enum": ["asc", "desc"]},
        "ratio": {"type": "number", "minimum": 0, "maximum": 100},
        "flag": {"type": "boolean"},
        "tags": {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}},
    },
    "required": ["country"],
    "additionalProperties": False,
}


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch):
    monkeypatch.setattr(reg, "REGISTRY", {})
    # the package-level name points at the same dict object originally; rebind both
    monkeypatch.setattr(qe, "REGISTRY", reg.REGISTRY)


def _dummy(handler=None, kind="data"):
    def default(args):
        return reg.ToolResult(
            data={"echo": args}, source={"file": "x.json", "week": 3}, flags={"imma_derived": False}
        )

    return reg.register(reg.ToolSpec("dummy", "A dummy tool.", SCHEMA, handler or default, kind))


def test_valid_input_gives_ok_envelope():
    _dummy()
    out = qe.call("dummy", {"country": "FJI", "limit": 5, "order": "asc", "ratio": 12.5, "flag": True, "tags": ["a"]})
    assert out["ok"] is True
    assert set(out) == {"ok", "data", "source", "error", "flags", "elapsed_ms"}
    assert out["data"]["echo"]["country"] == "FJI"
    assert out["source"] == {"file": "x.json", "week": 3}
    assert out["error"] is None and out["flags"] == {"imma_derived": False}
    assert out["elapsed_ms"] >= 0
    json.dumps(out)  # the envelope is JSON serialisable


@pytest.mark.parametrize(
    "args, fragment",
    [
        ({"country": "FJI", "limit": "5"}, "input.limit: must be an integer, got a string"),
        ({"country": "FJI", "limit": True}, "input.limit: must be an integer, got a boolean"),
        ({"country": "FJI", "limit": 1.5}, "input.limit: must be an integer, got a number"),
        ({"country": "FJI", "limit": 0}, "input.limit: must be at least 1"),
        ({"country": "FJI", "limit": 21}, "input.limit: must be at most 20"),
        ({"country": "FJI", "order": "up"}, "input.order: must be one of 'asc', 'desc', got 'up'"),
        ({"country": "FJI", "ratio": 100.5}, "input.ratio: must be at most 100"),
        ({"country": "FJI", "ratio": "5"}, "input.ratio: must be a number, got a string"),
        ({"country": "FJI", "flag": 1}, "input.flag: must be a boolean, got a number"),
        ({"country": "FJI", "tags": ["a", "z"]}, "input.tags[1]: must be one of 'a', 'b', got 'z'"),
        ({"country": "FJI", "tags": "a"}, "input.tags: must be an array, got a string"),
        ({"country": "F"}, "input.country: must have at least 2 characters"),
        ({"country": "x" * 41}, "input.country: must have at most 40 characters"),
        ({"country": "FJI", "extra": 1}, "input: unexpected field 'extra'"),
        ({}, "input: missing required field 'country'"),
        ({"country": None}, "input.country: must be a string, got null"),
    ],
)
def test_invalid_input_is_rejected_with_a_readable_error(args, fragment):
    called = []
    _dummy(lambda a: called.append(a) or reg.ToolResult(data=1))
    out = qe.call("dummy", args)
    assert out["ok"] is False and out["data"] is None
    assert out["error"]["code"] == "invalid_input"
    assert fragment in out["error"]["message"]
    assert called == []  # the handler never sees invalid input


def test_input_must_be_an_object():
    _dummy()
    for bad in ([], "FJI", 5, True):
        out = qe.call("dummy", bad)
        assert out["error"]["code"] == "invalid_input"
        assert "must be an object" in out["error"]["message"]


def test_none_args_are_treated_as_empty_object():
    reg.register(reg.ToolSpec("noargs", "No arguments.", {"type": "object", "properties": {}, "additionalProperties": False},
                              lambda a: reg.ToolResult(data="ok")))
    assert qe.call("noargs")["ok"] is True
    assert qe.call("noargs", None)["ok"] is True


def test_several_problems_are_all_reported():
    _dummy()
    out = qe.call("dummy", {"limit": 99, "extra": 1})
    msg = out["error"]["message"]
    assert "missing required field 'country'" in msg and "unexpected field 'extra'" in msg and "at most 20" in msg


def test_unknown_tool():
    out = qe.call("nope", {})
    assert out["ok"] is False and out["error"]["code"] == "not_found"
    assert qe.call(None, {})["error"]["code"] == "not_found"  # never raises


def test_tool_error_keeps_code_message_and_candidates():
    def handler(args):
        raise reg.ToolError("ambiguous", "Several countries match.", ["COG", "COD"])

    _dummy(handler)
    out = qe.call("dummy", {"country": "Congo"})
    assert out["error"] == {"code": "ambiguous", "message": "Several countries match.", "candidates": ["COG", "COD"]}


def test_not_built_error_passes_through():
    _dummy(lambda a: (_ for _ in ()).throw(reg.ToolError("not_built", "Country stats have not been built yet.")))
    out = qe.call("dummy", {"country": "FJI"})
    assert out["error"]["code"] == "not_built" and "candidates" not in out["error"]


def test_unknown_error_code_becomes_internal():
    assert reg.ToolError("weird", "x").code == "internal"


def test_unexpected_exception_is_hidden_behind_a_fixed_message():
    def handler(args):
        raise RuntimeError("C:\\secret\\path\\data.json exploded")

    _dummy(handler)
    out = qe.call("dummy", {"country": "FJI"})
    assert out["error"]["code"] == "internal"
    assert "secret" not in json.dumps(out) and "exploded" not in json.dumps(out)


def test_handler_must_return_a_tool_result():
    _dummy(lambda a: {"not": "a ToolResult"})
    assert qe.call("dummy", {"country": "FJI"})["error"]["code"] == "internal"


def test_duplicate_registration_is_refused():
    _dummy()
    with pytest.raises(ValueError):
        _dummy()


@pytest.mark.parametrize("kwargs", [
    {"name": "bad name"}, {"name": ""}, {"name": "ok", "kind": "web"},
    {"name": "ok", "input_schema": {"type": "array"}},
])
def test_toolspec_rejects_bad_definitions(kwargs):
    base = dict(name="ok", description="d", input_schema=SCHEMA, handler=lambda a: None, kind="data")
    base.update(kwargs)
    with pytest.raises(ValueError):
        reg.ToolSpec(**base)


def test_specs_are_sorted_json_serialisable_and_filterable():
    reg.register(reg.ToolSpec("zeta", "Z.", SCHEMA, lambda a: reg.ToolResult(data=1), "map"))
    reg.register(reg.ToolSpec("alpha", "A.", SCHEMA, lambda a: reg.ToolResult(data=1), "data"))
    out = qe.specs()
    assert [s["name"] for s in out] == ["alpha", "zeta"]
    assert set(out[0]) == {"name", "description", "inputSchema", "kind"}
    round_trip = json.loads(json.dumps(out))
    assert round_trip[0]["inputSchema"]["required"] == ["country"]
    assert [s["name"] for s in qe.specs(("map",))] == ["zeta"]


def test_enum_keeps_booleans_and_numbers_apart():
    schema = {"type": "object", "properties": {"v": {"enum": [1, 2]}}}
    assert reg.validate({"v": 1}, schema) == []
    assert reg.validate({"v": True}, schema) != []


def test_package_has_a_version_and_exports():
    assert isinstance(qe.VERSION, str) and qe.VERSION
    for name in ("call", "specs", "REGISTRY", "ToolSpec", "ToolResult", "ToolError", "validate"):
        assert hasattr(qe, name)


def test_importing_the_package_loads_no_web_or_aws_library():
    forbidden = ("fastapi", "starlette", "boto3", "botocore")
    leaked = [m for m in forbidden if m in sys.modules and _imported_by_query_engine(m)]
    assert leaked == []


def _imported_by_query_engine(module: str) -> bool:
    """True when the library's module object is referenced from a query_engine module."""
    for name, mod in list(sys.modules.items()):
        if name.startswith("backend.services.query_engine") and mod is not None:
            for value in vars(mod).values():
                if getattr(value, "__name__", "").split(".")[0] == module:
                    return True
    return False
