"""LangGraph implementation of the orchestrator, with SQLite checkpointing.

The checkpointer keeps each conversation's agent state, which makes the
human-in-the-loop pause (`interrupt` in the execute node) survive restarts:
an employee can confirm a prepared request after the server restarts.
"""
from __future__ import annotations

from contextlib import AsyncExitStack

from fastapi import HTTPException
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from ..agent.graph import build_graph
from ..agent.nodes import current_trace
from ..config import get_settings
from ..observability import get_observability
from ..security import CurrentUser
from .base import Orchestrator, TurnResult


class LangGraphOrchestrator(Orchestrator):
    name = "langgraph"

    def __init__(self, persistent: bool = True) -> None:
        self.persistent = persistent
        self._stack = AsyncExitStack()
        self.graph = None

    async def start(self) -> "LangGraphOrchestrator":
        if self.persistent:
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

            saver = await self._stack.enter_async_context(
                AsyncSqliteSaver.from_conn_string(str(get_settings().checkpoint_path)))
        else:
            saver = InMemorySaver()
        self.graph = build_graph(saver)
        return self

    async def close(self) -> None:
        await self._stack.aclose()

    def _config(self, conversation_id: str, tctx) -> dict:
        return {"configurable": {"thread_id": conversation_id}, "callbacks": tctx.callbacks,
                "run_name": "onboardmate-turn", "recursion_limit": 25}

    async def _result(self, conversation_id: str, state: dict, tctx) -> TurnResult:
        answer = state.get("answer", "")
        outcome = state.get("outcome")
        steps = list(state.get("steps") or [])
        if "__interrupt__" in state:  # paused inside execute, waiting for the employee
            steps.append({"node": "execute", "label": "Paused for your confirmation", "detail": "human-in-the-loop checkpoint"})
        return TurnResult(
            conversation_id=conversation_id, answer=outcome["message"] if outcome else answer,
            citations=[] if outcome else state.get("citations") or [], action=None if outcome else state.get("action"),
            escalation=None if outcome else state.get("escalation"), outcome=outcome,
            steps=steps[-1:] if outcome else steps,
            intents=(state.get("plan") or {}).get("intents", []), trace_id=tctx.trace_id,
            trace_url=get_observability().trace_url(tctx.trace_id))

    async def run_turn(self, user: CurrentUser, conversation_id: str, message: str) -> TurnResult:
        obs = get_observability()
        with obs.turn(name="onboardmate-turn", user=user.as_dict(), conversation_id=conversation_id,
                      input={"message": message}) as tctx:
            token = current_trace.set(tctx)
            try:
                state = await self.graph.ainvoke(
                    {"messages": [HumanMessage(content=message)], "user": user.as_dict(), "conversation_id": conversation_id},
                    self._config(conversation_id, tctx))
            finally:
                current_trace.reset(token)
            result = await self._result(conversation_id, state, tctx)
            tctx.extra["output"] = {"answer": result.answer, "action": result.action, "escalation": result.escalation}
            return result

    async def resume(self, user: CurrentUser, conversation_id: str, action_id: str, confirm: bool) -> TurnResult:
        obs = get_observability()
        with obs.turn(name="onboardmate-confirmation", user=user.as_dict(), conversation_id=conversation_id,
                      input={"action_id": action_id, "confirm": confirm}) as tctx:
            config = self._config(conversation_id, tctx)
            snapshot = await self.graph.aget_state(config)
            pending = (snapshot.values or {}).get("action") or {}
            if "execute" not in (snapshot.next or ()) or pending.get("id") != action_id:
                raise HTTPException(409, "This request is no longer waiting for confirmation.")
            token = current_trace.set(tctx)
            try:
                state = await self.graph.ainvoke(Command(resume={"action_id": action_id, "confirm": confirm}), config)
            finally:
                current_trace.reset(token)
            result = await self._result(conversation_id, state, tctx)
            tctx.extra["output"] = result.outcome
            return result
