"""AgentMesh integration point (placeholder).

AgentMesh is your organisation's agent platform. Its SDK/spec was not available
while building this version, so the orchestrator runs on LangGraph. This module
holds the two seams needed to move onto AgentMesh later:

1. `agent_card()` - a platform-neutral description of the Onboarding Agent and
   its six domain toolsets (names, descriptions, JSON schemas, read/write kind,
   approval needs). Use it to register the agent/tools with AgentMesh discovery.
   It is served at GET /api/agentmesh/agent-card.

2. `AgentMeshOrchestrator` - implements the same `Orchestrator` interface as
   LangGraphOrchestrator. Fill in `run_turn` / `resume` with AgentMesh SDK calls
   (send message, receive tool-call requests, forward confirmation/approval
   events), then set ORCHESTRATOR=agentmesh. The guardrails (rules.validate_action),
   tool adapters, executor and audit log are reused as-is.
"""
from __future__ import annotations

from ..agent.tools import DOMAIN_LABELS, TOOLS
from ..config import get_settings
from ..security import CurrentUser
from .base import Orchestrator, TurnResult

APPROVAL_REQUIRED = {"apply_leave": "manager", "request_application_access": "manager",
                     "request_personal_record_update": "hr", "submit_transport_allowance_claim": "payroll",
                     "request_bank_account_change": "payroll"}


def agent_card() -> dict:
    return {
        "name": "onboardmate-onboarding-agent",
        "version": "1.0.0",
        "description": "Single consolidated Onboarding Agent that plans, delegates to domain toolsets, validates "
                       "and executes employee requests with human-in-the-loop controls.",
        "flow": ["receive", "profile_lookup", "decompose", "delegate", "aggregate", "synthesize", "validate", "execute"],
        "domains": [
            {"id": d, "label": label,
             "tools": [{"name": t.name, "kind": t.kind, "description": t.description,
                        "input_schema": t.schema()["function"]["parameters"],
                        "requires_employee_confirmation": t.kind == "write",
                        "requires_human_approval": APPROVAL_REQUIRED.get(t.name)}
                       for t in TOOLS if t.domain == d]}
            for d, label in DOMAIN_LABELS.items()],
        "guardrails": ["RBAC per tool", "policy validation before execute", "employee confirmation for every write",
                       "human approval for sensitive writes", "escalation on low confidence", "audit trail per step"],
    }


class AgentMeshOrchestrator(Orchestrator):  # pragma: no cover - placeholder
    name = "agentmesh"

    def __init__(self) -> None:
        s = get_settings()
        if not s.agentmesh_endpoint:
            raise RuntimeError("ORCHESTRATOR=agentmesh requires AGENTMESH_ENDPOINT and the AgentMesh SDK adapter.")
        self.endpoint = s.agentmesh_endpoint

    async def run_turn(self, user: CurrentUser, conversation_id: str, message: str) -> TurnResult:
        raise NotImplementedError("Implement with the AgentMesh SDK; see module docstring.")

    async def resume(self, user: CurrentUser, conversation_id: str, action_id: str, confirm: bool) -> TurnResult:
        raise NotImplementedError("Implement with the AgentMesh SDK; see module docstring.")
