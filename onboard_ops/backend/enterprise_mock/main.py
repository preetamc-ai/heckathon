"""Mock enterprise systems: HRMS (incl. leave), Payroll, Timesheet, ITSM (IT TIMS), LMS, Logistics.

Runs as a separate service (default port 8100) so OnboardMate talks to it over HTTP
exactly as it would talk to the real products. Replace a system by pointing its
base URL at the real API and implementing the matching adapter in
app/integrations/clients.py.

Every call requires the header  X-Api-Key: <ENTERPRISE_API_KEY>.
"""
from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from . import db
from .seed import seed

API_KEY = os.getenv("ENTERPRISE_API_KEY", "dev-enterprise-key")

@asynccontextmanager
async def lifespan(_: FastAPI):
    seed(reset=False)
    yield


app = FastAPI(title="Nimbus Technologies - Mock Enterprise APIs", version="1.0.0", lifespan=lifespan)


def require_key(x_api_key: str = Header(default="")) -> None:
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Api-Key")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _employee_or_404(employee_id: str) -> dict:
    emp = db.row("SELECT * FROM employees WHERE employee_id=?", (employee_id,))
    if not emp:
        raise HTTPException(404, f"Employee {employee_id} not found")
    return emp


def _working_days(start: date, end: date, location: str) -> float:
    holidays = {h["holiday_date"] for h in db.rows(
        "SELECT holiday_date FROM holidays WHERE kind='Fixed' AND location IN ('All', ?)", (location,))}
    days, cur = 0, start
    while cur <= end:
        if cur.weekday() < 5 and cur.isoformat() not in holidays:
            days += 1
        cur += timedelta(days=1)
    return float(days)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "systems": ["hrms", "payroll", "timesheet", "itsm", "lms", "logistics"]}


# ============================================================================
# HRMS
# ============================================================================
hr = "/api/v1/hrms"


@app.get(f"{hr}/employees/{{employee_id}}", dependencies=[Depends(require_key)])
def get_employee(employee_id: str) -> dict:
    emp = _employee_or_404(employee_id)
    mgr = db.row("SELECT employee_id, first_name, last_name, email, designation FROM employees WHERE employee_id=?",
                 (emp["manager_id"],)) if emp["manager_id"] else None
    hrbp = db.row("SELECT employee_id, first_name, last_name, email FROM employees WHERE employee_id=?", (emp["hr_partner_id"],))
    emp["emergency_contact"] = json.loads(emp["emergency_contact"])
    emp["manager"] = mgr
    emp["hr_partner"] = hrbp
    return emp


@app.get(f"{hr}/employees/{{employee_id}}/onboarding-checklist", dependencies=[Depends(require_key)])
def onboarding_checklist(employee_id: str) -> dict:
    _employee_or_404(employee_id)
    tasks = db.rows("SELECT task, owner, due_date, status FROM onboarding_tasks WHERE employee_id=? ORDER BY due_date", (employee_id,))
    done = sum(1 for t in tasks if t["status"] == "Completed")
    return {"employee_id": employee_id, "completed": done, "total": len(tasks), "tasks": tasks}


class RecordChange(BaseModel):
    field: Literal["current_address", "phone", "emergency_contact"]
    new_value: str = Field(min_length=3, max_length=300)
    approved_by: str | None = None


@app.post(f"{hr}/employees/{{employee_id}}/change-requests", dependencies=[Depends(require_key)])
def create_record_change(employee_id: str, body: RecordChange) -> dict:
    emp = _employee_or_404(employee_id)
    req_id = db.next_id("record", "HRC-2026-", 3301)
    status = "Applied" if body.approved_by else "Pending HR verification"
    db.execute("INSERT INTO record_change_requests VALUES (?,?,?,?,?,?,?,?)",
               (req_id, employee_id, body.field, str(emp.get(body.field)), body.new_value, status, body.approved_by, _now()))
    if body.approved_by:
        db.execute(f"UPDATE employees SET {body.field}=? WHERE employee_id=?", (body.new_value, employee_id))
    return {"request_id": req_id, "status": status, "field": body.field}


