"""SQLite storage for the mock enterprise systems.

Each table belongs to one simulated system (HRMS, Payroll, Timesheet, ITSM,
LMS, Logistics). The mock service owns its own database file so that it behaves
like a separate system of record, exactly as the real products would.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

DB_PATH = Path(os.getenv("ENTERPRISE_MOCK_DB", Path(__file__).resolve().parent.parent / "data" / "enterprise_mock.db"))

_lock = threading.Lock()

SCHEMA = """
-- HRMS ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS employees (
    employee_id TEXT PRIMARY KEY, first_name TEXT, last_name TEXT, email TEXT,
    phone TEXT, designation TEXT, band TEXT, department TEXT, business_unit TEXT,
    location TEXT, office TEXT, work_mode TEXT, date_of_joining TEXT,
    manager_id TEXT, hr_partner_id TEXT, employment_type TEXT, probation_end TEXT,
    current_address TEXT, emergency_contact TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS onboarding_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id TEXT, task TEXT,
    owner TEXT, due_date TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS record_change_requests (
    request_id TEXT PRIMARY KEY, employee_id TEXT, field TEXT, old_value TEXT,
    new_value TEXT, status TEXT, approved_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS leave_balances (
    employee_id TEXT, leave_type TEXT, entitled REAL, availed REAL, pending REAL,
    PRIMARY KEY (employee_id, leave_type)
);
CREATE TABLE IF NOT EXISTS leave_requests (
    request_id TEXT PRIMARY KEY, employee_id TEXT, leave_type TEXT, start_date TEXT,
    end_date TEXT, days REAL, half_day INTEGER, reason TEXT, status TEXT,
    approved_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS holidays (
    holiday_date TEXT, name TEXT, location TEXT, kind TEXT
);
-- Payroll ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS salary_structures (
    employee_id TEXT PRIMARY KEY, annual_ctc REAL, components_json TEXT,
    tax_regime TEXT, bank_name TEXT, bank_account_masked TEXT, ifsc TEXT
);
CREATE TABLE IF NOT EXISTS payslips (
    employee_id TEXT, month TEXT, paid_days REAL, lop_days REAL,
    earnings_json TEXT, deductions_json TEXT, gross REAL, total_deductions REAL,
    net_pay REAL, released_on TEXT, PRIMARY KEY (employee_id, month)
);
CREATE TABLE IF NOT EXISTS pf_accounts (
    employee_id TEXT PRIMARY KEY, uan TEXT, pf_number TEXT, uan_activated INTEGER,
    nomination_filed INTEGER, employee_share REAL, employer_share REAL,
    pension_share REAL, last_contribution_month TEXT
);
CREATE TABLE IF NOT EXISTS transport_claims (
    claim_id TEXT PRIMARY KEY, employee_id TEXT, month TEXT, amount REAL,
    mode TEXT, remarks TEXT, status TEXT, approved_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS bank_change_requests (
    request_id TEXT PRIMARY KEY, employee_id TEXT, bank_name TEXT,
    account_masked TEXT, ifsc TEXT, status TEXT, approved_by TEXT, created_at TEXT
);
-- Timesheet -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS projects (
    project_code TEXT PRIMARY KEY, name TEXT, client TEXT, billable INTEGER
);
CREATE TABLE IF NOT EXISTS project_allocations (
    employee_id TEXT, project_code TEXT, allocation_pct INTEGER,
    PRIMARY KEY (employee_id, project_code)
);
CREATE TABLE IF NOT EXISTS timesheet_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id TEXT, work_date TEXT,
    project_code TEXT, hours REAL, note TEXT
);
CREATE TABLE IF NOT EXISTS timesheet_weeks (
    employee_id TEXT, week_start TEXT, status TEXT, submitted_at TEXT,
    PRIMARY KEY (employee_id, week_start)
);
-- ITSM (IT TIMS) -------------------------------------------------------
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY, employee_id TEXT, category TEXT, summary TEXT,
    description TEXT, priority TEXT, status TEXT, assignment_group TEXT,
    created_at TEXT, updated_at TEXT, resolution TEXT
);
CREATE TABLE IF NOT EXISTS app_catalog (
    app_code TEXT PRIMARY KEY, name TEXT, description TEXT, privileged INTEGER,
    fulfilment_days INTEGER
);
CREATE TABLE IF NOT EXISTS access_requests (
    request_id TEXT PRIMARY KEY, employee_id TEXT, app_code TEXT, role TEXT,
    justification TEXT, status TEXT, approved_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS assets (
    asset_tag TEXT PRIMARY KEY, employee_id TEXT, asset_type TEXT, model TEXT,
    serial_no TEXT, assigned_on TEXT, status TEXT
);
-- LMS -------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS courses (
    course_code TEXT PRIMARY KEY, title TEXT, category TEXT, mandatory INTEGER,
    duration_mins INTEGER, due_days_from_joining INTEGER, provider TEXT
);
CREATE TABLE IF NOT EXISTS enrollments (
    employee_id TEXT, course_code TEXT, status TEXT, progress_pct INTEGER,
    due_date TEXT, completed_on TEXT, enrolled_on TEXT,
    PRIMARY KEY (employee_id, course_code)
);
-- Logistics ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS transport_routes (
    route_id TEXT PRIMARY KEY, location TEXT, name TEXT, pickup_points_json TEXT,
    shifts_json TEXT, seats_available INTEGER
);
CREATE TABLE IF NOT EXISTS transport_registrations (
    registration_id TEXT PRIMARY KEY, employee_id TEXT, route_id TEXT,
    pickup_point TEXT, shift TEXT, effective_from TEXT, status TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS id_cards (
    employee_id TEXT PRIMARY KEY, card_number TEXT, status TEXT,
    collection_point TEXT, photo_uploaded INTEGER, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS workspaces (
    employee_id TEXT PRIMARY KEY, campus TEXT, tower TEXT, floor TEXT,
    desk TEXT, locker TEXT, allocated_on TEXT
);
CREATE TABLE IF NOT EXISTS shipments (
    shipment_id TEXT PRIMARY KEY, employee_id TEXT, item TEXT, courier TEXT,
    awb TEXT, status TEXT, dispatched_on TEXT, expected_by TEXT
);
CREATE TABLE IF NOT EXISTS service_requests (
    request_id TEXT PRIMARY KEY, employee_id TEXT, category TEXT, description TEXT,
    status TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS sequences (name TEXT PRIMARY KEY, value INTEGER);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_schema() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def rows(sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    with _lock, connect() as conn:
        return [_decode(dict(r)) for r in conn.execute(sql, params).fetchall()]


def row(sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    result = rows(sql, params)
    return result[0] if result else None


def execute(sql: str, params: tuple | list = ()) -> None:
    with _lock, connect() as conn:
        conn.execute(sql, params)
        conn.commit()


def next_id(name: str, prefix: str, start: int) -> str:
    """Generate human-looking reference numbers such as LV-2026-004512."""
    with _lock, connect() as conn:
        cur = conn.execute("SELECT value FROM sequences WHERE name=?", (name,)).fetchone()
        value = (cur["value"] if cur else start) + 1
        conn.execute("INSERT OR REPLACE INTO sequences(name, value) VALUES (?, ?)", (name, value))
        conn.commit()
    return f"{prefix}{value:06d}"


def _decode(record: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for key, value in record.items():
        if key.endswith("_json") and isinstance(value, str):
            out[key[:-5]] = json.loads(value)
        else:
            out[key] = value
    return out
