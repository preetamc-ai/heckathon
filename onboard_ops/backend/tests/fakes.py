"""Deterministic stand-ins for Ollama so the full graph can be tested offline.

ScriptedChat behaves like a (well-behaved) small model:
  - planner: returns the JSON plan registered for the message in PLANS, else
    falls back to "not JSON" so the keyword classifier path is exercised;
  - domain agent: calls the first bound tool with the hinted arguments, then says DONE;
  - synthesizer: echoes which data it received, citing [S1] when excerpts exist.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict

PLANS: dict[str, dict] = {}


class ScriptedChat(BaseChatModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    json_mode: bool = False
    bound_tools: list[dict] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: list, **kwargs: Any):  # type: ignore[override]
        return ScriptedChat(json_mode=self.json_mode, bound_tools=list(tools))

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._respond(messages))])

    def _respond(self, messages: list[BaseMessage]) -> AIMessage:
        system = str(messages[0].content)
        last = str(messages[-1].content)
        if "planner of OnboardMate" in system:
            latest = last.split("LATEST MESSAGE:", 1)[1].strip()
            plan = PLANS.get(latest)
            return AIMessage(content=json.dumps(plan) if plan else "Sorry, I am not sure.")
        if "inside OnboardMate" in system:
            if isinstance(messages[-1], ToolMessage):
                return AIMessage(content="DONE")
            hints = json.loads(re.search(r"extracted arguments when calling tools: (\{.*\})", system).group(1))
            name = next(iter(hints))
            return AIMessage(content="", tool_calls=[{"name": name, "args": hints[name], "id": "call_1", "type": "tool_call"}])
        if "You are OnboardMate" in system:
            cite = " [S1]" if "[S1]" in last else ""
            data = re.search(r"SYSTEM DATA:\n(.*?)\n\nPOLICY", last, re.DOTALL).group(1)
            prepared = re.search(r"PREPARED REQUEST: (.*)", last)
            missing = re.search(r"MISSING DETAILS:\n(.*?)\n\n", last, re.DOTALL)
            parts = [f"Here is what I found{cite}.", f"DATA<{data[:1500]}>"]
            if prepared:
                parts.append(f"Please review and press Confirm below: {prepared.group(1)}")
            if missing:
                parts.append(f"Could you share: {missing.group(1)}")
            return AIMessage(content=" ".join(parts))
        return AIMessage(content="ok")


class HashEmbeddings(Embeddings):
    """Bag-of-words hashing embeddings: crude but deterministic and meaningful enough for tests."""

    dim = 512

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            if len(tok) < 3:
                continue
            v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % self.dim] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)
