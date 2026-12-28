"""Multi-agent Ocean Intelligence system.

Importing this package registers every agent with the Orchestrator.
Entry point: backend.agents.orchestrator.ask(question, session_id=None).
"""
from backend.agents import (  # noqa: F401  (import = register)
    data_collection,
    explanation,
    mapping,
    recommendation,
    risk_assessment,
    spatial_analysis,
)