@app.get(f"{hr}/leave/{{employee_id}}/balances", dependencies=[Depends(require_key)])
def leave_balances(employee_id: str) -> dict:
    _employee_or_404(employee_id)
    bal = db.rows("SELECT leave_type, entitled, availed, pending FROM leave_balances WHERE employee_id=?", (employee_id,))
    for b in bal:
        b["available"] = b["entitled"] - b["availed"] - b["pending"]
    return {"employee_id": employee_id, "as_of": date.today().isoformat(), "balances": bal}


@app.get(f"{hr}/leave/{{employee_id}}/requests", dependencies=[Depends(require_key)])
def leave_requests(employee_id: str) -> dict:
    _employee_or_404(employee_id)
    return {"requests": db.rows("SELECT * FROM leave_requests WHERE employee_id=? ORDER BY start_date DESC", (employee_id,))}


class LeaveApply(BaseModel):
    leave_type: str
    start_date: date
    end_date: date
    half_day: bool = False
    reason: str = ""
    approved_by: str | None = None  # set when the manager approved in OnboardMate


@app.post(f"{hr}/leave/{{employee_id}}/requests", dependencies=[Depends(require_key)])
def apply_leave(employee_id: str, body: LeaveApply) -> dict:
    emp = _employee_or_404(employee_id)
    if body.end_date < body.start_date:
        raise HTTPException(422, "end_date is before start_date")
    bal = db.row("SELECT * FROM leave_balances WHERE employee_id=? AND leave_type=?", (employee_id, body.leave_type))
    if not bal:
        raise HTTPException(422, f"Leave type '{body.leave_type}' is not available for this employee")
    days = 0.5 if body.half_day else _working_days(body.start_date, body.end_date, emp["location"])
    if days == 0:
        raise HTTPException(422, "Selected dates fall on weekends/holidays only")
    available = bal["entitled"] - bal["availed"] - bal["pending"]
    if days > available:
        raise HTTPException(422, f"Insufficient {body.leave_type} balance: requested {days}, available {available}")
    req_id = db.next_id("leave", "LV-2026-", 4512)
    status = "Approved" if body.approved_by else "Pending manager approval"
    db.execute("INSERT INTO leave_requests VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (req_id, employee_id, body.leave_type, body.start_date.isoformat(), body.end_date.isoformat(), days,
                int(body.half_day), body.reason, status, body.approved_by, _now()))
    column = "availed" if body.approved_by else "pending"
    db.execute(f"UPDATE leave_balances SET {column}={column}+? WHERE employee_id=? AND leave_type=?",
               (days, employee_id, body.leave_type))
    return {"request_id": req_id, "status": status, "days": days, "leave_type": body.leave_type,
            "start_date": body.start_date, "end_date": body.end_date}


@app.post(f"{hr}/leave/{{employee_id}}/requests/{{request_id}}/cancel", dependencies=[Depends(require_key)])
def cancel_leave(employee_id: str, request_id: str) -> dict:
    req = db.row("SELECT * FROM leave_requests WHERE employee_id=? AND request_id=?", (employee_id, request_id))
    if not req:
        raise HTTPException(404, f"Leave request {request_id} not found")
    if req["status"].startswith("Cancelled"):
        raise HTTPException(409, "Leave request is already cancelled")
    if date.fromisoformat(req["start_date"]) < date.today():
        raise HTTPException(409, "Leave that has already started cannot be cancelled here; contact your HR Business Partner")
    column = "availed" if req["status"] == "Approved" else "pending"
    db.execute(f"UPDATE leave_balances SET {column}=MAX(0, {column}-?) WHERE employee_id=? AND leave_type=?",
               (req["days"], employee_id, req["leave_type"]))
    db.execute("UPDATE leave_requests SET status='Cancelled' WHERE request_id=?", (request_id,))
    return {"request_id": request_id, "status": "Cancelled", "days_restored": req["days"]}


