"""REST API for the web client."""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agent import executor
from ..db import Action, AuditEvent, Conversation, Escalation, Message, User, get_db, utcnow
from ..integrations.clients import health as enterprise_health
from ..llm.providers import ollama_health
from ..observability import TraceContext, get_observability
from ..orchestration.agentmesh_adapter import agent_card
from ..rag.store import kb_status
from ..rbac import ROLE_PERMISSIONS, escalation_roles_for, has_permission
from ..security import (CurrentUser, authenticate, create_session, get_current_user, require_permission,
                        revoke_session)

router = APIRouter(prefix="/api")
_conv_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def orchestrator(request: Request):
    return request.app.state.orchestrator


# ============================================================================ auth
class LoginBody(BaseModel):
    username: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=1, max_length=200)


def _me(user: CurrentUser) -> dict:
    return {**user.as_dict(), "permissions": sorted(ROLE_PERMISSIONS.get(user.role, set()))}


@router.post("/auth/login")
def login(body: LoginBody, db: Session = Depends(get_db)) -> dict:
    user = authenticate(db, body.username, body.password)
    token, expires = create_session(db, user)
    cu = CurrentUser(user.id, user.username, user.display_name, user.employee_id, user.role)
    get_observability().audit(TraceContext.for_user(cu), "login", {"role": user.role})
    return {"token": token, "expires_at": expires.isoformat(), "user": _me(cu)}


