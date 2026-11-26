"""Demo user accounts. Each user maps to an employee in the (mock) HRMS.

Run:  python -m app.seed            (create missing users)
      python -m app.seed --reset    (reset all demo passwords)

Demo password for every account: Onboard@2026  (change it for any shared environment).
"""
from __future__ import annotations

import argparse
import os

from sqlalchemy import select

from .db import SessionLocal, User, init_db
from .security import hash_password

DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "Onboard@2026")

USERS = [
    # username, display name, employee id, role, what to try
    ("ananya.rao", "Ananya Rao", "NT10421", "employee", "New joiner (day ~45), Bengaluru, hybrid"),
    ("rohit.sharma", "Rohit Sharma", "NT10457", "employee", "New joiner (day ~23), Pune, remote, laptop in transit"),
    ("neha.joshi", "Neha Joshi", "NT10502", "intern", "Intern - restricted tools (no PF, transport claim, privileged access)"),
    ("vikram.menon", "Vikram Menon", "NT08812", "manager", "Reporting manager of the three joiners - approves leave/access"),
    ("priya.nair", "Priya Nair", "NT06120", "hr", "HR Business Partner - approves record changes, HR escalations"),
    ("suresh.iyer", "Suresh Iyer", "NT07345", "payroll", "Payroll Lead - approves bank changes and transport claims"),
    ("kavya.reddy", "Kavya Reddy", "NT09011", "it_support", "IT Service Desk Lead - handles IT escalations"),
    ("arjun.desai", "Arjun Desai", "NT05530", "admin", "Admin - audit log, analytics, all queues"),
]


def seed_users(reset: bool = False, quiet: bool = False) -> None:
    init_db()
    with SessionLocal() as db:
        for username, name, emp, role, _ in USERS:
            user = db.scalar(select(User).where(User.username == username))
            if user and not reset:
                continue
            if not user:
                user = User(username=username, display_name=name, employee_id=emp, role=role, password_hash="")
                db.add(user)
            user.password_hash = hash_password(DEMO_PASSWORD)
            user.role, user.failed_logins, user.locked_until = role, 0, None
        db.commit()
    if not quiet:
        print(f"Demo users ready (password: {DEMO_PASSWORD}):")
        for username, _, emp, role, note in USERS:
            print(f"  {username:<14} {role:<11} {emp}  {note}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--reset", action="store_true")
    seed_users(reset=p.parse_args().reset)