@app.get(f"{hr}/holidays", dependencies=[Depends(require_key)])
def holidays(location: str = "All", year: int | None = None, upcoming_only: bool = True) -> dict:
    sql = "SELECT holiday_date, name, location, kind FROM holidays WHERE location IN ('All', ?)"
    params: list = [location]
    if year:
        sql += " AND substr(holiday_date,1,4)=?"
        params.append(str(year))
    if upcoming_only:
        sql += " AND holiday_date >= ?"
        params.append(date.today().isoformat())
    return {"location": location, "holidays": db.rows(sql + " ORDER BY holiday_date", params),
            "note": "Sample calendar. Optional holidays count against your Optional Holiday quota."}


# ============================================================================
# Payroll
# ============================================================================
pr = "/api/v1/payroll"


@app.get(f"{pr}/{{employee_id}}/payslips", dependencies=[Depends(require_key)])
def list_payslips(employee_id: str) -> dict:
    _employee_or_404(employee_id)
    slips = db.rows("SELECT month, net_pay, released_on FROM payslips WHERE employee_id=? ORDER BY month DESC", (employee_id,))
    return {"payslips": slips, "next_release": "Last working day of the month"}


@app.get(f"{pr}/{{employee_id}}/payslips/{{month}}", dependencies=[Depends(require_key)])
def get_payslip(employee_id: str, month: str) -> dict:
    slip = db.row("SELECT * FROM payslips WHERE employee_id=? AND month=?", (employee_id, month))
    if not slip:
        raise HTTPException(404, f"No payslip released for {month}")
    slip["download_url"] = f"https://payroll.nimbustech.example/ess/payslips/{month}.pdf"
    return slip


@app.get(f"{pr}/{{employee_id}}/salary-structure", dependencies=[Depends(require_key)])
def salary_structure(employee_id: str) -> dict:
    s = db.row("SELECT * FROM salary_structures WHERE employee_id=?", (employee_id,))
    if not s:
        raise HTTPException(404, "Salary structure not found")
    return s


@app.get(f"{pr}/{{employee_id}}/pf", dependencies=[Depends(require_key)])
def pf_details(employee_id: str) -> dict:
    pf = db.row("SELECT * FROM pf_accounts WHERE employee_id=?", (employee_id,))
    if not pf:
        raise HTTPException(404, "No EPF account - interns and stipend-based trainees are not covered under EPF")
    pf["total_balance"] = pf["employee_share"] + pf["employer_share"] + pf["pension_share"]
    pf["passbook_url"] = "https://passbook.epfindia.gov.in/"
    return pf