@router.post("/auth/logout")
def logout(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> dict:
    if authorization.lower().startswith("bearer "):
        revoke_session(db, authorization.split(" ", 1)[1])
    return {"ok": True}


@router.get("/auth/me")
def me(user: CurrentUser = Depends(get_current_user)) -> dict:
    return _me(user)


# ============================================================================ conversations & chat
def _own_conversation(db: Session, conv_id: str, user: CurrentUser) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if not conv or conv.user_id != user.id:
        raise HTTPException(404, "Conversation not found")
    return conv


@router.get("/conversations")
def list_conversations(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    convs = db.scalars(select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc())).all()
    return [{"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat()} for c in convs]


@router.post("/conversations")
def new_conversation(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    conv = Conversation(user_id=user.id)
    db.add(conv)
    db.commit()
    return {"id": conv.id, "title": conv.title, "updated_at": conv.updated_at.isoformat()}


@router.get("/conversations/{conv_id}/messages")
def get_messages(conv_id: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    _own_conversation(db, conv_id, user)
    msgs = db.scalars(select(Message).where(Message.conversation_id == conv_id).order_by(Message.created_at)).all()
    out = []
    for m in msgs:
        meta = m.meta
        if meta.get("action"):  # show the live status of the request card
            a = db.get(Action, meta["action"]["id"])
            if a:
                meta["action"]["status"] = a.status
        out.append({"id": m.id, "role": m.role, "content": m.content, "meta": meta, "feedback": m.feedback,
                    "created_at": m.created_at.isoformat()})
    return out


class ChatBody(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=2000)


def _store_assistant(db: Session, conv_id: str, result) -> Message:
    meta = {"citations": result.citations, "action": result.action, "escalation": result.escalation,
            "outcome": result.outcome, "steps": result.steps, "trace_id": result.trace_id, "trace_url": result.trace_url,
            "intents": [{"intent": i["intent"], "domain": i["domain"]} for i in result.intents]}
    msg = Message(conversation_id=conv_id, role="assistant", content=result.answer, meta_json=json.dumps(meta, default=str))
    db.add(msg)
    conv = db.get(Conversation, conv_id)
    conv.updated_at = utcnow()
    db.commit()
    return msg


@router.post("/chat")
async def chat(body: ChatBody, request: Request, user: CurrentUser = Depends(get_current_user),
               db: Session = Depends(get_db)) -> dict:
    if not has_permission(user.role, "chat"):
        raise HTTPException(403, "Chat not permitted")
    if body.conversation_id:
        conv = _own_conversation(db, body.conversation_id, user)
    else:
        conv = Conversation(user_id=user.id)
        db.add(conv)
        db.commit()
    if conv.title == "New conversation":
        conv.title = body.message.strip()[:60]
    db.add(Message(conversation_id=conv.id, role="user", content=body.message.strip()))
    db.commit()
    lock = _conv_locks[conv.id]
    if lock.locked():
        raise HTTPException(409, "I'm still working on your previous message in this conversation.")
    async with lock:
        result = await orchestrator(request).run_turn(user, conv.id, body.message.strip())
    msg = _store_assistant(db, conv.id, result)
    return {"conversation_id": conv.id, "message_id": msg.id, "title": conv.title, **result.as_dict()}


class DecisionBody(BaseModel):
    confirm: bool


@router.post("/actions/{action_id}/decision")
async def decide_action(action_id: str, body: DecisionBody, request: Request,
                        user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    action = db.get(Action, action_id)
    if not action or action.user_id != user.id:
        raise HTTPException(404, "Request not found")
    if action.status != "awaiting_confirmation":
        raise HTTPException(409, f"This request is {action.status.replace('_', ' ')}")
    async with _conv_locks[action.conversation_id]:
        result = await orchestrator(request).resume(user, action.conversation_id, action_id, body.confirm)
    msg = _store_assistant(db, action.conversation_id, result)
    db.refresh(action)
    return {"message_id": msg.id, "action": executor.action_view(action), **result.as_dict()}


class FeedbackBody(BaseModel):
    rating: int = Field(ge=-1, le=1)
    comment: str = Field("", max_length=500)


@router.post("/messages/{message_id}/feedback")
def feedback(message_id: str, body: FeedbackBody, user: CurrentUser = Depends(get_current_user),
             db: Session = Depends(get_db)) -> dict:
    msg = db.get(Message, message_id)
    if not msg:
        raise HTTPException(404, "Message not found")
    _own_conversation(db, msg.conversation_id, user)
    msg.feedback, msg.feedback_comment = body.rating, body.comment or None
    db.commit()
    get_observability().audit(TraceContext.for_user(user), "feedback", {"message_id": message_id, "rating": body.rating,
                                                 "trace_id": msg.meta.get("trace_id")})
    return {"ok": True}


# ============================================================================ requests, approvals, escalations
def _esc_view(e: Escalation, db: Session, with_user: bool = False) -> dict:
    view = {"id": e.id, "domain": e.domain, "queue": e.assigned_role, "question": e.question, "reason": e.reason,
            "status": e.status, "resolution": e.resolution, "resolved_by": e.resolved_by,
            "conversation_id": e.conversation_id, "trace_id": e.trace_id,
            "created_at": e.created_at.isoformat(), "updated_at": e.updated_at.isoformat()}
    if with_user:
        u = db.get(User, e.user_id)
        view["requester"] = {"name": u.display_name, "employee_id": u.employee_id}
    return view


@router.get("/my/requests")
def my_requests(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    actions = db.scalars(select(Action).where(Action.user_id == user.id, Action.status != "expired")
                         .order_by(Action.created_at.desc())).all()
    escs = db.scalars(select(Escalation).where(Escalation.user_id == user.id).order_by(Escalation.created_at.desc())).all()
    return {"actions": [executor.action_view(a) for a in actions], "escalations": [_esc_view(e, db) for e in escs]}


@router.get("/approvals")
def approvals(user: CurrentUser = Depends(get_current_user)) -> list[dict]:
    return [executor.action_view(a, include_requester=True) for a in executor.pending_for(user)]


@router.get("/approvals/history")
def approval_history(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    done = db.scalars(select(Action).where(Action.decided_by == user.username).order_by(Action.updated_at.desc()).limit(50)).all()
    return [executor.action_view(a, include_requester=True) for a in done]


class ApprovalBody(BaseModel):
    approve: bool
    comment: str = Field("", max_length=500)


@router.post("/approvals/{action_id}/decision")
async def approval_decision(action_id: str, body: ApprovalBody, user: CurrentUser = Depends(get_current_user)) -> dict:
    if not any(has_permission(user.role, p) for p in ("approve:manager", "approve:hr", "approve:payroll")):
        raise HTTPException(403, "Your role cannot approve requests")
    action = await executor.decide(action_id, user, body.approve, body.comment)
    return executor.action_view(action, include_requester=True)


@router.get("/escalations")
def escalations(status: str = "open", user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    queues = escalation_roles_for(user.role)
    if not queues:
        raise HTTPException(403, "Your role does not handle escalations")
    q = select(Escalation).where(Escalation.assigned_role.in_(queues))
    if status != "all":
        q = q.where(Escalation.status == status)
    return [_esc_view(e, db, with_user=True) for e in db.scalars(q.order_by(Escalation.created_at.desc())).all()]


class ResolveBody(BaseModel):
    resolution: str = Field(min_length=3, max_length=2000)


@router.post("/escalations/{esc_id}/resolve")
def resolve_escalation(esc_id: str, body: ResolveBody, user: CurrentUser = Depends(get_current_user),
                       db: Session = Depends(get_db)) -> dict:
    e = db.get(Escalation, esc_id)
    if not e or e.assigned_role not in escalation_roles_for(user.role):
        raise HTTPException(404, "Escalation not found in your queues")
    if e.status != "open":
        raise HTTPException(409, "Already resolved")
    e.status, e.resolution, e.resolved_by, e.updated_at = "resolved", body.resolution, user.username, utcnow()
    db.commit()
    executor.post_message(e.conversation_id, f"**{user.display_name}** ({e.assigned_role.upper()} team) replied to your "
                                             f"question \"{e.question[:120]}\":\n\n{body.resolution}",
                          {"kind": "escalation_reply", "escalation_id": e.id})
    get_observability().audit(TraceContext.for_user(user), "escalation_resolved", {"escalation_id": e.id, "by": user.username})
    return _esc_view(e, db, with_user=True)


# ============================================================================ audit & ops
@router.get("/audit")
def audit(limit: int = 200, event_type: str = "", trace_id: str = "", username: str = "",
          _: CurrentUser = Depends(require_permission("audit:read")), db: Session = Depends(get_db)) -> list[dict]:
    q = select(AuditEvent)
    if event_type:
        q = q.where(AuditEvent.event_type == event_type)
    if trace_id:
        q = q.where(AuditEvent.trace_id == trace_id)
    if username:
        q = q.where(AuditEvent.username == username)
    rows = db.scalars(q.order_by(AuditEvent.id.desc()).limit(min(limit, 1000))).all()
    return [{"id": r.id, "ts": r.ts.isoformat(), "trace_id": r.trace_id, "username": r.username,
             "conversation_id": r.conversation_id, "event_type": r.event_type, "node": r.node,
             "data": json.loads(r.data_json)} for r in rows]


@router.get("/admin/stats")
def stats(_: CurrentUser = Depends(require_permission("audit:read")), db: Session = Depends(get_db)) -> dict:
    """Aggregated, non-identifying usage analytics for spotting knowledge gaps."""
    count = lambda model, *where: db.scalar(select(func.count()).select_from(model).where(*where))  # noqa: E731
    by_status = dict(db.execute(select(Action.status, func.count()).group_by(Action.status)).all())
    by_tool = dict(db.execute(select(Action.tool, func.count()).group_by(Action.tool)).all())
    esc_by_queue = dict(db.execute(select(Escalation.assigned_role, func.count()).group_by(Escalation.assigned_role)).all())
    plans = db.scalars(select(AuditEvent.data_json).where(AuditEvent.event_type == "plan")).all()
    intents: dict[str, int] = defaultdict(int)
    for p in plans:
        for i in json.loads(p).get("intents", []):
            intents[i["intent"]] += 1
    return {"turns": count(AuditEvent, AuditEvent.event_type == "turn_received"),
            "actions_by_status": by_status, "actions_by_tool": by_tool,
            "escalations_by_queue": esc_by_queue, "intents": dict(sorted(intents.items(), key=lambda x: -x[1])),
            "feedback": {"up": count(Message, Message.feedback == 1), "down": count(Message, Message.feedback == -1)}}


@router.get("/health")
async def health() -> dict:
    ollama, enterprise = await asyncio.gather(ollama_health(), enterprise_health())
    return {"status": "ok", "ollama": ollama, "enterprise_apis": enterprise, "knowledge_base": kb_status(),
            "langfuse": get_observability().langfuse_status()}


@router.get("/agentmesh/agent-card")
def get_agent_card(_: CurrentUser = Depends(get_current_user)) -> dict:
    return agent_card()
