"""Execution of confirmed actions and the human approval workflow.

Only this module calls enterprise write APIs, and only for actions that:
  1. passed the validate node (RBAC + policy rules),
  2. were confirmed by the employee, and
  3. when required, were approved by an authorised human (never by the AI).
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from ..db import Action, Conversation, Message, SessionLocal, User, utcnow
from ..integrations.clients import EnterpriseError, get_clients
from ..observability import get_observability, redact
from ..rbac import has_permission
from ..security import CurrentUser
from .tools import TOOL_MAP, ToolContext

REF_KEYS = ("request_id", "ticket_id", "claim_id", "registration_id", "course_code")


def describe_result(tool: str, result: dict) -> str:
    ref = next((result[k] for k in REF_KEYS if result.get(k)), None)
    status = result.get("status", "Done")
    parts = [f"Reference **{ref}**" if ref else None, f"status: {status}"]
    extra = {"apply_leave": f"{result.get('days', '')} day(s) of {result.get('leave_type', 'leave')}",
             "create_it_ticket": f"assigned to {result.get('assignment_group')}, target resolution {result.get('resolution_sla')}",
             "register_for_transport": f"effective from {result.get('effective_from')}. {result.get('note', '')}",
             "request_application_access": f"{result.get('application')}; {result.get('expected_fulfilment', '')}",
             "submit_timesheet_week": result.get("warning") or f"{result.get('total_hours')} hours submitted",
             "log_timesheet_hours": f"{result.get('day_total')} hours now logged on {result.get('work_date')}",
             "enroll_in_course": f"start here: {result.get('launch_url')}",
             "cancel_leave": f"{result.get('days_restored')} day(s) returned to your balance",
             }.get(tool)
    return ", ".join(p for p in parts + [extra] if p)


async def execute_action(action_id: str, approved_by: str | None = None) -> Action:
    """Call the enterprise API for an action and record the outcome."""
    with SessionLocal() as db:
        action = db.get(Action, action_id)
        spec = TOOL_MAP[action.tool]
        user = db.get(User, action.user_id)
        args = spec.args_model.model_validate(action.args)
        ctx = ToolContext(employee_id=action.employee_id, role=user.role, profile={}, clients=get_clients(),
                          approved_by=approved_by)
        try:
            result = await spec.run(ctx, args)
            action.status = "executed"
            action.result_json = json.dumps(result, default=str)
            action.error = None
        except EnterpriseError as exc:
            action.status = "failed"
            action.error = exc.detail
        except Exception as exc:  # pragma: no cover - defensive
            action.status = "failed"
            action.error = f"Unexpected error: {exc.__class__.__name__}"
        action.updated_at = utcnow()
        db.commit()
        db.refresh(action)
        return action


def outcome_message(action: Action) -> str:
    if action.status == "executed":
        return f"Done - {action.summary}. " + describe_result(action.tool, json.loads(action.result_json or "{}")) + "."
    if action.status == "failed":
        return f"I couldn't complete \"{action.summary}\": {action.error}"
    return action.status


def post_message(conversation_id: str, content: str, meta: dict[str, Any]) -> None:
    with SessionLocal() as db:
        db.add(Message(conversation_id=conversation_id, role="assistant", content=content, meta_json=json.dumps(meta, default=str)))
        conv = db.get(Conversation, conversation_id)
        if conv:
            conv.updated_at = utcnow()
        db.commit()


def can_decide(approver: CurrentUser, action: Action) -> bool:
    if approver.employee_id == action.employee_id:
        return False  # no self-approval, even for admins
    if approver.role == "admin":
        return True
    if action.approver_role == "manager":
        return has_permission(approver.role, "approve:manager") and approver.employee_id == action.approver_employee_id
    return has_permission(approver.role, f"approve:{action.approver_role}")


def pending_for(approver: CurrentUser) -> list[Action]:
    with SessionLocal() as db:
        items = db.scalars(select(Action).where(Action.status == "awaiting_approval").order_by(Action.created_at)).all()
        return [a for a in items if can_decide(approver, a)]


async def decide(action_id: str, approver: CurrentUser, approve: bool, comment: str = "") -> Action:
    obs = get_observability()
    with SessionLocal() as db:
        action = db.get(Action, action_id)
        if not action or action.status != "awaiting_approval":
            raise HTTPException(404, "No pending approval with that ID")
        if not can_decide(approver, action):
            raise HTTPException(403, "You are not the authorised approver for this request")
        requester = db.get(User, action.user_id)
        action.decided_by = approver.username
        action.decision_comment = comment or None
        action.updated_at = utcnow()
        if not approve:
            action.status = "rejected"
        db.commit()

    with obs.turn(name="approval-decision", user=approver.as_dict(), conversation_id=action.conversation_id,
                  input={"action_id": action_id, "approve": approve}) as ctx:
        obs.audit(ctx, "approval_decision", {"action_id": action_id, "tool": action.tool, "approved": approve,
                                             "approver": approver.username, "approver_role": approver.role,
                                             "requester": requester.username, "comment": comment})
        if approve:
            action = await execute_action(action_id, approved_by=approver.employee_id)
            obs.audit(ctx, "action_executed" if action.status == "executed" else "action_failed",
                      {"action_id": action_id, "tool": action.tool, "result": redact(action.result_json), "error": action.error})
            text = f"{approver.display_name} approved your request. " + outcome_message(action)
        else:
            text = (f"{approver.display_name} declined your request \"{action.summary}\"."
                    + (f" Comment: {comment}" if comment else ""))
        ctx.extra["output"] = text
    post_message(action.conversation_id, text, {"kind": "approval_update", "action_id": action_id, "status": action.status})
    return action


def action_view(a: Action, include_requester: bool = False) -> dict:
    view = {"id": a.id, "tool": a.tool, "domain": a.domain, "summary": a.summary, "status": a.status,
            "requires_approval": a.requires_approval, "approver_role": a.approver_role,
            "approval_reason": a.approval_reason, "decided_by": a.decided_by, "decision_comment": a.decision_comment,
            "conversation_id": a.conversation_id, "error": a.error,
            "result": redact(json.loads(a.result_json)) if a.result_json else None,
            "created_at": a.created_at.isoformat(), "updated_at": a.updated_at.isoformat()}
    if include_requester:
        with SessionLocal() as db:
            u = db.get(User, a.user_id)
            view["requester"] = {"name": u.display_name, "employee_id": u.employee_id, "role": u.role}
    return view
