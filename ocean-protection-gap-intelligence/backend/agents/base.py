"""Agent framework: base class, shared context (blackboard), messages, registry.

Every agent is an async callable with a declared contract (what it reads from
and writes to the shared context). Agents never call each other directly:
they post results and messages to the Blackboard, and the Orchestrator decides
what runs next. That keeps agents independently testable and lets new agents
(e.g. a fishing-pressure agent once GFW data lands) plug in by registering.

    class MyAgent(Agent):
        name = "my_agent"
        reads = ("sites",)
        writes = ("my_output",)
        async def run(self, bb): ...
"""
from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar


@dataclass
class Message:
    """Agent-to-agent communication, recorded on the blackboard."""
    sender: str
    recipient: str  # an agent name, or "*" for broadcast
    kind: str       # "result", "request", "warning", "info"
    content: str
    at: float = field(default_factory=time.time)


@dataclass
class AgentRun:
    agent: str
    status: str = "pending"   # pending, running, done, skipped, failed
    started: float | None = None
    seconds: float | None = None
    detail: str | None = None


class Blackboard:
    """Shared memory for one request: inputs, every agent's outputs, the
    message log, provenance (which dataset versions were used), and timings.
    Thread-safe enough for asyncio: agents run in one event loop, and CPU work
    offloaded to threads only returns values (it doesn't write here)."""

    def __init__(self, question: str, session: dict | None = None, **inputs: Any):
        self.request_id = uuid.uuid4().hex[:12]
        self.question = question
        self.session = session if session is not None else {}
        self.data: dict[str, Any] = dict(inputs)
        self.messages: list[Message] = []
        self.runs: dict[str, AgentRun] = {}
        self.provenance: dict[str, Any] = {}

    # -- data ------------------------------------------------------------
    def put(self, key: str, value: Any, by: str) -> None:
        self.data[key] = value
        self.messages.append(Message(by, "*", "result", f"wrote '{key}'"))

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def has(self, key: str) -> bool:
        return key in self.data

    # -- messaging -------------------------------------------------------
    def send(self, sender: str, recipient: str, kind: str, content: str) -> None:
        self.messages.append(Message(sender, recipient, kind, content))

    def inbox(self, agent: str) -> list[Message]:
        return [m for m in self.messages if m.recipient in (agent, "*") and m.sender != agent]

    def trace(self) -> dict:
        return {
            "request_id": self.request_id,
            "agents": [asdict(r) for r in self.runs.values()],
            "messages": [asdict(m) for m in self.messages if m.kind != "result"],
        }


class Agent:
    """Base class. Subclasses set name/role/reads/writes and implement run()."""
    name: ClassVar[str] = "agent"
    role: ClassVar[str] = ""
    reads: ClassVar[tuple[str, ...]] = ()
    writes: ClassVar[tuple[str, ...]] = ()

    async def run(self, bb: Blackboard) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    async def __call__(self, bb: Blackboard) -> None:
        rec = bb.runs.setdefault(self.name, AgentRun(self.name))
        missing = [k for k in self.reads if not bb.has(k)]
        if missing:
            rec.status, rec.detail = "skipped", f"missing inputs {missing}"
            bb.send(self.name, "orchestrator", "warning", rec.detail)
            return
        rec.status, rec.started = "running", time.time()
        t0 = time.perf_counter()
        try:
            await self.run(bb)
            rec.status = "done"
        except Exception as exc:  # one agent failing must not sink the request
            rec.status, rec.detail = "failed", f"{type(exc).__name__}: {exc}"
            bb.send(self.name, "orchestrator", "warning", rec.detail)
        finally:
            rec.seconds = round(time.perf_counter() - t0, 3)

    @staticmethod
    async def offload(fn, *args, **kwargs):
        """Run CPU-heavy geospatial work in a thread so other agents keep going."""
        return await asyncio.to_thread(fn, *args, **kwargs)

    @classmethod
    def describe(cls) -> dict:
        return {"name": cls.name, "role": cls.role, "reads": list(cls.reads), "writes": list(cls.writes)}


REGISTRY: dict[str, type[Agent]] = {}


def register(cls: type[Agent]) -> type[Agent]:
    """Class decorator: make an agent available to the Orchestrator."""
    REGISTRY[cls.name] = cls
    return cls
