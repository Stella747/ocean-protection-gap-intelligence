"""Tool registry for the Query_Engine (spec knowledge-and-agent, task 1.1).

A Tool is a deterministic, read-only function with a JSON Schema for its input.
This module holds the ToolSpec, a small built-in schema validator (no
`jsonschema` dependency), the result envelope and `call()`. It imports nothing
from `backend/api`, no web framework and no AWS library.

Envelope (design.md, "Result envelope"):
  {"ok": bool, "data": ..., "source": ..., "error": ..., "flags": {...}, "elapsed_ms": float}
Error codes: not_built, invalid_input, not_found, ambiguous, kb_unavailable, internal.
Error messages are fixed text: never a file path or an exception message.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)

KINDS = ("data", "map", "docs")
ERROR_CODES = ("not_built", "invalid_input", "not_found", "ambiguous", "kb_unavailable", "internal")

# JSON Schema keywords the validator understands. Anything else in a schema is
# ignored by the validator but is still sent to Bedrock and MCP as written.
SUPPORTED_KEYWORDS = (
    "type", "enum", "minimum", "maximum", "minLength", "maxLength",
    "items", "properties", "required", "additionalProperties", "description",
)


class ToolError(Exception):
    """Raised by a handler for an expected failure. `code` is one of ERROR_CODES."""

    def __init__(self, code: str, message: str, candidates: list | None = None):
        super().__init__(message)
        self.code = code if code in ERROR_CODES else "internal"
        self.message = message
        self.candidates = candidates


@dataclass
class ToolResult:
    """What a handler returns on success."""

    data: Any
    source: dict | None = None  # {"file", "week", "generated_at"}
    flags: dict = field(default_factory=dict)  # e.g. {"imma_derived": True}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict], ToolResult]
    kind: str = "data"

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        if not self.name or not self.name.replace("_", "").isalnum():
            raise ValueError("tool name must be letters, digits and underscores")
        if not isinstance(self.input_schema, dict) or self.input_schema.get("type") != "object":
            raise ValueError("input_schema must be an object schema")


# --------------------------------------------------------------------------- validator

def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": _is_int,
    "number": _is_number,
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def validate(value: Any, schema: dict, path: str = "input") -> list[str]:
    """Return a list of readable errors (empty when the value is valid).

    Covers: type, enum, minimum, maximum, minLength, maxLength, items,
    properties, required and additionalProperties: false.
    """
    errors: list[str] = []
    expected = schema.get("type")
    if expected is not None:
        check = _TYPE_CHECKS.get(expected)
        if check is None:
            errors.append(f"{path}: unsupported schema type '{expected}'")
            return errors
        if not check(value):
            errors.append(f"{path}: must be {_article(expected)}, got {_describe(value)}")
            return errors

    if "enum" in schema:
        # Python treats True == 1; a boolean must only match a boolean.
        matches = any(v == value and isinstance(v, bool) == isinstance(value, bool) for v in schema["enum"])
        if not matches:
            allowed = ", ".join(repr(v) for v in schema["enum"])
            errors.append(f"{path}: must be one of {allowed}, got {value!r}")
            return errors

    if _is_number(value):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: must be at least {schema['minimum']}, got {value}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: must be at most {schema['maximum']}, got {value}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: must have at least {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: must have at most {schema['maxLength']} characters")

    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors.extend(validate(item, schema["items"], f"{path}[{i}]"))

    if isinstance(value, dict):
        props = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}: missing required field '{name}'")
        if schema.get("additionalProperties") is False:
            for name in value:
                if name not in props:
                    errors.append(f"{path}: unexpected field '{name}'")
        for name, sub in props.items():
            if name in value:
                errors.extend(validate(value[name], sub, f"{path}.{name}"))
    return errors


def _article(type_name: str) -> str:
    return ("an " if type_name[0] in "aeiou" else "a ") + type_name


def _describe(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


# --------------------------------------------------------------------------- registry

REGISTRY: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> ToolSpec:
    """Add a Tool. A duplicate name is a programming error."""
    if spec.name in REGISTRY:
        raise ValueError(f"tool '{spec.name}' is already registered")
    REGISTRY[spec.name] = spec
    return spec


def specs(kinds: tuple[str, ...] | None = None) -> list[dict]:
    """Tool specs for Bedrock Converse and MCP: name, description, inputSchema.

    Sorted by name so the output is stable. `kinds` limits it (e.g. ("data",)).
    """
    chosen = [s for s in REGISTRY.values() if kinds is None or s.kind in kinds]
    return [
        {"name": s.name, "description": s.description, "inputSchema": s.input_schema, "kind": s.kind}
        for s in sorted(chosen, key=lambda s: s.name)
    ]


def _envelope(ok: bool, started: float, *, data=None, source=None, error=None, flags=None) -> dict:
    return {
        "ok": ok,
        "data": data,
        "source": source,
        "error": error,
        "flags": flags or {},
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def _error(started: float, code: str, message: str, candidates: list | None = None) -> dict:
    err: dict = {"code": code, "message": message}
    if candidates is not None:
        err["candidates"] = candidates
    return _envelope(False, started, error=err)


def call(name: str, args: Any = None) -> dict:
    """Run a Tool and return the envelope. Never raises."""
    started = time.perf_counter()
    spec = REGISTRY.get(name) if isinstance(name, str) else None
    if spec is None:
        return _error(started, "not_found", f"Unknown tool '{name}'." if isinstance(name, str) else "Unknown tool.")

    arguments = {} if args is None else args
    problems = validate(arguments, spec.input_schema)
    if problems:
        return _error(started, "invalid_input", "; ".join(problems))

    try:
        result = spec.handler(arguments)
    except ToolError as exc:
        return _error(started, exc.code, exc.message, exc.candidates)
    except Exception:  # noqa: BLE001 - a Tool must never crash the caller
        logger.exception("query_engine tool %s failed", name)
        return _error(started, "internal", "The tool failed unexpectedly.")

    if not isinstance(result, ToolResult):
        logger.error("query_engine tool %s returned %s, not ToolResult", name, type(result).__name__)
        return _error(started, "internal", "The tool failed unexpectedly.")
    return _envelope(True, started, data=result.data, source=result.source, flags=result.flags)
