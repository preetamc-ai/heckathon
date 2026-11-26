"""Policy and permission checks run by the `validate` node before anything executes.

Rules mirror the policy documents in backend/knowledge so the agent's behaviour
and its cited sources agree. Each check returns blocking errors, non-blocking
warnings and the approval route (who must approve before execution).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from ..integrations.clients import EnterpriseError
from ..rbac import can_use_tool
from .dates import monday_of, today
from .tools import TOOL_MAP, ToolContext

TRANSPORT_ALLOWANCE_CAP = 3000.0


@dataclass
class Outcome:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    requires_approval: bool = False
    approver_role: str | None = None          # manager | hr | payroll
    approver_employee_id: str | None = None   # set for manager approvals
    approval_reason: str | None = None
    policy_refs: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def approval(self, role: str, reason: str, employee_id: str | None = None) -> None:
        self.requires_approval, self.approver_role, self.approval_reason = True, role, reason
        self.approver_employee_id = employee_id

    def as_dict(self) -> dict:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings,
                "requires_approval": self.requires_approval, "approver_role": self.approver_role,
                "approver_employee_id": self.approver_employee_id, "approval_reason": self.approval_reason,
                "policy_refs": self.policy_refs}


def _working_days(start: date, end: date) -> int:
    n, cur = 0, start
    while cur <= end:
        n += cur.weekday() < 5
        cur += timedelta(days=1)
    return n


def _doj(ctx: ToolContext) -> date | None:
    try:
        return date.fromisoformat(ctx.profile.get("date_of_joining", ""))
    except ValueError:
        return None


async def validate_action(tool: str, args: Any, ctx: ToolContext) -> Outcome:
    out = Outcome()
    spec = TOOL_MAP.get(tool)
    if not spec or spec.kind != "write":
        out.errors.append(f"'{tool}' is not an allow-listed action.")
        return out
    if not can_use_tool(ctx.role, tool):
        out.errors.append(f"Your role ({ctx.role}) is not permitted to use '{tool.replace('_', ' ')}'.")
        if ctx.role == "intern" and tool == "submit_transport_allowance_claim":
            out.policy_refs.append("FIN-POL-022")
        return out
    check = _CHECKS.get(tool)
    try:
        if check:
            await check(args, ctx, out)
    except EnterpriseError as exc:
        out.errors.append(f"Could not verify the request because {exc.system} returned: {exc.detail}")
    return out


# ----------------------------------------------------------------------------- HR
async def _apply_leave(a, ctx: ToolContext, out: Outcome) -> None:
    out.policy_refs.append("HR-POL-014")
    start, end = a.start_date, a.end_date or a.start_date
    t = today()
    if end < start:
        out.errors.append("The end date is before the start date.")
        return
    if a.half_day and (start != end or a.leave_type not in ("Casual Leave", "Sick Leave")):
        out.errors.append("Half-day leave is only available for a single day of Casual or Sick Leave.")
    if a.leave_type == "Sick Leave":
        if start < t - timedelta(days=7):
            out.errors.append("Sick Leave can be applied retrospectively for up to 7 days only.")
    elif start < t:
        out.errors.append(f"{a.leave_type} cannot be applied for past dates.")
    days = 0.5 if a.half_day else _working_days(start, end)
    if days == 0:
        out.errors.append("The selected dates fall only on weekends.")
    doj = _doj(ctx)
    if a.leave_type == "Earned Leave":
        if doj and (start - doj).days < 90:
            out.errors.append(f"Earned Leave can be used only after 90 days of service (you reach 90 days on "
                              f"{(doj + timedelta(days=90)):%d %b %Y}). Consider Casual Leave instead.")
        if days > 15:
            out.errors.append("Earned Leave is limited to 15 consecutive working days; longer absences need HR Business Partner approval.")
    if a.leave_type == "Casual Leave" and days > 3:
        out.errors.append("Casual Leave can be taken for a maximum of 3 consecutive days.")
    if a.leave_type == "Optional Holiday":
        hol = await ctx.clients.hrms.holidays(ctx.profile.get("location", "All"))
        optional = {h["holiday_date"] for h in hol["holidays"] if h["kind"] == "Optional"}
        if start.isoformat() not in optional or start != end:
            out.errors.append(f"Optional Holiday must be a single day from the optional list: {', '.join(sorted(optional)) or 'none upcoming'}.")
    balances = await ctx.clients.hrms.leave_balances(ctx.employee_id)
    bal = next((b for b in balances["balances"] if b["leave_type"] == a.leave_type), None)
    if not bal:
        out.errors.append(f"You do not have a {a.leave_type} entitlement.")
    elif days > bal["available"]:
        out.errors.append(f"Insufficient {a.leave_type} balance: this request needs {days:g} day(s), you have {bal['available']:g}.")
    if a.leave_type == "Sick Leave" and days > 2:
        out.warnings.append("Sick Leave of more than 2 days needs a medical certificate uploaded in HRMS within 3 working days of returning.")
    if a.leave_type != "Sick Leave" and start >= t and _working_days(t, start) - 1 < 2:
        out.warnings.append("Planned leave should be applied at least 2 working days in advance; your manager may decline late requests.")
    mgr = ctx.profile.get("manager_id")
    if not mgr:
        out.errors.append("No reporting manager is on record to approve this leave. Contact your HR Business Partner.")
    out.approval("manager", "All leave requires reporting manager approval (Leave Policy).", mgr)


async def _cancel_leave(a, ctx: ToolContext, out: Outcome) -> None:
    reqs = (await ctx.clients.hrms.leave_requests(ctx.employee_id))["requests"]
    req = next((r for r in reqs if r["request_id"] == a.request_id), None)
    if not req:
        out.errors.append(f"Leave request {a.request_id} was not found in your records.")
    elif req["status"].startswith("Cancelled"):
        out.errors.append(f"{a.request_id} is already cancelled.")
    elif date.fromisoformat(req["start_date"]) < today():
        out.errors.append("Leave that has already started can only be changed by your HR Business Partner.")


async def _record_update(a, ctx: ToolContext, out: Outcome) -> None:
    out.approval("hr", "Changes to employee records are verified and approved by HR.")
    out.warnings.append("HR may ask you to upload supporting proof (for example an address proof) in HRMS.")


# ----------------------------------------------------------------------------- Payroll
async def _transport_claim(a, ctx: ToolContext, out: Outcome) -> None:
    out.policy_refs.append("FIN-POL-022")
    t = today()
    month_start = date.fromisoformat(a.month + "-01")
    if month_start >= t.replace(day=1):
        out.errors.append("You can only claim for a completed month (normally the previous month).")
    oldest = (t.replace(day=1) - timedelta(days=1)).replace(day=1)
    for _ in range(2):
        oldest = (oldest - timedelta(days=1)).replace(day=1)
    if month_start < oldest:
        out.errors.append("Claims older than 3 months are not accepted.")
    doj = _doj(ctx)
    cap = TRANSPORT_ALLOWANCE_CAP
    if doj and doj > month_start:
        if doj.strftime("%Y-%m") > a.month:
            out.errors.append("You had not joined yet in the month claimed.")
        else:
            month_end = (month_start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            cap = round(TRANSPORT_ALLOWANCE_CAP * _working_days(doj, month_end) / max(1, _working_days(month_start, month_end)))
    if a.amount > cap:
        out.errors.append(f"The maximum claim for {a.month} is Rs {cap:,.0f}" + (" (prorated from your joining date)." if cap < TRANSPORT_ALLOWANCE_CAP else "."))
    regs = (await ctx.clients.logistics.registrations(ctx.employee_id))["registrations"]
    if any(r["status"] == "Confirmed" and r["effective_from"][:7] <= a.month for r in regs):
        out.errors.append("You were registered for company transport for that month, so the allowance cannot be claimed.")
    out.approval("payroll", "Transport allowance claims are approved by the Payroll team.")


async def _bank_change(a, ctx: ToolContext, out: Outcome) -> None:
    out.approval("payroll", "Bank account changes are sensitive and are verified by Payroll before they take effect.")
    out.warnings.append("Upload a cancelled cheque or bank statement in the Payroll portal so Payroll can verify the account.")
    out.policy_refs.append("FIN-PAY-003")


# ----------------------------------------------------------------------------- Timesheet
async def _log_hours(a, ctx: ToolContext, out: Outcome) -> None:
    out.policy_refs.append("OPS-POL-005")
    if a.work_date > today():
        out.errors.append("Hours cannot be logged for future dates.")
    doj = _doj(ctx)
    if doj and a.work_date < doj:
        out.errors.append("That date is before your date of joining.")
    if a.hours > 12:
        out.errors.append("You can log at most 12 hours on a single day.")
    projects = (await ctx.clients.timesheet.projects(ctx.employee_id))["projects"]
    codes = [p["project_code"] for p in projects]
    if a.project_code not in codes:
        out.errors.append(f"You are not allocated to {a.project_code}. Your project codes: {', '.join(codes)}.")
    week = await ctx.clients.timesheet.week(ctx.employee_id, monday_of(a.work_date).isoformat())
    if week["status"] in ("Submitted", "Approved"):
        out.errors.append(f"That week is already {week['status']}; ask your manager to reopen it for corrections.")
    day_total = sum(e["hours"] for e in week["entries"] if e["work_date"] == a.work_date.isoformat())
    if day_total + a.hours > 12:
        out.errors.append(f"{day_total:g} hours are already logged on {a.work_date:%d %b}; the daily maximum is 12.")


async def _submit_week(a, ctx: ToolContext, out: Outcome) -> None:
    out.policy_refs.append("OPS-POL-005")
    week_start = monday_of(a.week_of or today())
    if week_start > today():
        out.errors.append("You cannot submit a future week.")
        return
    week = await ctx.clients.timesheet.week(ctx.employee_id, week_start.isoformat())
    if week["status"] in ("Submitted", "Approved"):
        out.errors.append(f"The week of {week_start:%d %b} is already {week['status']}.")
    elif week["total_hours"] < 1:
        out.errors.append("This week has no hours logged yet.")
    elif week["total_hours"] < 40:
        out.warnings.append(f"Only {week['total_hours']:g} of the expected 40 hours are logged. Leave and holidays are filled automatically.")


# ----------------------------------------------------------------------------- IT
async def _ticket(a, ctx: ToolContext, out: Outcome) -> None:
    if a.priority == "P1":
        out.warnings.append("For P1 issues (security incident, lost laptop, many users affected) also call the Service Desk on +91 80 4718 4357.")
    if a.category == "Password / Account":
        out.warnings.append("You can reset your password yourself at https://passwordreset.nimbustech.example without waiting for a ticket.")


async def _access(a, ctx: ToolContext, out: Outcome) -> None:
    out.policy_refs.append("IT-SEC-004")
    catalog = (await ctx.clients.itsm.catalog())["applications"]
    app = next((x for x in catalog if x["app_code"] == a.app_code), None)
    if not app:
        out.errors.append(f"'{a.app_code}' is not in the application catalogue. Valid codes: {', '.join(x['app_code'] for x in catalog)}.")
        return
    if app["privileged"]:
        if ctx.role == "intern" or ctx.profile.get("employment_type") in ("Intern", "Contract"):
            out.errors.append(f"{app['name']} is privileged access, which is not granted to interns, trainees or contract staff.")
            return
        out.approval("manager", f"{app['name']} is privileged access: manager approval, then Information Security review (max 90 days).",
                     ctx.profile.get("manager_id"))
    else:
        out.approval("manager", "Application access requires reporting manager approval.", ctx.profile.get("manager_id"))
    existing = (await ctx.clients.itsm.access_requests(ctx.employee_id))["access_requests"]
    if any(r["app_code"] == a.app_code and r["status"] != "Rejected" for r in existing):
        out.errors.append(f"You already have an access request or access for {app['name']}.")


# ----------------------------------------------------------------------------- Learning
async def _enroll(a, ctx: ToolContext, out: Outcome) -> None:
    courses = (await ctx.clients.lms.courses(a.course_code))["courses"]
    if not any(c["course_code"] == a.course_code for c in courses):
        out.errors.append(f"Course {a.course_code} was not found in the catalogue.")
        return
    mine = (await ctx.clients.lms.assignments(ctx.employee_id))["assignments"]
    if any(m["course_code"] == a.course_code for m in mine):
        out.errors.append(f"You are already enrolled in {a.course_code}.")
    overdue = [m["title"] for m in mine if m.get("overdue")]
    if overdue:
        out.warnings.append(f"You have overdue mandatory training ({', '.join(overdue)}); please complete it first.")


# ----------------------------------------------------------------------------- Logistics
async def _transport_register(a, ctx: ToolContext, out: Outcome) -> None:
    out.policy_refs.append("ADM-POL-009")
    routes = (await ctx.clients.logistics.routes(""))["routes"]
    route = next((r for r in routes if r["route_id"] == a.route_id), None)
    if not route:
        out.errors.append(f"Route {a.route_id} does not exist.")
        return
    if ctx.profile.get("location") and route["location"] != ctx.profile["location"]:
        out.errors.append(f"{a.route_id} serves {route['location']}, but your base location is {ctx.profile['location']}.")
    if a.pickup_point not in route["pickup_points"]:
        out.errors.append(f"'{a.pickup_point}' is not on {a.route_id}. Pickup points: {', '.join(route['pickup_points'])}.")
    if a.shift not in route["shifts"]:
        out.errors.append(f"Shift must be one of: {', '.join(route['shifts'])}.")
    if route["seats_available"] <= 0:
        out.errors.append(f"{a.route_id} is full. I can raise a 'Transport wait-list' request instead.")
    if ctx.profile.get("work_mode") == "Remote":
        out.warnings.append("Your work mode is Remote; company transport is meant for employees attending the office.")
    out.warnings.append("A transport recovery of Rs 1,800 per month will be deducted through payroll.")


async def _service_request(a, ctx: ToolContext, out: Outcome) -> None:
    if a.category == "Lost ID card":
        out.warnings.append("A replacement fee of Rs 500 is recovered through payroll for lost ID cards.")


_CHECKS = {
    "apply_leave": _apply_leave, "cancel_leave": _cancel_leave, "request_personal_record_update": _record_update,
    "submit_transport_allowance_claim": _transport_claim, "request_bank_account_change": _bank_change,
    "log_timesheet_hours": _log_hours, "submit_timesheet_week": _submit_week,
    "create_it_ticket": _ticket, "request_application_access": _access,
    "enroll_in_course": _enroll, "register_for_transport": _transport_register,
    "raise_admin_service_request": _service_request,
}
