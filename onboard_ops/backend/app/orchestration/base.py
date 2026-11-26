"""Orchestrator abstraction.

The API layer talks only to this interface. Today it is implemented with
LangGraph; an AgentMesh implementation can be dropped in later by setting
ORCHESTRATOR=agentmesh, without changing the API, UI, tools or guardrails.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any

from ..security import CurrentUser


@dataclass
class TurnResult:
    conversation_id: str
    answer: str
    citations: list[dict] = field(default_factory=list)
    action: dict | None = None
    escalation: dict | None = None
    outcome: dict | None = None
    steps: list[dict] = field(default_factory=list)
    intents: list[dict] = field(default_factory=list)
    trace_id: str | None = None
    trace_url: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class Orchestrator(ABC):
    name: str = "base"

    @abstractmethod
    async def run_turn(self, user: CurrentUser, conversation_id: str, message: str) -> TurnResult:
        """Process one employee message end to end (may pause for confirmation)."""

    @abstractmethod
    async def resume(self, user: CurrentUser, conversation_id: str, action_id: str, confirm: bool) -> TurnResult:
        """Resume a paused turn with the employee's confirm/cancel decision."""

    async def close(self) -> None:  # pragma: no cover - optional
        return None
