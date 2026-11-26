"""The eight orchestration steps of the Onboarding Agent.

receive -> profile_lookup -> decompose -> delegate -> aggregate -> synthesize -> validate -> execute

Every node records an audit event (local SQLite + Langfuse when enabled) and a
short step entry that the web UI shows under each answer.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from contextvars import ContextVar
from datetime import date
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph.message import add_messages
from langgraph.types import interrupt
from pydantic import ValidationError
from sqlalchemy import select

from ..config import get_settings
from ..db import Action, Escalation, SessionLocal, utcnow
from ..integrations.clients import EnterpriseError, get_clients
from ..llm.providers import get_chat_model
from ..observability import TraceContext, get_observability
from ..rag.store import KnowledgeBase
from ..rbac import can_use_tool
from . import classifier
from .dates import today
from .executor import describe_result, execute_action
from .prompts import (DECOMPOSE_SYSTEM, DOMAIN_AGENT_SYSTEM, SPECIAL_INTENTS, SYNTHESIZE_SYSTEM, domain_label,
                      intent_catalog)
from .rules import validate_action
from .tools import TOOL_MAP, ToolContext

current_trace: ContextVar[TraceContext | None] = ContextVar("current_trace", default=None)

ESCALATION_QUEUES = {"hr": "hr", "payroll": "payroll", "it": "it", "timesheet": "general", "learning": "general",
                     "logistics": "general", "knowledge": "general"}
QUEUE_LABELS = {"hr": "HR (People Operations)", "payroll": "Payroll", "it": "IT Service Desk", "general": "Employee Support"}


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    user: dict
    conversation_id: str
    query: str
    profile: dict
    plan: dict
    tool_results: list[dict]
    proposed: list[dict]
    context_docs: list[dict]
    answer: str
    citations: list[dict]
    action: dict | None
    escalation: dict | None
    outcome: dict | None
    steps: list[dict]


# ----------------------------------------------------------------------------- helpers
def _audit(event: str, data: dict | None = None, node: str | None = None) -> None:
    get_observability().audit(current_trace.get(), event, data, node)


def _step(state: AgentState, node: str, label: str, detail: str = "", started: float | None = None) -> list[dict]:
    entry = {"node": node, "label": label, "detail": detail}
    if started is not None:
        entry["ms"] = int((time.perf_counter() - started) * 1000)
    return [*(state.get("steps") or []), entry]


def _ctx(state: AgentState) -> ToolContext:
    user = state["user"]
    return ToolContext(employee_id=user["employee_id"], role=user["role"], profile=state.get("profile") or {},
                       clients=get_clients())


def _history(state: AgentState, n: int = 6) -> str:
    msgs = [m for m in state.get("messages", []) if isinstance(m, (HumanMessage, AIMessage)) and m.content][:-1][-n:]
    return "\n".join(f"{'Employee' if isinstance(m, HumanMessage) else 'OnboardMate'}: {str(m.content)[:400]}" for m in msgs) or "(none)"


def _jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str))


def _parse_json(text: str) -> dict | None:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group())
    except json.JSONDecodeError:
        return None


async def _run_read_tool(name: str, args: Any, ctx: ToolContext) -> dict:
    spec = TOOL_MAP[name]
    started = time.perf_counter()
    if not can_use_tool(ctx.role, name):
        res = {"tool": name, "domain": spec.domain, "ok": False, "error": f"Not permitted for role {ctx.role}"}
    else:
        try:
            data = await spec.run(ctx, args)
            res = {"tool": name, "domain": spec.domain, "ok": True, "data": _jsonable(data)}
        except EnterpriseError as exc:
            res = {"tool": name, "domain": spec.domain, "ok": False, "error": exc.detail, "status": exc.status}
        except FileNotFoundError as exc:
            res = {"tool": name, "domain": spec.domain, "ok": False, "error": str(exc), "status": 503}
    res["args"] = _jsonable(args.model_dump()) if hasattr(args, "model_dump") else {}
    _audit("tool_call", {"tool": name, "args": res["args"], "ok": res["ok"], "error": res.get("error"),
                         "ms": int((time.perf_counter() - started) * 1000)}, node="delegate")
    return res


# ----------------------------------------------------------------------------- 1. receive
async def receive(state: AgentState) -> dict:
    t0 = time.perf_counter()
    query = str(state["messages"][-1].content).strip()[:2000]
    conv = state["conversation_id"]
    with SessionLocal() as db:  # a new message supersedes any unconfirmed request in this conversation
        stale = db.scalars(select(Action).where(Action.conversation_id == conv, Action.status == "awaiting_confirmation")).all()
        for a in stale:
            a.status, a.updated_at = "expired", utcnow()
        db.commit()
    suspicious = bool(re.search(r"ignore (all|previous|the above) instructions|system prompt|you are now", query, re.I))
    _audit("turn_received", {"query": query, "expired_actions": [a.id for a in stale], "injection_suspected": suspicious}, "receive")
    reset = {"query": query, "plan": {}, "tool_results": [], "proposed": [], "context_docs": [], "answer": "",
             "citations": [], "action": None, "escalation": None, "outcome": None, "steps": []}
    return {**reset, "steps": _step(reset, "receive", "Received request", f"{len(query)} characters", t0)}


# ----------------------------------------------------------------------------- 2. profile_lookup
async def profile_lookup(state: AgentState) -> dict:
    t0 = time.perf_counter()
    user = state["user"]
    try:
        emp = await get_clients().hrms.get_employee(user["employee_id"])
        doj = date.fromisoformat(emp["date_of_joining"])
        profile = {  # data minimisation: only what the agent needs for context
            "name": f"{emp['first_name']} {emp['last_name']}", "first_name": emp["first_name"],
            "employee_id": emp["employee_id"], "designation": emp["designation"], "department": emp["department"],
            "location": emp["location"], "office": emp["office"], "work_mode": emp["work_mode"],
            "date_of_joining": emp["date_of_joining"], "days_since_joining": (today() - doj).days,
            "employment_type": emp["employment_type"], "probation_end": emp["probation_end"],
            "manager_id": emp["manager_id"],
            "manager_name": f"{emp['manager']['first_name']} {emp['manager']['last_name']}" if emp.get("manager") else None,
            "hr_partner_name": f"{emp['hr_partner']['first_name']} {emp['hr_partner']['last_name']}" if emp.get("hr_partner") else None,
            "access_role": user["role"],
        }
        detail = f"{profile['name']}, {profile['designation']}, day {profile['days_since_joining']}"
    except EnterpriseError as exc:
        profile = {"name": user["display_name"], "first_name": user["display_name"].split()[0],
                   "employee_id": user["employee_id"], "access_role": user["role"], "profile_error": exc.detail}
        detail = f"HRMS unavailable: {exc.detail}"
    _audit("profile_lookup", {"employee_id": user["employee_id"], "ok": "profile_error" not in profile}, "profile_lookup")
    return {"profile": profile, "steps": _step(state, "profile_lookup", "Loaded employee context", detail, t0)}


# ----------------------------------------------------------------------------- 3. decompose
def _build_intent(name: str, raw_args: dict, domain_hint: str | None, query: str) -> dict:
    if name in SPECIAL_INTENTS:
        domain = domain_hint if domain_hint in ESCALATION_QUEUES else classifier.guess_domain(query)
        return {"intent": name, "domain": domain, "kind": "special", "args": {}, "missing": [], "invalid": {}}
    spec = TOOL_MAP[name]
    raw_args = {k: v for k, v in (raw_args or {}).items() if v not in (None, "", [], {}) and k in spec.args_model.model_fields}
    missing, invalid = [], {}
    try:
        spec.args_model.model_validate(raw_args)
    except ValidationError as exc:
        for err in exc.errors():
            field = str(err["loc"][0]) if err["loc"] else "?"
            if err["type"] == "missing":
                missing.append(field)
            else:
                invalid[field] = err["msg"].replace("Value error, ", "")
    return {"intent": name, "domain": spec.domain, "kind": spec.kind, "args": _jsonable(raw_args),
            "missing": missing, "invalid": invalid}


async def decompose(state: AgentState) -> dict:
    t0 = time.perf_counter()
    query = state["query"]
    t = today()
    system = DECOMPOSE_SYSTEM.format(catalog=intent_catalog())
    human = (f"TODAY: {t.isoformat()} ({t:%A})\nEMPLOYEE LOCATION: {state['profile'].get('location', 'unknown')}\n"
             f"RECENT CONVERSATION:\n{_history(state)}\n\nLATEST MESSAGE: {query}")
    source, parsed = "llm", None
    try:
        reply = await get_chat_model(json_mode=True).ainvoke([SystemMessage(system), HumanMessage(human)])
        parsed = _parse_json(str(reply.content))
    except Exception as exc:
        _audit("llm_error", {"node": "decompose", "error": str(exc)[:300]}, "decompose")
    intents: list[dict] = []
    if parsed:
        for item in (parsed.get("intents") or [])[:2]:
            name = str(item.get("intent", "")).strip()
            if name in TOOL_MAP and name != "search_policies" or name in SPECIAL_INTENTS:
                intents.append(_build_intent(name, item.get("arguments") or {}, item.get("domain"), query))
    if not intents:
        source = "keyword-fallback"
        intents = [_build_intent(n, {}, None, query) for n in classifier.classify(query)]
    needs_human = bool(parsed and parsed.get("needs_human")) or any(i["intent"] == "human_handoff" for i in intents)
    plan = {"intents": intents, "needs_human": needs_human, "source": source}
    _audit("plan", plan, "decompose")
    detail = "; ".join(f"{i['intent']}" + (f" (missing: {', '.join(i['missing'])})" if i["missing"] else "") for i in intents)
    return {"plan": plan, "steps": _step(state, "decompose", "Identified intent", f"{detail} [{source}]", t0)}


# ----------------------------------------------------------------------------- 4. delegate
async def delegate(state: AgentState) -> dict:
    t0 = time.perf_counter()
    settings = get_settings()
    ctx = _ctx(state)
    plan = state["plan"]
    tool_intents = [i for i in plan["intents"] if i["kind"] in ("read", "write")]
    results: list[dict] = []
    proposed: list[dict] = []
    called: set[str] = set()
    agents_used: list[str] = []

    async def handle_call(name: str, args_in: dict, domain_intents: dict[str, dict]) -> str:
        spec = TOOL_MAP.get(name)
        if not spec or (name not in domain_intents and name != "search_policies"):
            _audit("tool_blocked", {"tool": name, "reason": "not in plan allow-list"}, "delegate")
            return "This tool is not allowed for this request."
        planned = domain_intents.get(name, {})
        merged = {**{k: v for k, v in (args_in or {}).items() if v not in (None, "")}, **planned.get("args", {})}
        try:
            args = spec.args_model.model_validate(merged)
        except ValidationError as exc:
            return f"Invalid arguments: {exc.errors()[0]['msg']}"
        called.add(name)
        if spec.kind == "write":
            if planned.get("missing") or planned.get("invalid"):
                return "Missing details; ask the employee."
            if not any(p["tool"] == name for p in proposed):
                proposed.append({"tool": name, "domain": spec.domain, "args": _jsonable(args.model_dump())})
            return "Request prepared. It will be validated and shown to the employee for confirmation."
        res = await _run_read_tool(name, args, ctx)
        results.append(res)
        return json.dumps(res.get("data") if res["ok"] else {"error": res["error"]}, default=str)[:3000]

    by_domain: dict[str, dict[str, dict]] = {}
    for i in tool_intents:
        by_domain.setdefault(i["domain"], {})[i["intent"]] = i

    if settings.delegate_mode == "llm":
        for domain, domain_intents in by_domain.items():
            agents_used.append(domain_label(domain))
            ready = {n: i for n, i in domain_intents.items() if not i["missing"] and not i["invalid"]}
            if not ready:
                continue
            specs = [TOOL_MAP[n] for n in ready] + [TOOL_MAP["search_policies"]]
            hints = json.dumps({n: i["args"] for n, i in ready.items()}, default=str)
            msgs: list = [SystemMessage(DOMAIN_AGENT_SYSTEM.format(agent=domain_label(domain), today=today().isoformat(), hints=hints)),
                          HumanMessage(state["query"])]
            try:
                model = get_chat_model().bind_tools([s.schema() for s in specs])
                for _ in range(settings.max_tool_iterations):
                    reply = await model.ainvoke(msgs)
                    calls = getattr(reply, "tool_calls", None) or []
                    if not calls:
                        break
                    msgs.append(reply)
                    for call in calls:
                        content = await handle_call(call["name"], call.get("args") or {}, ready)
                        msgs.append(ToolMessage(content=content, tool_call_id=call.get("id") or call["name"]))
            except Exception as exc:
                _audit("llm_error", {"node": "delegate", "domain": domain, "error": str(exc)[:300]}, "delegate")
    else:
        agents_used = [domain_label(d) for d in by_domain]

    # Deterministic completion: every planned, fully specified tool runs even if the model skipped it.
    fallback = []
    for domain_intents in by_domain.values():
        for name, intent in domain_intents.items():
            if name not in called and not intent["missing"] and not intent["invalid"]:
                fallback.append(name)
                await handle_call(name, intent["args"], domain_intents)

    detail = f"{', '.join(agents_used) or 'no domain agent'}: " + \
             (", ".join(r["tool"] + ("" if r["ok"] else " (failed)") for r in results) or "no lookups") + \
             (f"; prepared {', '.join(p['tool'] for p in proposed)}" if proposed else "") + \
             (f"; fallback for {', '.join(fallback)}" if fallback and settings.delegate_mode == "llm" else "")
    return {"tool_results": results, "proposed": proposed,
            "steps": _step(state, "delegate", "Delegated to domain agents", detail, t0)}


# ----------------------------------------------------------------------------- 5. aggregate
async def aggregate(state: AgentState) -> dict:
    t0 = time.perf_counter()
    intents = state["plan"]["intents"]
    docs: list[dict] = []
    for r in state["tool_results"]:
        if r["tool"] == "search_policies" and r["ok"]:
            docs.extend(r["data"]["results"])
    need_rag = any(i["intent"] == "policy_question" for i in intents) or bool(state["proposed"]) or \
        any(i["kind"] == "write" for i in intents)
    if need_rag and not docs:
        try:
            docs = await asyncio.to_thread(KnowledgeBase.get().search, state["query"])
            _audit("retrieval", {"query": state["query"], "hits": [(d["doc_id"], d["section"], d["score"]) for d in docs]}, "aggregate")
        except Exception as exc:
            _audit("retrieval_error", {"error": str(exc)[:300]}, "aggregate")
    seen, unique = set(), []
    for d in sorted(docs, key=lambda x: -x["score"]):
        if d["chunk_id"] not in seen:
            seen.add(d["chunk_id"])
            unique.append(d)
    unique = unique[:5]
    for n, d in enumerate(unique, 1):
        d["label"] = f"S{n}"
    ok = sum(r["ok"] for r in state["tool_results"] if r["tool"] != "search_policies")
    detail = f"{ok} system result(s), {len(unique)} policy excerpt(s)"
    return {"context_docs": unique, "steps": _step(state, "aggregate", "Aggregated results", detail, t0)}


# ----------------------------------------------------------------------------- 6. synthesize
def _missing_text(intents: list[dict]) -> str:
    lines = []
    for i in intents:
        if i["kind"] == "write" and (i["missing"] or i["invalid"]):
            spec = TOOL_MAP[i["intent"]]
            fields = spec.args_model.model_fields
            for f in i["missing"]:
                lines.append(f"- {f}: {fields[f].description or f}")
            for f, msg in i["invalid"].items():
                lines.append(f"- {f} is invalid ({msg})")
    return "\n".join(lines)


async def synthesize(state: AgentState) -> dict:
    t0 = time.perf_counter()
    intents = state["plan"]["intents"]
    names = {i["intent"] for i in intents}
    profile = state["profile"]
    first = profile.get("first_name", "there")
    if names <= {"out_of_scope"}:
        answer = (f"Sorry {first}, I can only help with work topics at Nimbus: HR and leave, payroll, timesheets, "
                  "IT support, learning and logistics. What can I help you with?")
        return {"answer": answer, "citations": [], "steps": _step(state, "synthesize", "Composed reply", "out of scope", t0)}
    if names <= {"human_handoff"}:
        return {"answer": "", "citations": [], "steps": _step(state, "synthesize", "Composed reply", "handoff requested", t0)}

    data_lines = []
    for r in state["tool_results"]:
        if r["tool"] == "search_policies":
            continue
        payload = r["data"] if r["ok"] else {"error": r["error"]}
        data_lines.append(f"## {r['tool']}\n{json.dumps(payload, default=str)[:2500]}")
    excerpts = "\n\n".join(f"[{d['label']}] {d['title']} > {d['section']}\n{d['text'][:1200]}" for d in state["context_docs"])
    prepared = ""
    for p in state["proposed"][:1]:
        spec = TOOL_MAP[p["tool"]]
        prepared = spec.summarize(spec.args_model.model_validate(p["args"])) if spec.summarize else p["tool"]
    missing = _missing_text(intents)
    safe_profile = {k: profile.get(k) for k in ("first_name", "designation", "location", "work_mode", "date_of_joining",
                                                  "days_since_joining", "employment_type", "manager_name", "hr_partner_name")}
    t = today()
    human = (f"TODAY: {t.isoformat()} ({t:%A})\nEMPLOYEE: {json.dumps(safe_profile)}\n"
             f"RECENT CONVERSATION:\n{_history(state, 4)}\n\nQUESTION: {state['query']}\n\n"
             f"SYSTEM DATA:\n{chr(10).join(data_lines) or '(none)'}\n\n"
             f"POLICY EXCERPTS:\n{excerpts or '(none)'}\n\n"
             + (f"PREPARED REQUEST: {prepared}\n\n" if prepared else "")
             + (f"MISSING DETAILS:\n{missing}\n\n" if missing else "")
             + "Write the reply now.")
    try:
        reply = await get_chat_model().ainvoke([SystemMessage(SYNTHESIZE_SYSTEM), HumanMessage(human)])
        answer = str(reply.content).strip()
    except Exception as exc:
        _audit("llm_error", {"node": "synthesize", "error": str(exc)[:300]}, "synthesize")
        answer = ""
    if not answer:
        answer = "I gathered the information below but could not compose a full answer right now." if data_lines else ""
    used = set(re.findall(r"\[(S\d+)\]", answer))
    valid = {d["label"] for d in state["context_docs"]}
    for bad in used - valid:  # strip citations that point to nothing
        answer = answer.replace(f"[{bad}]", "")
    citations = [{"label": d["label"], "doc_id": d["doc_id"], "title": d["title"], "section": d["section"],
                  "source_file": d["source_file"], "score": d["score"], "excerpt": d["text"][:400], "cited": d["label"] in used}
                 for d in state["context_docs"] if d["label"] in used or not used]
    return {"answer": answer, "citations": citations,
            "steps": _step(state, "synthesize", "Composed grounded answer", f"{len(answer)} chars, {len(used & valid)} citation(s)", t0)}


# ----------------------------------------------------------------------------- 7. validate
def _create_escalation(state: AgentState, domain: str, reason: str) -> dict:
    queue = ESCALATION_QUEUES.get(domain, "general")
    tctx = current_trace.get()
    with SessionLocal() as db:
        esc = Escalation(conversation_id=state["conversation_id"], user_id=state["user"]["id"],
                         employee_id=state["user"]["employee_id"], domain=domain, assigned_role=queue,
                         question=state["query"], reason=reason, trace_id=tctx.trace_id if tctx else None)
        db.add(esc)
        db.commit()
        db.refresh(esc)
    _audit("escalated", {"escalation_id": esc.id, "queue": queue, "reason": reason}, "validate")
    return {"id": esc.id, "queue": queue, "team": QUEUE_LABELS[queue], "reason": reason}


async def validate(state: AgentState) -> dict:
    t0 = time.perf_counter()
    plan = state["plan"]
    intents = plan["intents"]
    answer = state["answer"]
    action, escalation, notes = None, None, []
    ctx = _ctx(state)

    # --- (a) policy / permission check on prepared actions -------------------------------------
    proposed = state["proposed"]
    if proposed:
        p = proposed[0]
        spec = TOOL_MAP[p["tool"]]
        args = spec.args_model.model_validate(p["args"])
        outcome = await validate_action(p["tool"], args, ctx)
        _audit("validation", {"tool": p["tool"], "args": p["args"], **outcome.as_dict()}, "validate")
        if outcome.ok:
            summary = spec.summarize(args) if spec.summarize else p["tool"]
            tctx = current_trace.get()
            with SessionLocal() as db:
                row = Action(conversation_id=state["conversation_id"], user_id=state["user"]["id"],
                             employee_id=state["user"]["employee_id"], tool=p["tool"], domain=p["domain"],
                             args_json=json.dumps(p["args"]), summary=summary, status="awaiting_confirmation",
                             requires_approval=outcome.requires_approval, approval_reason=outcome.approval_reason,
                             approver_role=outcome.approver_role, approver_employee_id=outcome.approver_employee_id,
                             trace_id=tctx.trace_id if tctx else None)
                db.add(row)
                db.commit()
                db.refresh(row)
            approver = None
            if outcome.approver_role == "manager":
                approver = state["profile"].get("manager_name") or "your reporting manager"
            elif outcome.approver_role:
                approver = {"hr": "HR (People Operations)", "payroll": "the Payroll team"}[outcome.approver_role]
            action = {"id": row.id, "tool": p["tool"], "domain": p["domain"], "summary": summary,
                      "requires_approval": outcome.requires_approval, "approver": approver,
                      "approval_reason": outcome.approval_reason, "warnings": outcome.warnings, "status": "awaiting_confirmation"}
        else:
            answer = (f"I couldn't prepare this request: **{spec.summarize(args) if spec.summarize else p['tool']}**\n\n"
                      + "\n".join(f"- {e}" for e in outcome.errors)
                      + "\n\nLet me know if you'd like to change the details.")
            notes.append("blocked: " + "; ".join(outcome.errors))
        if len(proposed) > 1:
            answer += f"\n\nI handle one request at a time. Ask me again for: {', '.join(x['tool'].replace('_', ' ') for x in proposed[1:])}."

    # --- (b) confidence / grounding check -> abstain and escalate ------------------------------
    lookups = [r for r in state["tool_results"] if r["tool"] != "search_policies"]
    system_down = lookups and all(not r["ok"] and r.get("status", 0) >= 500 for r in lookups)
    policy_only = [i for i in intents if i["intent"] == "policy_question"]
    reason = None
    if plan.get("needs_human"):
        reason = "Employee asked to speak to a person."
    elif system_down:
        reason = "Enterprise system unavailable: " + "; ".join(r["error"] for r in lookups)
    elif policy_only and len(policy_only) == len(intents) and not state["context_docs"]:
        reason = "No approved policy source met the confidence threshold."
    elif not answer.strip() and not action:
        reason = "The assistant could not produce a grounded answer."
    if reason:
        domain = (policy_only or intents or [{"domain": "knowledge"}])[0]["domain"]
        escalation = _create_escalation(state, domain, reason)
        lead = "" if plan.get("needs_human") else (
            "I couldn't reach the system needed for this, so I won't guess. " if system_down else
            "I couldn't find this in the approved policies, so I won't guess. ")
        answer = (f"{lead}I've passed your question to the **{escalation['team']}** team "
                  f"(reference `{escalation['id']}`). They'll reply to you, and you can track it under My Requests.")
        notes.append(f"escalated to {escalation['queue']}")

    detail = ("action ready for confirmation" if action else "no action") + (f"; {'; '.join(notes)}" if notes else "")
    return {"answer": answer, "action": action, "escalation": escalation,
            "messages": [AIMessage(content=answer)],
            "steps": _step(state, "validate", "Policy & permission check", detail, t0)}


# ----------------------------------------------------------------------------- 8. execute
async def execute(state: AgentState) -> dict:
    action = state.get("action")
    if not action:
        return {"steps": _step(state, "execute", "Nothing to execute", "read-only turn")}
    decision = interrupt({"type": "confirmation", "action": action})  # pauses here until the employee decides
    t0 = time.perf_counter()
    confirmed = bool(decision.get("confirm")) and decision.get("action_id") == action["id"]
    with SessionLocal() as db:
        row = db.get(Action, action["id"])
        if row.status != "awaiting_confirmation":
            confirmed = False
            message = "This request is no longer pending, so nothing was submitted."
        elif not confirmed:
            row.status, row.updated_at = "cancelled", utcnow()
            message = "Okay, I've cancelled that request. Nothing was submitted."
        db.commit()
    _audit("employee_decision", {"action_id": action["id"], "confirmed": confirmed}, "execute")
    if not confirmed:
        outcome = {"status": "cancelled", "message": message}
    else:
        spec = TOOL_MAP[action["tool"]]
        recheck = await validate_action(action["tool"], spec.args_model.model_validate(json.loads(row.args_json)), _ctx(state))
        if not recheck.ok:
            with SessionLocal() as db:
                r = db.get(Action, action["id"])
                r.status, r.error, r.updated_at = "failed", "; ".join(recheck.errors), utcnow()
                db.commit()
            outcome = {"status": "failed", "message": "Things changed since I prepared this, so I didn't submit it:\n"
                                                      + "\n".join(f"- {e}" for e in recheck.errors)}
        elif action["requires_approval"]:
            with SessionLocal() as db:
                r = db.get(Action, action["id"])
                r.status, r.updated_at = "awaiting_approval", utcnow()
                db.commit()
            outcome = {"status": "awaiting_approval",
                       "message": f"Thanks - I've sent \"{action['summary']}\" to {action['approver']} for approval. "
                                  "Nothing changes in the system until they approve; I'll post the outcome here and in My Requests."}
            _audit("approval_requested", {"action_id": action["id"], "approver": action["approver"]}, "execute")
        else:
            row = await execute_action(action["id"])
            if row.status == "executed":
                outcome = {"status": "executed", "result": json.loads(row.result_json),
                           "message": f"Done - {action['summary']}. " + describe_result(row.tool, json.loads(row.result_json)) + "."}
            else:
                outcome = {"status": "failed", "message": f"The system rejected the request: {row.error}"}
            _audit("action_executed" if row.status == "executed" else "action_failed",
                   {"action_id": action["id"], "tool": row.tool, "result": row.result_json, "error": row.error}, "execute")
    return {"outcome": outcome, "messages": [AIMessage(content=outcome["message"])],
            "steps": _step(state, "execute", "Executed after confirmation" if confirmed else "Not executed", outcome["status"], t0)}
