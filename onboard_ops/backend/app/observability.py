"""Audit logging and Langfuse tracing.

Two layers, so auditability never depends on an external service:

1. Local audit log (always on): every node, tool call, validation decision,
   confirmation and approval is written to the `audit_events` table.
2. Langfuse (optional): when LANGFUSE_PUBLIC_KEY/SECRET_KEY are set, each chat
   turn becomes a Langfuse trace. LangChain/LangGraph spans (LLM calls, nodes,
   tools) arrive through the Langfuse callback handler, and the audit events
   above are mirrored as Langfuse events on the same trace.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from .config import get_settings
from .db import AuditEvent, SessionLocal

log = logging.getLogger("onboardmate.observability")

_SENSITIVE = re.compile(r"\b\d{9,18}\b")  # bank account-like numbers


def redact(value: Any) -> Any:
    """Mask long digit strings (account numbers) before anything is logged."""
    if isinstance(value, str):
        return _SENSITIVE.sub(lambda m: "X" * (len(m.group()) - 4) + m.group()[-4:], value)
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


@dataclass
class TraceContext:
    trace_id: str | None
    user_id: int | None = None
    username: str | None = None
    conversation_id: str | None = None
    langfuse_handler: Any = None
    extra: dict = field(default_factory=dict)

    @classmethod
    def for_user(cls, user) -> "TraceContext":
        """Context for audit events that happen outside a chat turn (login, feedback, resolutions)."""
        return cls(trace_id=None, user_id=user.id, username=user.username)

    @property
    def callbacks(self) -> list:
        return [self.langfuse_handler] if self.langfuse_handler else []


class Observability:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._client = None
        if self.settings.langfuse_enabled:
            try:
                from langfuse import Langfuse

                self._client = Langfuse(public_key=self.settings.langfuse_public_key,
                                        secret_key=self.settings.langfuse_secret_key,
                                        base_url=self.settings.langfuse_host)
                log.info("Langfuse tracing enabled (%s)", self.settings.langfuse_host)
            except Exception as exc:  # pragma: no cover - depends on local setup
                log.warning("Langfuse disabled: %s", exc)
                self._client = None

    @property
    def langfuse_enabled(self) -> bool:
        return self._client is not None

    def langfuse_status(self) -> dict:
        if not self._client:
            return {"enabled": False, "reason": "LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY not set"}
        try:
            return {"enabled": True, "reachable": bool(self._client.auth_check()), "host": self.settings.langfuse_host}
        except Exception as exc:
            return {"enabled": True, "reachable": False, "error": str(exc)[:200]}

    @contextmanager
    def turn(self, *, name: str, user: dict, conversation_id: str, input: Any) -> Iterator[TraceContext]:
        """Wrap one chat turn (or one resume/approval) in a trace."""
        if not self._client:
            yield TraceContext(trace_id=uuid.uuid4().hex, user_id=user.get("id"), username=user.get("username"),
                               conversation_id=conversation_id)
            return
        from langfuse import propagate_attributes
        from langfuse.langchain import CallbackHandler

        with self._client.start_as_current_observation(name=name, as_type="agent", input=redact(input)) as span:
            with propagate_attributes(user_id=user.get("username"), session_id=conversation_id,
                                      tags=["onboardmate", f"role:{user.get('role')}"], trace_name=name):
                ctx = TraceContext(trace_id=self._client.get_current_trace_id() or uuid.uuid4().hex,
                                   user_id=user.get("id"), username=user.get("username"),
                                   conversation_id=conversation_id, langfuse_handler=CallbackHandler())
                try:
                    yield ctx
                finally:
                    try:
                        span.update(output=redact(ctx.extra.get("output")))
                    except Exception:
                        pass
        self._client.flush()

    def audit(self, ctx: TraceContext | None, event_type: str, data: dict | None = None, node: str | None = None) -> None:
        data = redact(data or {})
        with SessionLocal() as db:
            db.add(AuditEvent(trace_id=ctx.trace_id if ctx else None, user_id=ctx.user_id if ctx else None,
                              username=ctx.username if ctx else None,
                              conversation_id=ctx.conversation_id if ctx else None, event_type=event_type,
                              node=node, data_json=json.dumps(data, default=str)[:20000]))
            db.commit()
        if self._client:
            try:
                self._client.create_event(name=f"{event_type}" + (f":{node}" if node else ""), metadata=data)
            except Exception as exc:  # pragma: no cover
                log.debug("Langfuse event failed: %s", exc)

    def trace_url(self, trace_id: str) -> str | None:
        if not self._client:
            return None
        try:
            return self._client.get_trace_url(trace_id=trace_id)
        except Exception:
            return None


_obs: Observability | None = None


def get_observability() -> Observability:
    global _obs
    if _obs is None:
        _obs = Observability()
    return _obs
