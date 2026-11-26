"""Seed the mock enterprise systems with realistic, internally consistent data.

All people, companies, account numbers and IDs are fictional. Dates are generated
relative to the day you run the seed so the data always looks current
(e.g. a new joiner who joined ~6 weeks ago with an overdue training).

Run:  python -m enterprise_mock.seed --reset
"""
from __future__ import annotations

import argparse
import calendar
import json
from datetime import date, datetime, timedelta

from . import db

TODAY = date.today()


def d(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


# --------------------------------------------------------------------------
# People
# --------------------------------------------------------------------------
EMPLOYEES = [
    # id, first, last, designation, band, department, BU, location, office, mode, doj, manager, type, phone
    ("NT10421", "Ananya", "Rao", "Associate Software Engineer", "B1", "Digital Engineering",
     "Banking & Financial Services", "Bengaluru", "Whitefield Campus - Tower B", "Hybrid",
     d(-45), "NT08812", "Full-time", "+91 98450 21763"),
    ("NT10457", "Rohit", "Sharma", "Business Analyst", "B2", "Consulting",
     "Retail & Consumer", "Pune", "Hinjewadi Phase 2 - Building 4", "Remote",
     d(-23), "NT08812", "Full-time", "+91 98220 47195"),
    ("NT10502", "Neha", "Joshi", "Intern - Data Engineering", "INT", "Digital Engineering",
     "Banking & Financial Services", "Bengaluru", "Whitefield Campus - Tower B", "On-site",
     d(-10), "NT08812", "Intern", "+91 99001 38842"),
    ("NT08812", "Vikram", "Menon", "Engineering Manager", "B5", "Digital Engineering",
     "Banking & Financial Services", "Bengaluru", "Whitefield Campus - Tower B", "Hybrid",
     "2019-07-15", "NT05530", "Full-time", "+91 98860 11274"),
    ("NT06120", "Priya", "Nair", "HR Business Partner", "B4", "People Operations",
     "Corporate Functions", "Bengaluru", "Whitefield Campus - Tower A", "Hybrid",
     "2018-03-01", "NT05530", "Full-time", "+91 98455 60231"),
    ("NT07345", "Suresh", "Iyer", "Payroll Lead", "B4", "Finance Shared Services",
     "Corporate Functions", "Bengaluru", "Whitefield Campus - Tower A", "On-site",
     "2017-09-11", "NT05530", "Full-time", "+91 98441 77390"),
    ("NT09011", "Kavya", "Reddy", "IT Service Desk Lead", "B4", "IT Infrastructure Services",
     "Corporate Functions", "Hyderabad", "Gachibowli - Block C", "On-site",
     "2020-01-06", "NT05530", "Full-time", "+91 99490 22618"),
    ("NT05530", "Arjun", "Desai", "Director - Delivery", "B7", "Delivery Excellence",
     "Banking & Financial Services", "Bengaluru", "Whitefield Campus - Tower B", "Hybrid",
     "2014-06-02", "", "Full-time", "+91 98450 90012"),
]

CTC = {"NT10421": 960000, "NT10457": 1150000, "NT10502": 0, "NT08812": 3450000,
       "NT06120": 2100000, "NT07345": 2250000, "NT09011": 1980000, "NT05530": 6200000}
STIPEND = {"NT10502": 35000}  # interns get a monthly stipend, no PF

ADDRESSES = {
    "NT10421": "Flat 304, Prestige Shantiniketan, Whitefield Main Road, Bengaluru 560048",
    "NT10457": "B-702, Kumar Primus, Baner Road, Pune 411045",
    "NT10502": "PG Room 12, Sai Comforts, Kundalahalli Gate, Bengaluru 560037",
}


def _tax_new_regime(annual_taxable: float) -> float:
    """FY 2025-26 new-regime slabs with Sec 87A rebate up to Rs 12 lakh."""
    if annual_taxable <= 1200000:
        return 0.0
    slabs = [(400000, 0.0), (800000, 0.05), (1200000, 0.10), (1600000, 0.15),
             (2000000, 0.20), (2400000, 0.25), (float("inf"), 0.30)]
    tax, prev = 0.0, 0
    for upper, rate in slabs:
        if annual_taxable > prev:
            tax += (min(annual_taxable, upper) - prev) * rate
        prev = upper
    return round(tax * 1.04, 0)  # 4% health & education cess


def monthly_components(emp_id: str) -> dict:
    if emp_id in STIPEND:
        return {"earnings": {"Stipend": STIPEND[emp_id]}, "employer_pf": 0}
    ctc = CTC[emp_id]
    basic = round(ctc * 0.40 / 12)
    hra = round(basic * 0.50)
    employer_pf = round(basic * 0.12)
    special = round(ctc / 12 - basic - hra - employer_pf)
    return {"earnings": {"Basic": basic, "House Rent Allowance": hra, "Special Allowance": special},
            "employer_pf": employer_pf}


def build_payslip(emp_id: str, location: str, month_start: date, doj: date) -> dict:
    days_in_month = calendar.monthrange(month_start.year, month_start.month)[1]
    first_paid = max(doj, month_start)
    paid_days = days_in_month - (first_paid - month_start).days
    factor = paid_days / days_in_month
    comp = monthly_components(emp_id)
    earnings = {k: round(v * factor) for k, v in comp["earnings"].items()}
    gross = sum(earnings.values())
    deductions: dict[str, float] = {}
    if emp_id not in STIPEND:
        deductions["Employee PF (12% of Basic)"] = round(earnings["Basic"] * 0.12)
        deductions["Professional Tax"] = 200 if location == "Bengaluru" else 200
        annual_gross = sum(comp["earnings"].values()) * 12
        deductions["Income Tax (TDS)"] = round(_tax_new_regime(annual_gross - 75000) / 12 * factor)
    deductions = {k: v for k, v in deductions.items() if v}
    total_ded = sum(deductions.values())
    last_day = date(month_start.year, month_start.month, days_in_month)
    while last_day.weekday() >= 5:
        last_day -= timedelta(days=1)
    return {"paid_days": paid_days, "lop_days": 0, "earnings": earnings, "deductions": deductions,
            "gross": gross, "total_deductions": total_ded, "net_pay": gross - total_ded,
            "released_on": last_day.isoformat()}


def months_back(n: int) -> list[date]:
    out, cur = [], date(TODAY.year, TODAY.month, 1)
    for _ in range(n):
        cur = (cur - timedelta(days=1)).replace(day=1)
        out.append(cur)
    return out


HOLIDAYS = [  # Illustrative sample calendar - verify against the official HR circular.
    ("2026-01-01", "New Year's Day", "All", "Fixed"),
    ("2026-01-15", "Makara Sankranti", "Bengaluru", "Fixed"),
    ("2026-01-26", "Republic Day", "All", "Fixed"),
    ("2026-03-04", "Holi", "Pune", "Fixed"),
    ("2026-03-19", "Ugadi", "Bengaluru", "Fixed"),
    ("2026-03-19", "Gudi Padwa", "Pune", "Fixed"),
    ("2026-03-20", "Eid-ul-Fitr", "All", "Optional"),
    ("2026-04-03", "Good Friday", "All", "Optional"),
    ("2026-05-01", "May Day / Maharashtra Day", "All", "Fixed"),
    ("2026-08-15", "Independence Day", "All", "Fixed"),
    ("2026-09-14", "Ganesh Chaturthi", "All", "Fixed"),
    ("2026-10-02", "Gandhi Jayanti", "All", "Fixed"),
    ("2026-10-20", "Vijayadashami", "All", "Fixed"),
    ("2026-11-10", "Deepavali (Balipadyami)", "Bengaluru", "Fixed"),
    ("2026-11-09", "Diwali (Lakshmi Pujan)", "Pune", "Fixed"),
    ("2026-11-24", "Guru Nanak Jayanti", "All", "Optional"),
    ("2026-12-25", "Christmas", "All", "Fixed"),
    ("2027-01-01", "New Year's Day", "All", "Fixed"),
    ("2027-01-14", "Makara Sankranti", "Bengaluru", "Fixed"),
    ("2027-01-26", "Republic Day", "All", "Fixed"),
    ("2026-01-01", "New Year's Day", "Hyderabad", "Fixed"),
]

PROJECTS = [
    ("NTD-ONB-001", "New Joiner Onboarding & Induction", "Internal", 0),
    ("BFS-CLT-2231", "Meridian Bank - Core Lending Modernization", "Meridian Bank", 1),
    ("BFS-CLT-2240", "Meridian Bank - Mobile Banking Revamp", "Meridian Bank", 1),
    ("RCG-CLT-3105", "Aurelia Retail - Order Management Assessment", "Aurelia Retail", 1),
    ("INT-LND-010", "Internal - Learning & Certification", "Internal", 0),
    ("INT-BENCH-001", "Internal - Bench / Awaiting Allocation", "Internal", 0),
]
ALLOCATIONS = [("NT10421", "NTD-ONB-001", 50), ("NT10421", "BFS-CLT-2231", 50),
               ("NT10421", "INT-LND-010", 0),
               ("NT10457", "NTD-ONB-001", 50), ("NT10457", "RCG-CLT-3105", 50),
               ("NT10502", "NTD-ONB-001", 100),
               ("NT08812", "BFS-CLT-2231", 60), ("NT08812", "BFS-CLT-2240", 40)]

APP_CATALOG = [
    ("JIRA", "Jira Software", "Agile boards, backlog and issue tracking", 0, 1),
    ("CONF", "Confluence", "Team spaces and project documentation", 0, 1),
    ("GHE", "GitHub Enterprise", "Source code repositories (org: nimbus-bfs)", 0, 1),
    ("JENKINS", "Jenkins CI", "Build pipelines for BFS projects", 0, 2),
    ("AWS-SBX", "AWS Sandbox Account", "Personal non-production sandbox (USD 50/month cap)", 0, 2),
    ("AWS-PROD-RO", "AWS Production (Read-only)", "Read-only console access to client production", 1, 5),
    ("POWERBI", "Power BI Pro Licence", "Report authoring and publishing", 0, 2),
    ("SFDC", "Salesforce (Consulting Sandbox)", "CRM sandbox for functional consultants", 0, 3),
    ("DB-PROD", "Production Database Access", "Client production database (break-glass only)", 1, 7),
]

COURSES = [
    ("CMP-COBC-03", "Code of Business Conduct", "Compliance", 1, 40, 15, "Nimbus Academy"),
    ("CMP-ISA-2026", "Information Security Awareness 2026", "Compliance", 1, 45, 30, "Nimbus Academy"),
    ("CMP-POSH-01", "POSH - Prevention of Sexual Harassment at Workplace", "Compliance", 1, 60, 30, "Nimbus Academy"),
    ("CMP-DPDP-02", "Data Privacy & DPDP Act Essentials", "Compliance", 1, 50, 45, "Nimbus Academy"),
    ("CMP-ABAC-01", "Anti-Bribery & Anti-Corruption", "Compliance", 1, 30, 60, "Nimbus Academy"),
    ("TEC-PY-201", "Python for Data Engineering", "Technical", 0, 600, None, "Nimbus Academy"),
    ("TEC-AWS-CP", "AWS Cloud Practitioner - Exam Prep", "Technical", 0, 840, None, "AWS Skill Builder"),
    ("TEC-GENAI-101", "Generative AI Fundamentals for Engineers", "Technical", 0, 240, None, "Nimbus Academy"),
    ("TEC-JAVA-301", "Spring Boot Microservices in Practice", "Technical", 0, 720, None, "Nimbus Academy"),
    ("TEC-AGILE-100", "Agile & Scrum Essentials", "Process", 0, 180, None, "Nimbus Academy"),
    ("SFT-COMM-110", "Business Communication & Email Etiquette", "Behavioural", 0, 120, None, "Nimbus Academy"),
    ("SFT-CLIENT-120", "Client Interaction Skills for Consultants", "Behavioural", 0, 150, None, "Nimbus Academy"),
]

ROUTES = [
    ("BLR-WF-07", "Bengaluru", "Marathahalli - Whitefield",
     ["Marathahalli Bridge", "Kundalahalli Gate", "ITPL Main Road", "Hope Farm Junction"],
     ["General (09:00-18:00)", "Shift B (14:00-23:00)"], 6),
    ("BLR-WF-12", "Bengaluru", "Indiranagar - Whitefield",
     ["Indiranagar 100 Feet Road", "HAL Old Airport Road", "Kadugodi"], ["General (09:00-18:00)"], 0),
    ("BLR-WF-15", "Bengaluru", "HSR Layout - Whitefield via ORR",
     ["HSR Layout Sector 1", "Bellandur Gate", "Kadubeesanahalli", "Brookefield"],
     ["General (09:00-18:00)", "Shift B (14:00-23:00)"], 4),
    ("PUN-HJ-03", "Pune", "Aundh - Hinjewadi", ["Aundh ITI Road", "Baner Pashan Link Road", "Wakad Bridge"],
     ["General (09:00-18:00)"], 5),
    ("PUN-HJ-05", "Pune", "Kothrud - Hinjewadi", ["Kothrud Depot", "Chandni Chowk", "Bavdhan"],
     ["General (09:00-18:00)"], 3),
    ("HYD-GB-02", "Hyderabad", "Kukatpally - Gachibowli", ["KPHB Colony", "JNTU", "Hitech City MMTS"],
     ["General (09:00-18:00)"], 7),
]


def seed(reset: bool = False) -> None:
    if reset and db.DB_PATH.exists():
        db.DB_PATH.unlink()
    db.init_schema()
    if db.row("SELECT 1 AS x FROM employees LIMIT 1"):
        print("Enterprise mock already seeded (use --reset to rebuild).")
        return

    now = datetime.now().isoformat(timespec="seconds")
    for (eid, fn, ln, desig, band, dept, bu, loc, office, mode, doj, mgr, etype, phone) in EMPLOYEES:
        doj_d = date.fromisoformat(doj)
        prob = (doj_d + timedelta(days=180)).isoformat() if etype == "Full-time" else (doj_d + timedelta(days=180)).isoformat()
        db.execute(
            "INSERT INTO employees VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (eid, fn, ln, f"{fn.lower()}.{ln.lower()}@nimbustech.example", phone, desig, band, dept, bu,
             loc, office, mode, doj, mgr or None, "NT06120", etype, prob,
             ADDRESSES.get(eid, f"{loc}, India"),
             json.dumps({"name": "On file", "relation": "Parent", "phone": "+91 9XXXX XXXXX"}), "Active"))

        # ---- leave balances -------------------------------------------------
        if doj_d.year == TODAY.year:
            months_left = 12 - doj_d.month + 1
            completed = max(0, (TODAY.year - doj_d.year) * 12 + TODAY.month - doj_d.month - (1 if TODAY.day < doj_d.day else 0))
        else:
            months_left, completed = 12, TODAY.month - 1
        prorate = lambda days: round(days * months_left / 12 * 2) / 2  # noqa: E731
        if etype == "Intern":
            balances = [("Casual Leave", 1, 0), ("Sick Leave", 1, 0)]
        elif doj_d.year == TODAY.year:
            balances = [("Casual Leave", prorate(8), 0), ("Sick Leave", prorate(8), 1 if eid == "NT10421" else 0),
                        ("Earned Leave", 1.5 * completed, 0), ("Optional Holiday", 1, 0)]
        else:
            balances = [("Casual Leave", 8, 5), ("Sick Leave", 8, 2), ("Earned Leave", 1.5 * completed + 6, 10),
                        ("Optional Holiday", 2, 1), ("Compensatory Off", 1, 0)]
        for lt, ent, avl in balances:
            db.execute("INSERT INTO leave_balances VALUES (?,?,?,?,?)", (eid, lt, ent, avl, 0))

        # ---- payroll ----------------------------------------------------------
        comp = monthly_components(eid)
        banks = {"NT10421": ("HDFC Bank", "XXXXXXXX4417", "HDFC0001753"),
                 "NT10457": ("ICICI Bank", "XXXXXXXX9021", "ICIC0000521"),
                 "NT10502": ("State Bank of India", "XXXXXXX6630", "SBIN0040317")}
        bank = banks.get(eid, ("Axis Bank", "XXXXXXXX" + eid[-4:], "UTIB0000009"))
        db.execute("INSERT INTO salary_structures VALUES (?,?,?,?,?,?,?)",
                   (eid, CTC[eid] or STIPEND.get(eid, 0) * 12,
                    json.dumps({"monthly_earnings": comp["earnings"], "employer_pf_monthly": comp["employer_pf"],
                                "gratuity_note": "Gratuity is payable after 5 years of continuous service and is not part of monthly pay.",
                                "variable_pay_note": "Annual performance bonus (if eligible) is paid in June and is outside the CTC shown."}),
                    "New Regime (default)", *bank))
        for m in months_back(3):
            month_end = date(m.year, m.month, calendar.monthrange(m.year, m.month)[1])
            if month_end < doj_d:
                continue
            slip = build_payslip(eid, loc, m, doj_d)
            db.execute("INSERT INTO payslips VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (eid, m.strftime("%Y-%m"), slip["paid_days"], slip["lop_days"], json.dumps(slip["earnings"]),
                        json.dumps(slip["deductions"]), slip["gross"], slip["total_deductions"], slip["net_pay"],
                        slip["released_on"]))
        if etype != "Intern":
            months_service = max(1, (TODAY.year - doj_d.year) * 12 + TODAY.month - doj_d.month - 1)
            basic = comp["earnings"].get("Basic", 0)
            if doj_d.year == TODAY.year:  # new joiner: exactly what was deducted on payslips so far
                slips = db.rows("SELECT deductions_json, paid_days FROM payslips WHERE employee_id=?", (eid,))
                emp_share = sum(s["deductions"].get("Employee PF (12% of Basic)", 0) for s in slips)
                pension = round(sum(min(15000, basic) * 0.0833 * s["paid_days"] / 30 for s in slips))
            else:
                emp_share = round(basic * 0.12 * months_service)
                pension = round(min(15000, basic) * 0.0833 * months_service)
            db.execute("INSERT INTO pf_accounts VALUES (?,?,?,?,?,?,?,?,?)",
                       (eid, f"1012{eid[2:]}{'4' if eid=='NT10421' else '7'}83", f"KN/BNG/0058214/000/00{eid[2:]}",
                        0 if doj_d.year == TODAY.year else 1, 0 if doj_d.year == TODAY.year else 1,
                        emp_share, emp_share - pension, pension, months_back(1)[0].strftime("%Y-%m")))

    # ---- onboarding checklists for new joiners --------------------------------
    for eid in ("NT10421", "NT10457", "NT10502"):
        doj_d = date.fromisoformat(db.row("SELECT date_of_joining FROM employees WHERE employee_id=?", (eid,))["date_of_joining"])
        tasks = [
            ("Complete pre-joining document verification", "HR Operations", 0, "Completed"),
            ("Submit PAN, Aadhaar and bank details in HRMS", "Employee", 3, "Completed"),
            ("Laptop handover and software setup", "IT Service Desk", 1, "Completed" if eid != "NT10457" else "In progress"),
            ("Meet your onboarding buddy and manager (1:1)", "Manager", 5, "Completed"),
            ("Complete Code of Business Conduct course", "Employee", 15, "Completed" if eid == "NT10421" else "Pending"),
            ("Activate UAN and file EPF e-nomination", "Employee", 30, "Pending"),
            ("Complete all mandatory compliance trainings", "Employee", 60, "In progress"),
            ("Register for company transport or opt for transport allowance", "Employee", 30, "Pending"),
            ("Collect ID / access card", "Employee", 14, "Pending"),
            ("Choose tax regime and submit investment declaration", "Employee", 30, "Pending"),
            ("Submit timesheets every week", "Employee", 7, "In progress"),
            ("30-60-90 day check-in with HR Business Partner", "HR Business Partner", 90, "Scheduled"),
        ]
        for task, owner, due, status in tasks:
            db.execute("INSERT INTO onboarding_tasks(employee_id, task, owner, due_date, status) VALUES (?,?,?,?,?)",
                       (eid, task, owner, (doj_d + timedelta(days=due)).isoformat(), status))

    # ---- leave history ---------------------------------------------------------
    db.execute("INSERT INTO leave_requests VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               ("LV-2026-004391", "NT10421", "Sick Leave", d(-20), d(-20), 1, 0, "Fever", "Approved", "NT08812", d(-20)))
    db.execute("INSERT INTO leave_requests VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               ("LV-2026-003118", "NT08812", "Earned Leave", "2026-10-19", "2026-10-23", 4, 0, "Family function", "Approved", "NT05530", "2026-09-30"))
    db.execute("INSERT INTO sequences VALUES ('leave', 4512)")

    for row_ in HOLIDAYS:
        db.execute("INSERT INTO holidays VALUES (?,?,?,?)", row_)

    # ---- timesheets -------------------------------------------------------------
    for p in PROJECTS:
        db.execute("INSERT INTO projects VALUES (?,?,?,?)", p)
    for a in ALLOCATIONS:
        db.execute("INSERT INTO project_allocations VALUES (?,?,?)", a)
    this_week = monday(TODAY)
    for eid, projects in (("NT10421", ["NTD-ONB-001", "BFS-CLT-2231"]), ("NT10457", ["NTD-ONB-001", "RCG-CLT-3105"]),
                          ("NT10502", ["NTD-ONB-001"])):
        doj_d = date.fromisoformat(db.row("SELECT date_of_joining FROM employees WHERE employee_id=?", (eid,))["date_of_joining"])
        week = monday(doj_d)
        while week <= this_week:
            last_week = week == this_week - timedelta(days=7)
            if week == this_week:
                status, days = "Draft", [week + timedelta(days=i) for i in range(min(TODAY.weekday(), 5))]
            elif last_week and eid == "NT10421":
                status, days = "Draft", [week + timedelta(days=i) for i in range(3)]  # missing Thu/Fri
            elif last_week and eid == "NT10457":
                status, days = "Not started", []
            else:
                status, days = "Approved", [week + timedelta(days=i) for i in range(5)]
            for day in days:
                if day < doj_d:
                    continue
                for idx, proj in enumerate(projects):
                    hrs = 8 / len(projects)
                    db.execute("INSERT INTO timesheet_entries(employee_id, work_date, project_code, hours, note) VALUES (?,?,?,?,?)",
                               (eid, day.isoformat(), proj, hrs, "Induction sessions" if proj == "NTD-ONB-001" else "Sprint tasks"))
            db.execute("INSERT INTO timesheet_weeks VALUES (?,?,?,?)",
                       (eid, week.isoformat(), status, (week + timedelta(days=4)).isoformat() if status == "Approved" else None))
            week += timedelta(days=7)

    # ---- ITSM ---------------------------------------------------------------------
    for app in APP_CATALOG:
        db.execute("INSERT INTO app_catalog VALUES (?,?,?,?,?)", app)
    tickets = [
        ("TIMS-INC-0204511", "NT10421", "Network / VPN", "Unable to connect to GlobalProtect VPN from home network",
         "VPN portal times out after MFA prompt.", "P3", "Resolved", "Network Operations", d(-30), d(-29),
         "Re-provisioned VPN certificate; user confirmed connectivity."),
        ("TIMS-REQ-0204590", "NT10421", "Software Installation", "Install IntelliJ IDEA Ultimate",
         "Required for Core Lending Modernization project.", "P4", "In Progress", "Desktop Support", d(-3), d(-1), None),
        ("TIMS-INC-0205102", "NT10457", "Email / Outlook", "Outlook calendar not syncing on mobile",
         "Meeting invites not visible in Outlook mobile app.", "P3", "Open", "Messaging Team", d(-2), d(-2), None),
    ]
    for t in tickets:
        db.execute("INSERT INTO tickets VALUES (?,?,?,?,?,?,?,?,?,?,?)", t)
    db.execute("INSERT INTO sequences VALUES ('ticket', 205240)")
    for ar in [("TIMS-AR-0031207", "NT10421", "GHE", "Developer", "Project onboarding", "Fulfilled", "NT08812", d(-40)),
               ("TIMS-AR-0031208", "NT10421", "JIRA", "User", "Project onboarding", "Fulfilled", "NT08812", d(-40)),
               ("TIMS-AR-0031355", "NT10457", "JIRA", "User", "Project onboarding", "Fulfilled", "NT08812", d(-20))]:
        db.execute("INSERT INTO access_requests VALUES (?,?,?,?,?,?,?,?)", ar)
    db.execute("INSERT INTO sequences VALUES ('access', 31420)")
    for asset in [("NT-LT-58213", "NT10421", "Laptop", "Dell Latitude 7450 (Core Ultra 7, 32 GB, 512 GB SSD)", "7H2KQX3", d(-45), "Assigned"),
                  ("NT-HS-20417", "NT10421", "Headset", "Jabra Evolve2 40 SE", "JB24-118204", d(-45), "Assigned"),
                  ("NT-LT-58377", "NT10457", "Laptop", "Lenovo ThinkPad T14 Gen 5 (Ryzen 7, 32 GB)", "PF4WZ2LA", d(-2), "In transit"),
                  ("NT-LT-58402", "NT10502", "Laptop", "Dell Latitude 5450 (Core Ultra 5, 16 GB)", "9J7LMR2", d(-10), "Assigned")]:
        db.execute("INSERT INTO assets VALUES (?,?,?,?,?,?,?)", asset)

    # ---- LMS ----------------------------------------------------------------------
    for c in COURSES:
        db.execute("INSERT INTO courses VALUES (?,?,?,?,?,?,?)", c)
    progress = {"NT10421": {"CMP-COBC-03": ("Completed", 100), "CMP-ISA-2026": ("In progress", 60)},
                "NT10457": {"CMP-ISA-2026": ("In progress", 25)},
                "NT10502": {"CMP-COBC-03": ("In progress", 40)}}
    for eid in ("NT10421", "NT10457", "NT10502"):
        doj_d = date.fromisoformat(db.row("SELECT date_of_joining FROM employees WHERE employee_id=?", (eid,))["date_of_joining"])
        for c in COURSES:
            if not c[3]:
                continue
            status, pct = progress.get(eid, {}).get(c[0], ("Not started", 0))
            due = (doj_d + timedelta(days=c[5])).isoformat()
            done = (doj_d + timedelta(days=9)).isoformat() if status == "Completed" else None
            db.execute("INSERT INTO enrollments VALUES (?,?,?,?,?,?,?)", (eid, c[0], status, pct, due, done, doj_d.isoformat()))
    db.execute("INSERT INTO enrollments VALUES (?,?,?,?,?,?,?)", ("NT10421", "TEC-GENAI-101", "In progress", 35, None, None, d(-12)))

    # ---- Logistics ------------------------------------------------------------------
    for r in ROUTES:
        db.execute("INSERT INTO transport_routes VALUES (?,?,?,?,?,?)", (r[0], r[1], r[2], json.dumps(r[3]), json.dumps(r[4]), r[5]))
    db.execute("INSERT INTO sequences VALUES ('transport', 8811)")
    db.execute("INSERT INTO id_cards VALUES (?,?,?,?,?,?)", ("NT10421", "NTC-4471-0421", "Ready for collection",
                                                            "Security Desk, Tower B Ground Floor (09:30-17:30)", 1, d(-2)))
    db.execute("INSERT INTO id_cards VALUES (?,?,?,?,?,?)", ("NT10457", None, "Pending photo upload",
                                                            "Will be couriered to your registered address", 0, d(-23)))
    db.execute("INSERT INTO id_cards VALUES (?,?,?,?,?,?)", ("NT10502", None, "Printing",
                                                            "Security Desk, Tower B Ground Floor (09:30-17:30)", 1, d(-4)))
    db.execute("INSERT INTO workspaces VALUES (?,?,?,?,?,?,?)", ("NT10421", "Whitefield Campus", "Tower B", "6", "6C-114", "L6-212", d(-44)))
    db.execute("INSERT INTO workspaces VALUES (?,?,?,?,?,?,?)", ("NT10502", "Whitefield Campus", "Tower B", "6", "6C-131", None, d(-9)))
    db.execute("INSERT INTO workspaces VALUES (?,?,?,?,?,?,?)", ("NT08812", "Whitefield Campus", "Tower B", "6", "6A-002 (Cabin)", "L6-010", "2019-07-15"))
    db.execute("INSERT INTO shipments VALUES (?,?,?,?,?,?,?,?)", ("SHP-2026-01877", "NT10457", "Laptop - Lenovo ThinkPad T14 Gen 5 with charger",
                                                                 "Blue Dart", "77241890315", "In transit - reached Pune hub", d(-2), d(1)))
    db.execute("INSERT INTO shipments VALUES (?,?,?,?,?,?,?,?)", ("SHP-2026-01741", "NT10421", "Welcome kit (bag, bottle, notebook)",
                                                                 "Delhivery", "1490231187720", "Delivered", d(-47), d(-44)))
    db.execute("INSERT INTO sequences VALUES ('service', 15530)")
    db.execute("INSERT INTO sequences VALUES ('claim', 7720)")
    db.execute("INSERT INTO sequences VALUES ('bank', 1290)")
    db.execute("INSERT INTO sequences VALUES ('record', 3301)")
    print(f"Enterprise mock seeded at {db.DB_PATH} ({now}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="Delete and rebuild the mock database")
    seed(parser.parse_args().reset)