class TransportClaim(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    amount: float = Field(gt=0)
    mode: str = "Own vehicle"
    remarks: str = ""
    approved_by: str | None = None


@app.post(f"{pr}/{{employee_id}}/transport-claims", dependencies=[Depends(require_key)])
def create_transport_claim(employee_id: str, body: TransportClaim) -> dict:
    _employee_or_404(employee_id)
    dup = db.row("SELECT claim_id FROM transport_claims WHERE employee_id=? AND month=? AND status!='Rejected'", (employee_id, body.month))
    if dup:
        raise HTTPException(409, f"A transport claim for {body.month} already exists ({dup['claim_id']})")
    claim_id = db.next_id("claim", "TAC-2026-", 7720)
    status = "Approved - will be paid in next payroll" if body.approved_by else "Submitted"
    db.execute("INSERT INTO transport_claims VALUES (?,?,?,?,?,?,?,?,?)",
               (claim_id, employee_id, body.month, body.amount, body.mode, body.remarks, status, body.approved_by, _now()))
    return {"claim_id": claim_id, "status": status, "amount": body.amount, "month": body.month}


@app.get(f"{pr}/{{employee_id}}/transport-claims", dependencies=[Depends(require_key)])
def list_transport_claims(employee_id: str) -> dict:
    return {"claims": db.rows("SELECT * FROM transport_claims WHERE employee_id=? ORDER BY month DESC", (employee_id,))}


class BankChange(BaseModel):
    bank_name: str
    account_number: str = Field(pattern=r"^\d{9,18}$")
    ifsc: str = Field(pattern=r"^[A-Z]{4}0[A-Z0-9]{6}$")
    approved_by: str | None = None


@app.post(f"{pr}/{{employee_id}}/bank-change-requests", dependencies=[Depends(require_key)])
def bank_change(employee_id: str, body: BankChange) -> dict:
    _employee_or_404(employee_id)
    masked = "X" * (len(body.account_number) - 4) + body.account_number[-4:]
    req_id = db.next_id("bank", "BCR-2026-", 1290)
    status = "Updated - effective next payroll cycle" if body.approved_by else "Pending payroll verification"
    db.execute("INSERT INTO bank_change_requests VALUES (?,?,?,?,?,?,?,?)",
               (req_id, employee_id, body.bank_name, masked, body.ifsc, status, body.approved_by, _now()))
    if body.approved_by:
        db.execute("UPDATE salary_structures SET bank_name=?, bank_account_masked=?, ifsc=? WHERE employee_id=?",
                   (body.bank_name, masked, body.ifsc, employee_id))
    return {"request_id": req_id, "status": status, "account": masked}


# ============================================================================
# Timesheet
# ============================================================================
ts = "/api/v1/timesheet"


@app.get(f"{ts}/{{employee_id}}/projects", dependencies=[Depends(require_key)])
def ts_projects(employee_id: str) -> dict:
    return {"projects": db.rows(
        "SELECT p.project_code, p.name, p.client, p.billable, a.allocation_pct FROM project_allocations a "
        "JOIN projects p ON p.project_code=a.project_code WHERE a.employee_id=?", (employee_id,))}


@app.get(f"{ts}/{{employee_id}}/weeks/{{week_start}}", dependencies=[Depends(require_key)])
def ts_week(employee_id: str, week_start: date) -> dict:
    week_start = week_start - timedelta(days=week_start.weekday())
    end = week_start + timedelta(days=6)
    entries = db.rows("SELECT work_date, project_code, hours, note FROM timesheet_entries WHERE employee_id=? "
                      "AND work_date BETWEEN ? AND ? ORDER BY work_date", (employee_id, week_start.isoformat(), end.isoformat()))
    wk = db.row("SELECT status, submitted_at FROM timesheet_weeks WHERE employee_id=? AND week_start=?", (employee_id, week_start.isoformat()))
    return {"week_start": week_start, "week_end": end, "status": (wk or {}).get("status", "Not started"),
            "total_hours": sum(e["hours"] for e in entries), "entries": entries}


class TimesheetEntry(BaseModel):
    work_date: date
    project_code: str
    hours: float = Field(gt=0, le=12)
    note: str = ""


@app.post(f"{ts}/{{employee_id}}/entries", dependencies=[Depends(require_key)])
def ts_add_entry(employee_id: str, body: TimesheetEntry) -> dict:
    alloc = db.row("SELECT 1 AS ok FROM project_allocations WHERE employee_id=? AND project_code=?", (employee_id, body.project_code))
    if not alloc:
        raise HTTPException(422, f"You are not allocated to project {body.project_code}")
    week = (body.work_date - timedelta(days=body.work_date.weekday())).isoformat()
    wk = db.row("SELECT status FROM timesheet_weeks WHERE employee_id=? AND week_start=?", (employee_id, week))
    if wk and wk["status"] in ("Submitted", "Approved"):
        raise HTTPException(409, f"Week of {week} is {wk['status']}; ask your manager to reopen it for corrections")
    day_total = db.row("SELECT COALESCE(SUM(hours),0) AS h FROM timesheet_entries WHERE employee_id=? AND work_date=?",
                       (employee_id, body.work_date.isoformat()))["h"]
    if day_total + body.hours > 12:
        raise HTTPException(422, f"Daily limit is 12 hours; {day_total} already logged on {body.work_date}")
    db.execute("INSERT INTO timesheet_entries(employee_id, work_date, project_code, hours, note) VALUES (?,?,?,?,?)",
               (employee_id, body.work_date.isoformat(), body.project_code, body.hours, body.note))
    if not wk:
        db.execute("INSERT INTO timesheet_weeks VALUES (?,?,?,?)", (employee_id, week, "Draft", None))
    elif wk["status"] == "Not started":
        db.execute("UPDATE timesheet_weeks SET status='Draft' WHERE employee_id=? AND week_start=?", (employee_id, week))
    return {"status": "Saved", "work_date": body.work_date, "project_code": body.project_code, "hours": body.hours,
            "day_total": day_total + body.hours}


@app.post(f"{ts}/{{employee_id}}/weeks/{{week_start}}/submit", dependencies=[Depends(require_key)])
def ts_submit(employee_id: str, week_start: date) -> dict:
    week_start = week_start - timedelta(days=week_start.weekday())
    week = ts_week(employee_id, week_start)
    if week["status"] in ("Submitted", "Approved"):
        raise HTTPException(409, f"Week is already {week['status']}")
    if week["total_hours"] < 1:
        raise HTTPException(422, "Cannot submit an empty timesheet")
    db.execute("INSERT OR REPLACE INTO timesheet_weeks VALUES (?,?,?,?)", (employee_id, week_start.isoformat(), "Submitted", _now()))
    return {"week_start": week_start, "status": "Submitted", "total_hours": week["total_hours"],
            "warning": None if week["total_hours"] >= 40 else f"Only {week['total_hours']} hours logged (expected 40)"}


@app.get(f"{ts}/{{employee_id}}/pending", dependencies=[Depends(require_key)])
def ts_pending(employee_id: str) -> dict:
    pend = db.rows("SELECT week_start, status FROM timesheet_weeks WHERE employee_id=? AND status IN ('Draft','Not started','Rejected') "
                   "ORDER BY week_start", (employee_id,))
    for p in pend:
        p["total_hours"] = ts_week(employee_id, date.fromisoformat(p["week_start"]))["total_hours"]
    return {"pending_weeks": pend, "submission_deadline": "Friday 19:00 IST (hard cut-off Monday 11:00 IST)"}


# ============================================================================
# ITSM (IT TIMS)
# ============================================================================
it = "/api/v1/itsm"


class TicketCreate(BaseModel):
    employee_id: str
    category: str
    summary: str = Field(min_length=5, max_length=160)
    description: str = ""
    priority: Literal["P1", "P2", "P3", "P4"] = "P3"


GROUPS = {"Network / VPN": "Network Operations", "Email / Outlook": "Messaging Team", "Hardware": "Desktop Support",
          "Software Installation": "Desktop Support", "Password / Account": "Identity & Access Management",
          "Access": "Identity & Access Management", "Other": "Service Desk L1"}


@app.post(f"{it}/tickets", dependencies=[Depends(require_key)])
def create_ticket(body: TicketCreate) -> dict:
    _employee_or_404(body.employee_id)
    prefix = "TIMS-REQ-0" if body.category in ("Software Installation", "Access") else "TIMS-INC-0"
    tid = db.next_id("ticket", prefix, 205240)
    group = GROUPS.get(body.category, "Service Desk L1")
    db.execute("INSERT INTO tickets VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (tid, body.employee_id, body.category, body.summary, body.description, body.priority, "Open", group, _now(), _now(), None))
    sla = {"P1": "4 hours", "P2": "8 business hours", "P3": "2 business days", "P4": "5 business days"}[body.priority]
    return {"ticket_id": tid, "status": "Open", "assignment_group": group, "resolution_sla": sla}


@app.get(f"{it}/{{employee_id}}/tickets", dependencies=[Depends(require_key)])
def list_tickets(employee_id: str) -> dict:
    return {"tickets": db.rows("SELECT * FROM tickets WHERE employee_id=? ORDER BY created_at DESC", (employee_id,))}


@app.get(f"{it}/tickets/{{ticket_id}}", dependencies=[Depends(require_key)])
def get_ticket(ticket_id: str, employee_id: str = Query(...)) -> dict:
    t = db.row("SELECT * FROM tickets WHERE ticket_id=? AND employee_id=?", (ticket_id, employee_id))
    if not t:
        raise HTTPException(404, f"Ticket {ticket_id} not found for this employee")
    return t


@app.get(f"{it}/catalog/applications", dependencies=[Depends(require_key)])
def app_catalog() -> dict:
    return {"applications": db.rows("SELECT * FROM app_catalog ORDER BY privileged, name")}


class AccessRequest(BaseModel):
    employee_id: str
    app_code: str
    role: str = "User"
    justification: str = Field(min_length=5)
    approved_by: str | None = None


@app.post(f"{it}/access-requests", dependencies=[Depends(require_key)])
def create_access_request(body: AccessRequest) -> dict:
    appl = db.row("SELECT * FROM app_catalog WHERE app_code=?", (body.app_code,))
    if not appl:
        raise HTTPException(422, f"Unknown application code {body.app_code}")
    existing = db.row("SELECT request_id, status FROM access_requests WHERE employee_id=? AND app_code=? AND status!='Rejected'",
                      (body.employee_id, body.app_code))
    if existing:
        raise HTTPException(409, f"You already have access request {existing['request_id']} ({existing['status']}) for {appl['name']}")
    rid = db.next_id("access", "TIMS-AR-0", 31420)
    status = "Approved - in fulfilment" if body.approved_by else "Pending manager approval"
    db.execute("INSERT INTO access_requests VALUES (?,?,?,?,?,?,?,?)",
               (rid, body.employee_id, body.app_code, body.role, body.justification, status, body.approved_by, _now()))
    return {"request_id": rid, "status": status, "application": appl["name"],
            "expected_fulfilment": f"{appl['fulfilment_days']} business day(s) after approval"}


@app.get(f"{it}/{{employee_id}}/access-requests", dependencies=[Depends(require_key)])
def list_access_requests(employee_id: str) -> dict:
    return {"access_requests": db.rows(
        "SELECT r.*, c.name AS application FROM access_requests r JOIN app_catalog c ON c.app_code=r.app_code "
        "WHERE employee_id=? ORDER BY created_at DESC", (employee_id,))}


@app.get(f"{it}/{{employee_id}}/assets", dependencies=[Depends(require_key)])
def list_assets(employee_id: str) -> dict:
    return {"assets": db.rows("SELECT * FROM assets WHERE employee_id=?", (employee_id,))}


# ============================================================================
# LMS
# ============================================================================
lms = "/api/v1/lms"


@app.get(f"{lms}/{{employee_id}}/assignments", dependencies=[Depends(require_key)])
def lms_assignments(employee_id: str) -> dict:
    items = db.rows("SELECT e.*, c.title, c.category, c.mandatory, c.duration_mins FROM enrollments e "
                    "JOIN courses c ON c.course_code=e.course_code WHERE e.employee_id=? ORDER BY c.mandatory DESC, e.due_date",
                    (employee_id,))
    today = date.today().isoformat()
    for i in items:
        i["overdue"] = bool(i["due_date"] and i["status"] != "Completed" and i["due_date"] < today)
    return {"assignments": items, "launch_url": "https://learn.nimbustech.example/my-learning"}


@app.get(f"{lms}/courses", dependencies=[Depends(require_key)])
def lms_courses(q: str = "") -> dict:
    like = f"%{q.lower()}%"
    return {"courses": db.rows("SELECT * FROM courses WHERE lower(title) LIKE ? OR lower(category) LIKE ? OR lower(course_code) LIKE ? "
                               "ORDER BY mandatory DESC, title", (like, like, like))}


class Enrollment(BaseModel):
    course_code: str


@app.post(f"{lms}/{{employee_id}}/enrollments", dependencies=[Depends(require_key)])
def lms_enroll(employee_id: str, body: Enrollment) -> dict:
    course = db.row("SELECT * FROM courses WHERE course_code=?", (body.course_code,))
    if not course:
        raise HTTPException(404, f"Course {body.course_code} not found")
    if db.row("SELECT 1 AS x FROM enrollments WHERE employee_id=? AND course_code=?", (employee_id, body.course_code)):
        raise HTTPException(409, f"Already enrolled in {course['title']}")
    db.execute("INSERT INTO enrollments VALUES (?,?,?,?,?,?,?)",
               (employee_id, body.course_code, "Not started", 0, None, None, date.today().isoformat()))
    return {"course_code": body.course_code, "title": course["title"], "status": "Enrolled",
            "launch_url": f"https://learn.nimbustech.example/course/{body.course_code}"}


# ============================================================================
# Logistics
# ============================================================================
lg = "/api/v1/logistics"


@app.get(f"{lg}/transport/routes", dependencies=[Depends(require_key)])
def transport_routes(location: str = "") -> dict:
    routes = db.rows("SELECT * FROM transport_routes WHERE (?='' OR location=?)", (location, location))
    return {"routes": routes, "registration_cutoff": "25th of the month for the following month"}


class TransportRegistration(BaseModel):
    route_id: str
    pickup_point: str
    shift: str


@app.post(f"{lg}/{{employee_id}}/transport-registrations", dependencies=[Depends(require_key)])
def transport_register(employee_id: str, body: TransportRegistration) -> dict:
    route = db.row("SELECT * FROM transport_routes WHERE route_id=?", (body.route_id,))
    if not route:
        raise HTTPException(404, f"Route {body.route_id} not found")
    if body.pickup_point not in route["pickup_points"]:
        raise HTTPException(422, f"'{body.pickup_point}' is not a pickup point on {body.route_id}. Options: {route['pickup_points']}")
    if body.shift not in route["shifts"]:
        raise HTTPException(422, f"Shift must be one of {route['shifts']}")
    if route["seats_available"] <= 0:
        raise HTTPException(409, f"Route {body.route_id} is full. You can be wait-listed via a logistics service request.")
    today = date.today()
    nxt = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    effective = nxt if today.day <= 25 else (nxt + timedelta(days=32)).replace(day=1)
    rid = db.next_id("transport", "TRN-2026-", 8811)
    db.execute("INSERT INTO transport_registrations VALUES (?,?,?,?,?,?,?,?)",
               (rid, employee_id, body.route_id, body.pickup_point, body.shift, effective.isoformat(), "Confirmed", _now()))
    db.execute("UPDATE transport_routes SET seats_available=seats_available-1 WHERE route_id=?", (body.route_id,))
    return {"registration_id": rid, "status": "Confirmed", "effective_from": effective, "route": route["name"],
            "pickup_point": body.pickup_point, "shift": body.shift,
            "note": "Monthly transport recovery of Rs 1,800 will be deducted via payroll."}


@app.get(f"{lg}/{{employee_id}}/transport-registrations", dependencies=[Depends(require_key)])
def transport_registrations(employee_id: str) -> dict:
    return {"registrations": db.rows("SELECT * FROM transport_registrations WHERE employee_id=?", (employee_id,))}


@app.get(f"{lg}/{{employee_id}}/id-card", dependencies=[Depends(require_key)])
def id_card(employee_id: str) -> dict:
    card = db.row("SELECT * FROM id_cards WHERE employee_id=?", (employee_id,))
    if not card:
        raise HTTPException(404, "No ID card record found")
    return card


@app.get(f"{lg}/{{employee_id}}/workspace", dependencies=[Depends(require_key)])
def workspace(employee_id: str) -> dict:
    ws = db.row("SELECT * FROM workspaces WHERE employee_id=?", (employee_id,))
    if not ws:
        return {"allocated": False, "note": "No fixed desk. Remote/hybrid employees book hot desks via the Workplace app."}
    return {"allocated": True, **ws}


@app.get(f"{lg}/{{employee_id}}/shipments", dependencies=[Depends(require_key)])
def shipments(employee_id: str) -> dict:
    return {"shipments": db.rows("SELECT * FROM shipments WHERE employee_id=? ORDER BY dispatched_on DESC", (employee_id,))}


class ServiceRequest(BaseModel):
    category: Literal["Desk / Seating", "Locker", "Parking", "Transport wait-list", "Lost ID card", "Stationery", "Other"]
    description: str = Field(min_length=5)


@app.post(f"{lg}/{{employee_id}}/service-requests", dependencies=[Depends(require_key)])
def service_request(employee_id: str, body: ServiceRequest) -> dict:
    _employee_or_404(employee_id)
    rid = db.next_id("service", "ADM-2026-", 15530)
    db.execute("INSERT INTO service_requests VALUES (?,?,?,?,?,?)", (rid, employee_id, body.category, body.description, "Open", _now()))
    return {"request_id": rid, "status": "Open", "category": body.category, "sla": "2 business days"}
