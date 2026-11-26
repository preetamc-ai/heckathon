from __future__ import annotations

from ..config import get_settings
from .base import Orchestrator


async def create_orchestrator(persistent: bool = True) -> Orchestrator:
    kind = get_settings().orchestrator
    if kind == "langgraph":
        from .langgraph_orchestrator import LangGraphOrchestrator

        return await LangGraphOrchestrator(persistent=persistent).start()
    if kind == "agentmesh":
        from .agentmesh_adapter import AgentMeshOrchestrator

        return AgentMeshOrchestrator()
    raise ValueError(f"Unknown ORCHESTRATOR '{kind}'")
