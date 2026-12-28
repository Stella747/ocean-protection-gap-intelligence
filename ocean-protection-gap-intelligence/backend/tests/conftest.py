"""Shared test setup for backend tests.

Puts the solution root on sys.path so `import backend...` works from any
working directory. Tests must not touch the real `data/` folder, the network
or AWS; use the `in_tmp_cwd` fixture for anything that reads relative paths.
"""
import os
import sys
from pathlib import Path

import pytest

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
if str(SOLUTION_ROOT) not in sys.path:
    sys.path.insert(0, str(SOLUTION_ROOT))


@pytest.fixture(autouse=True)
def no_bedrock():
    """The shipped agent.json enables the Bedrock agent; tests must never call it.

    Tests that exercise the agent set CHAT_AGENT_ENABLED=true and pass a fake client.
    Uses os.environ, not monkeypatch, so it does not change other fixtures' teardown order.
    """
    before = os.environ.get("CHAT_AGENT_ENABLED")
    os.environ["CHAT_AGENT_ENABLED"] = "false"
    yield
    if before is None:
        os.environ.pop("CHAT_AGENT_ENABLED", None)
    else:
        os.environ["CHAT_AGENT_ENABLED"] = before


@pytest.fixture
def in_tmp_cwd(tmp_path, monkeypatch):
    """Run the test with an empty temporary directory as working directory."""
    monkeypatch.chdir(tmp_path)
    return tmp_path
