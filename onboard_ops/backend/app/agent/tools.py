"""Tool catalogue for the Onboarding Agent.

The six domain toolsets (HR, Payroll, Timesheet, IT Support, Learning, Logistics)
are the "specialised agents" from the architecture diagram. Each tool declares:
  - domain and kind ("read" runs immediately, "write" becomes a proposed action
    that must pass validation, employee confirmation and, where required, human
    approval before it is executed),
  - a pydantic argument schema (validated before any call),
  - the adapter call, which always uses the employee ID from the authenticated
    session and never from model output.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field, field_validator

from ..integrations.clients import EnterpriseClients
from ..rag.store import KnowledgeBase
from .dates import monday_of, parse_date, parse_month, today

Domain = Literal["hr", "payroll", "timesheet", "it", "learning", "logistics", "knowledge"]

DOMAIN_LABELS = {"hr": "HR Agent", "payroll": "Payroll Agent", "timesheet": "Timesheet Agent",
                 "it": "IT Support Agent", "learning": "Learning Agent", "logistics": "Logistics Agent",
                 "knowledge": "Knowledge (RAG)"}

LEAVE_TYPES = ["Casual Leave", "Sick Leave", "Earned Leave", "Optional Holiday", "Compensatory Off"]
_LEAVE_ALIASES = {"cl": "Casual Leave", "casual": "Casual Leave", "sl": "Sick Leave", "sick": "Sick Leave",
                  "medical": "Sick Leave", "el": "Earned Leave", "earned": "Earned Leave", "privilege": "Earned Leave",
                  "pl": "Earned Leave", "annual": "Earned Leave", "vacation": "Earned Leave",
                  "optional": "Optional Holiday", "oh": "Optional Holiday", "comp": "Compensatory Off",
                  "compensatory": "Compensatory Off"}
TICKET_CATEGORIES = ["Network / VPN", "Email / Outlook", "Hardware", "Software Installation",
                     "Password / Account", "Access", "Other"]
SERVICE_CATEGORIES = ["Desk / Seating", "Locker", "Parking", "Transport wait-list", "Lost ID card", "Stationery", "Other"]


def _fuzzy(value: str, options: list[str], aliases: dict[str, str] | None = None) -> str:
    v = str(value).strip()
    for o in options:
        if v.lower() == o.lower():
            return o
    low = v.lower()
    for key, target in (aliases or {}).items():
        if re.search(rf"\b{re.escape(key)}\b", low):
            return target
    for o in options:
        if low in o.lower() or o.lower().split(" ")[0] in low:
            return o
    raise ValueError(f"must be one of: {', '.join(options)}")


# ----------------------------------------------------------------------------- argument schemas
class NoArgs(BaseModel):
    pass


class HolidayArgs(BaseModel):
    location: str | None = Field(None, description="City, e.g. Bengaluru or Pune. Defaults to the employee's location.")


class ApplyLeaveArgs(BaseModel):
    leave_type: str = Field(description=f"One of: {', '.join(LEAVE_TYPES)}")
    start_date: date = Field(description="First day of leave, YYYY-MM-DD")
    end_date: date | None = Field(None, description="Last day of leave, YYYY-MM-DD. Same as start_date for one day.")
    half_day: bool = Field(False, description="True for a half-day leave")
    reason: str = Field("", description="Short reason")

    @field_validator("leave_type", mode="before")
    @classmethod
    def _lt(cls, v): return _fuzzy(v, LEAVE_TYPES, _LEAVE_ALIASES)

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def _d(cls, v): return None if v in (None, "") else parse_date(v)


class CancelLeaveArgs(BaseModel):
    request_id: str = Field(description="Leave request ID, e.g. LV-2026-004513")

    @field_validator("request_id", mode="before")
    @classmethod
    def _id(cls, v):
        v = str(v).strip().upper()
        if not re.match(r"^LV-\d{4}-\d{6}$", v):
            raise ValueError("expected a leave request ID like LV-2026-004513")
        return v


class RecordUpdateArgs(BaseModel):
    field: Literal["current_address", "phone", "emergency_contact"] = Field(description="Which personal detail to change")
    new_value: str = Field(min_length=3, max_length=300, description="The new value")

    @field_validator("field", mode="before")
    @classmethod
    def _f(cls, v):
        v = str(v).lower()
        if "address" in v:
            return "current_address"
        if "emergency" in v:
            return "emergency_contact"
        if "phone" in v or "mobile" in v:
            return "phone"
        return v


class PayslipArgs(BaseModel):
    month: str | None = Field(None, description="Payslip month as YYYY-MM. Omit for the latest payslip.")

    @field_validator("month", mode="before")
    @classmethod
    def _m(cls, v): return None if v in (None, "", "latest") else parse_month(v)


class TransportClaimArgs(BaseModel):
    month: str = Field(description="Month being claimed, YYYY-MM (normally the previous month)")
    amount: float = Field(gt=0, description="Amount in INR")
    mode: str = Field("Own vehicle", description="Own vehicle, public transport, etc.")
    remarks: str = ""

    @field_validator("month", mode="before")
    @classmethod
    def _m(cls, v): return parse_month(v)

    @field_validator("amount", mode="before")
    @classmethod
    def _a(cls, v): return float(re.sub(r"[^\d.]", "", str(v)) or 0)


class BankChangeArgs(BaseModel):
    bank_name: str = Field(min_length=3)
    account_number: str = Field(description="New bank account number (9-18 digits)")
    ifsc: str = Field(description="IFSC code, e.g. HDFC0001234")

    @field_validator("account_number", mode="before")
    @classmethod
    def _acc(cls, v):
        v = re.sub(r"\s|-", "", str(v))
        if not re.match(r"^\d{9,18}$", v):
            raise ValueError("account number must be 9 to 18 digits")
        return v

    @field_validator("ifsc", mode="before")
    @classmethod
    def _ifsc(cls, v):
        v = str(v).strip().upper()
        if not re.match(r"^[A-Z]{4}0[A-Z0-9]{6}$", v):
            raise ValueError("IFSC must look like HDFC0001234")
        return v


class WeekArgs(BaseModel):
    week_of: date | None = Field(None, description="Any date in the week, YYYY-MM-DD. Omit for the current week.")

    @field_validator("week_of", mode="before")
    @classmethod
    def _w(cls, v):
        if v in (None, ""):
            return None
        if str(v).lower() in ("last week", "previous week"):
            return monday_of(today()) - timedelta(days=7)
        if str(v).lower() in ("this week", "current week"):
            return today()
        return parse_date(v)


class LogHoursArgs(BaseModel):
    work_date: date = Field(description="Date worked, YYYY-MM-DD")
    project_code: str = Field(description="Project code, e.g. NTD-ONB-001")
    hours: float = Field(gt=0, le=24)
    note: str = ""

    @field_validator("work_date", mode="before")
    @classmethod
    def _d(cls, v): return parse_date(v)

    @field_validator("project_code", mode="before")
    @classmethod
    def _p(cls, v): return str(v).strip().upper()


class TicketArgs(BaseModel):
    category: str = Field(description=f"One of: {', '.join(TICKET_CATEGORIES)}")
    summary: str = Field(min_length=5, max_length=160, description="One-line problem summary")
    description: str = Field("", description="Details, error messages, steps tried")
    priority: Literal["P1", "P2", "P3", "P4"] = Field("P3", description="P1 critical ... P4 request")

    @field_validator("category", mode="before")
    @classmethod
    def _c(cls, v):
        try:
            return cls._match_category(v)
        except ValueError:
            return "Other"

    @staticmethod
    def _match_category(v):
        return _fuzzy(v, TICKET_CATEGORIES, {"vpn": "Network / VPN", "network": "Network / VPN", "wifi": "Network / VPN",
                                             "outlook": "Email / Outlook", "email": "Email / Outlook", "mail": "Email / Outlook",
                                             "laptop": "Hardware", "battery": "Hardware", "keyboard": "Hardware",
                                             "monitor": "Hardware", "install": "Software Installation",
                                             "software": "Software Installation", "password": "Password / Account",
                                             "locked": "Password / Account", "mfa": "Password / Account"})

    @field_validator("priority", mode="before")
    @classmethod
    def _pr(cls, v):
        v = str(v).upper().strip()
        return {"CRITICAL": "P1", "HIGH": "P2", "MEDIUM": "P3", "LOW": "P4"}.get(v, v if v in ("P1", "P2", "P3", "P4") else "P3")


class TicketLookupArgs(BaseModel):
    ticket_id: str | None = Field(None, description="Ticket number, e.g. TIMS-INC-0204511. Omit to list all.")


class AccessArgs(BaseModel):
    app_code: str = Field(description="Application code from the catalogue, e.g. JIRA, GHE, AWS-SBX")
    justification: str = Field(min_length=5, description="Business reason")
    role: str = Field("User", description="Requested role, e.g. User, Developer")

    @field_validator("app_code", mode="before")
    @classmethod
    def _a(cls, v):
        v = str(v).strip().upper()
        codes = {"JIRA", "CONF", "GHE", "JENKINS", "AWS-SBX", "AWS-PROD-RO", "POWERBI", "SFDC", "DB-PROD"}
        if v in codes:
            return v
        prod = "PROD" in v
        rules = [("AWS" in v and prod, "AWS-PROD-RO"), (("DATABASE" in v or " DB" in f" {v}") and prod, "DB-PROD"),
                 ("AWS" in v, "AWS-SBX"), ("JIRA" in v, "JIRA"), ("CONFLUENCE" in v, "CONF"), ("GITHUB" in v, "GHE"),
                 ("JENKINS" in v, "JENKINS"), ("POWER" in v and "BI" in v, "POWERBI"), ("SALESFORCE" in v, "SFDC")]
        return next((code for match, code in rules if match), v)


class CourseSearchArgs(BaseModel):
    query: str = Field(description="Topic or course name")


class EnrollArgs(BaseModel):
    course_code: str = Field(description="Course code, e.g. TEC-AWS-CP")

    @field_validator("course_code", mode="before")
    @classmethod
    def _c(cls, v): return str(v).strip().upper()


class RoutesArgs(BaseModel):
    location: str | None = Field(None, description="City. Defaults to the employee's location.")


class TransportRegisterArgs(BaseModel):
    route_id: str = Field(description="Route ID, e.g. BLR-WF-07")
    pickup_point: str = Field(description="Pickup point name exactly as listed on the route")
    shift: str = Field("General (09:00-18:00)", description="Shift name as listed on the route")

    @field_validator("route_id", mode="before")
    @classmethod
    def _r(cls, v): return str(v).strip().upper()


class ServiceRequestArgs(BaseModel):
    category: str = Field(description=f"One of: {', '.join(SERVICE_CATEGORIES)}")
    description: str = Field(min_length=5)

    @field_validator("category", mode="before")
    @classmethod
    def _c(cls, v):
        return _fuzzy(v, SERVICE_CATEGORIES, {"desk": "Desk / Seating", "seat": "Desk / Seating", "locker": "Locker",
                                              "parking": "Parking", "wait": "Transport wait-list",
                                              "lost": "Lost ID card", "stationery": "Stationery"})


class PolicySearchArgs(BaseModel):
    query: str = Field(description="What to look up in company policies")


# ----------------------------------------------------------------------------- tool spec
@dataclass
class ToolContext:
    employee_id: str
    role: str
    profile: dict
    clients: EnterpriseClients
    approved_by: str | None = None  # set when a human approver signed off in OnboardMate


Runner = Callable[[ToolContext, Any], Awaitable[Any]]


@dataclass
class ToolSpec:
    name: str
    domain: str
    kind: Literal["read", "write"]
    description: str
    args_model: type[BaseModel]
    run: Runner
    summarize: Callable[[Any], str] | None = None
    examples: tuple[str, ...] = ()

    def schema(self) -> dict:
        params = self.args_model.model_json_schema()
        params.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": params}}

    def required_fields(self) -> list[str]:
        return [n for n, f in self.args_model.model_fields.items() if f.is_required()]


def _loc(ctx: ToolContext, given: str | None) -> str:
    return (given or ctx.profile.get("location") or "Bengaluru").strip().title()


async def _payslip(ctx: ToolContext, a: PayslipArgs) -> dict:
    listing = await ctx.clients.payroll.payslips(ctx.employee_id)
    if not listing["payslips"]:
        return {"payslips": [], "message": "No payslip has been released yet. Payslips are released on the last working day of the month."}
    month = a.month or listing["payslips"][0]["month"]
    if month not in {p["month"] for p in listing["payslips"]}:
        return {"available_months": [p["month"] for p in listing["payslips"]],
                "message": f"No payslip released for {month}."}
    return {"payslip": await ctx.clients.payroll.payslip(ctx.employee_id, month),
            "available_months": [p["month"] for p in listing["payslips"]]}


async def _search_policies(ctx: ToolContext, a: PolicySearchArgs) -> dict:
    import asyncio
    results = await asyncio.to_thread(KnowledgeBase.get().search, a.query)
    return {"results": results}


async def _ticket_lookup(ctx: ToolContext, a: TicketLookupArgs) -> dict:
    if a.ticket_id:
        return await ctx.clients.itsm.ticket(ctx.employee_id, a.ticket_id.strip().upper())
    data = await ctx.clients.itsm.tickets(ctx.employee_id)
    data["access_requests"] = (await ctx.clients.itsm.access_requests(ctx.employee_id))["access_requests"]
    return data


async def _transport_routes(ctx: ToolContext, a: RoutesArgs) -> dict:
    data = await ctx.clients.logistics.routes(_loc(ctx, a.location))
    data["my_registrations"] = (await ctx.clients.logistics.registrations(ctx.employee_id))["registrations"]
    return data


def _week(a: WeekArgs) -> str:
    return monday_of(a.week_of or today()).isoformat()


TOOLS: list[ToolSpec] = [
    # ---------------------------------------------------------------- HR
    ToolSpec("get_my_profile", "hr", "read", "Get the employee's HR profile: designation, manager, HRBP, location, joining date, probation.",
             NoArgs, lambda c, a: c.clients.hrms.get_employee(c.employee_id),
             examples=("who is my manager", "what is my employee id", "when does my probation end")),
    ToolSpec("get_onboarding_checklist", "hr", "read", "Get the new-joiner onboarding checklist with task status and due dates.",
             NoArgs, lambda c, a: c.clients.hrms.onboarding_checklist(c.employee_id),
             examples=("what is pending in my onboarding", "onboarding checklist")),
    ToolSpec("get_leave_balance", "hr", "read", "Get the employee's leave balances by leave type.",
             NoArgs, lambda c, a: c.clients.hrms.leave_balances(c.employee_id),
             examples=("how many leaves do I have", "leave balance")),
    ToolSpec("list_my_leave_requests", "hr", "read", "List the employee's leave requests and their status.",
             NoArgs, lambda c, a: c.clients.hrms.leave_requests(c.employee_id),
             examples=("status of my leave request", "my leave history")),
    ToolSpec("get_holiday_calendar", "hr", "read", "Get upcoming holidays for a location.",
             HolidayArgs, lambda c, a: c.clients.hrms.holidays(_loc(c, a.location)),
             examples=("next holiday", "holiday list")),
    ToolSpec("apply_leave", "hr", "write", "Prepare a leave application (requires employee confirmation and manager approval).",
             ApplyLeaveArgs,
             lambda c, a: c.clients.hrms.apply_leave(c.employee_id, {
                 "leave_type": a.leave_type, "start_date": a.start_date.isoformat(),
                 "end_date": (a.end_date or a.start_date).isoformat(), "half_day": a.half_day, "reason": a.reason,
                 "approved_by": c.approved_by}),
             lambda a: f"Apply {'half-day ' if a.half_day else ''}{a.leave_type} from {a.start_date:%a %d %b %Y} to "
                       f"{(a.end_date or a.start_date):%a %d %b %Y}" + (f" - reason: {a.reason}" if a.reason else ""),
             examples=("apply sick leave tomorrow", "I want casual leave on friday")),
    ToolSpec("cancel_leave", "hr", "write", "Cancel a leave request that has not started yet.",
             CancelLeaveArgs, lambda c, a: c.clients.hrms.cancel_leave(c.employee_id, a.request_id),
             lambda a: f"Cancel leave request {a.request_id}", examples=("cancel my leave LV-2026-004513",)),
    ToolSpec("request_personal_record_update", "hr", "write",
             "Request a change to current address, phone or emergency contact (requires HR approval).",
             RecordUpdateArgs, lambda c, a: c.clients.hrms.record_change(c.employee_id, {**a.model_dump(), "approved_by": c.approved_by}),
             lambda a: f"Update {a.field.replace('_', ' ')} to: {a.new_value}",
             examples=("update my address", "change my phone number")),
    # ---------------------------------------------------------------- Payroll
    ToolSpec("get_payslip", "payroll", "read", "Get a payslip (latest by default) with earnings, deductions and net pay.",
             PayslipArgs, _payslip, examples=("show my payslip", "october payslip", "why is my salary less")),
    ToolSpec("get_salary_structure", "payroll", "read", "Get the salary structure / CTC breakdown, tax regime and bank on file.",
             NoArgs, lambda c, a: c.clients.payroll.salary_structure(c.employee_id), examples=("salary breakup", "my ctc")),
    ToolSpec("get_pf_details", "payroll", "read", "Get EPF details: UAN, PF number, activation, nomination and contributions.",
             NoArgs, lambda c, a: c.clients.payroll.pf(c.employee_id), examples=("what is my UAN", "PF balance")),
    ToolSpec("submit_transport_allowance_claim", "payroll", "write",
             "Prepare a monthly transport allowance reimbursement claim (requires Payroll approval).",
             TransportClaimArgs,
             lambda c, a: c.clients.payroll.create_transport_claim(c.employee_id, {**a.model_dump(), "approved_by": c.approved_by}),
             lambda a: f"Claim transport allowance of Rs {a.amount:,.0f} for {a.month} ({a.mode})",
             examples=("claim transport allowance for october",)),
    ToolSpec("request_bank_account_change", "payroll", "write",
             "Request a change of salary bank account (requires Payroll approval).",
             BankChangeArgs, lambda c, a: c.clients.payroll.bank_change(c.employee_id, {**a.model_dump(), "approved_by": c.approved_by}),
             lambda a: f"Change salary account to {a.bank_name} A/c XXXX{a.account_number[-4:]} (IFSC {a.ifsc})",
             examples=("change my salary bank account",)),
    # ---------------------------------------------------------------- Timesheet
    ToolSpec("get_timesheet_week", "timesheet", "read", "Get timesheet entries and status for a week.",
             WeekArgs, lambda c, a: c.clients.timesheet.week(c.employee_id, _week(a)), examples=("show this week's timesheet",)),
    ToolSpec("get_pending_timesheets", "timesheet", "read", "List timesheet weeks that are not yet submitted.",
             NoArgs, lambda c, a: c.clients.timesheet.pending(c.employee_id), examples=("pending timesheets", "missing timesheet")),
    ToolSpec("list_my_projects", "timesheet", "read", "List the projects and project codes the employee can log time against.",
             NoArgs, lambda c, a: c.clients.timesheet.projects(c.employee_id), examples=("my project codes",)),
    ToolSpec("log_timesheet_hours", "timesheet", "write", "Log hours for a date against a project code.",
             LogHoursArgs, lambda c, a: c.clients.timesheet.add_entry(c.employee_id, {**a.model_dump(), "work_date": a.work_date.isoformat()}),
             lambda a: f"Log {a.hours:g} hours on {a.work_date:%a %d %b %Y} against {a.project_code}" + (f" ({a.note})" if a.note else ""),
             examples=("log 8 hours today on NTD-ONB-001",)),
    ToolSpec("submit_timesheet_week", "timesheet", "write", "Submit a week's timesheet for manager approval.",
             WeekArgs, lambda c, a: c.clients.timesheet.submit_week(c.employee_id, _week(a)),
             lambda a: f"Submit timesheet for week starting {monday_of(a.week_of or today()):%a %d %b %Y}",
             examples=("submit my timesheet",)),
    # ---------------------------------------------------------------- IT
    ToolSpec("create_it_ticket", "it", "write", "Raise an IT TIMS incident or service request.",
             TicketArgs, lambda c, a: c.clients.itsm.create_ticket(c.employee_id, a.model_dump()),
             lambda a: f"Raise {a.priority} IT ticket [{a.category}]: {a.summary}",
             examples=("my laptop battery is not charging, raise a ticket",)),
    ToolSpec("get_my_it_tickets", "it", "read", "Get the status of the employee's IT tickets and access requests.",
             TicketLookupArgs, _ticket_lookup, examples=("status of my ticket",)),
    ToolSpec("list_requestable_applications", "it", "read", "List applications that can be requested, with codes.",
             NoArgs, lambda c, a: c.clients.itsm.catalog(), examples=("which apps can I request",)),
    ToolSpec("request_application_access", "it", "write", "Request access to an application (requires manager approval).",
             AccessArgs, lambda c, a: c.clients.itsm.create_access_request(c.employee_id, {**a.model_dump(), "approved_by": c.approved_by}),
             lambda a: f"Request {a.role} access to {a.app_code} - justification: {a.justification}",
             examples=("I need access to Confluence",)),
    ToolSpec("get_my_assets", "it", "read", "List IT assets assigned to the employee.",
             NoArgs, lambda c, a: c.clients.itsm.assets(c.employee_id), examples=("what is my laptop asset tag",)),
    # ---------------------------------------------------------------- Learning
    ToolSpec("get_my_learning", "learning", "read", "Get mandatory training status, due dates, overdue courses and enrolments.",
             NoArgs, lambda c, a: c.clients.lms.assignments(c.employee_id), examples=("mandatory trainings pending", "training deadlines")),
    ToolSpec("search_courses", "learning", "read", "Search the learning catalogue.",
             CourseSearchArgs, lambda c, a: c.clients.lms.courses(a.query), examples=("courses on AWS",)),
    ToolSpec("enroll_in_course", "learning", "write", "Enrol the employee in a catalogue course.",
             EnrollArgs, lambda c, a: c.clients.lms.enroll(c.employee_id, a.course_code),
             lambda a: f"Enrol in course {a.course_code}", examples=("enrol me in TEC-AWS-CP",)),
    # ---------------------------------------------------------------- Logistics
    ToolSpec("get_transport_routes", "logistics", "read", "List company transport routes, pickup points, shifts and seats.",
             RoutesArgs, _transport_routes, examples=("cab routes", "company transport")),
    ToolSpec("register_for_transport", "logistics", "write", "Register for company transport on a route.",
             TransportRegisterArgs, lambda c, a: c.clients.logistics.register(c.employee_id, a.model_dump()),
             lambda a: f"Register for transport route {a.route_id}, pickup at {a.pickup_point}, {a.shift}",
             examples=("register me for the Marathahalli cab",)),
    ToolSpec("get_id_card_status", "logistics", "read", "Get ID / access card status and collection point.",
             NoArgs, lambda c, a: c.clients.logistics.id_card(c.employee_id), examples=("is my ID card ready",)),
    ToolSpec("get_my_workspace", "logistics", "read", "Get desk / seat and locker allocation.",
             NoArgs, lambda c, a: c.clients.logistics.workspace(c.employee_id), examples=("where is my desk",)),
    ToolSpec("track_my_shipments", "logistics", "read", "Track laptop and welcome-kit shipments.",
             NoArgs, lambda c, a: c.clients.logistics.shipments(c.employee_id), examples=("where is my laptop delivery",)),
    ToolSpec("raise_admin_service_request", "logistics", "write",
             "Raise an administration request: desk, locker, parking, transport wait-list, lost ID card, stationery.",
             ServiceRequestArgs, lambda c, a: c.clients.logistics.service_request(c.employee_id, a.model_dump()),
             lambda a: f"Raise admin request [{a.category}]: {a.description}", examples=("I lost my ID card",)),
    # ---------------------------------------------------------------- Knowledge
    ToolSpec("search_policies", "knowledge", "read", "Search approved company policies, guides and FAQs.",
             PolicySearchArgs, _search_policies, examples=("what is the leave policy",)),
]

TOOL_MAP: dict[str, ToolSpec] = {t.name: t for t in TOOLS}


def tools_for_domain(domain: str) -> list[ToolSpec]:
    return [t for t in TOOLS if t.domain == domain]
