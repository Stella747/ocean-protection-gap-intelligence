"""Query_Engine: deterministic, read-only Tools over the processed data.

No web framework, no model, no AWS library at import time. Chat (rules and
agent) and the optional MCP server call the Tools through `call()` and learn
their schemas from `specs()`.

Tool modules (stats_tools, gap_tools, map_tools, docs_tools) register
themselves with `registry.register` and are imported at the bottom of this file
as they are added.
"""
from backend.services.query_engine.registry import (
    ERROR_CODES,
    KINDS,
    REGISTRY,
    ToolError,
    ToolResult,
    ToolSpec,
    call,
    register,
    specs,
    validate,
)

# Tool modules register themselves on import. map_tools first: gap_tools uses its validator.
from backend.services.query_engine import map_tools, stats_tools, gap_tools, region_tools  # noqa: E402,F401

# Bump when a Tool name, input schema or output shape changes (contracts.md).
VERSION = "1.2.0-dev"  # 26 Nov: map_define_region, group_summary; setFilters takes countries and regionName

__all__ = [
    "ERROR_CODES", "KINDS", "REGISTRY", "ToolError", "ToolResult", "ToolSpec",
    "VERSION", "call", "register", "specs", "validate",
]
