"""Keyword fallback for intent detection.

Used only when the LLM planner returns unusable output (malformed JSON or unknown
intents), so a small local model never leaves the employee without an answer.
"""
from __future__ import annotations

import re

RULES: list[tuple[str, list[str]]] = [
    ("human_handoff", [r"\b(talk|speak|connect)\b.*\b(human|person|someone|hr|agent)\b", r"\bescalate\b"]),
    ("apply_leave", [r"\b(apply|take|book|need|want)\b.*\b(leave|day off|off on)\b"]),
    ("cancel_leave", [r"\bcancel\b.*\bleave\b", r"\bLV-\d{4}-\d{6}\b"]),
    ("get_leave_balance", [r"\bleave balance\b", r"\bhow many (leaves|days)\b", r"\bleaves? (left|remaining)\b"]),
    ("list_my_leave_requests", [r"\b(status|history)\b.*\bleave\b", r"\bmy leave requests?\b"]),
    ("get_holiday_calendar", [r"\bholiday", r"\bnext (public )?holiday\b"]),
    ("get_onboarding_checklist", [r"\bonboarding (checklist|tasks?|status)\b", r"\bpending .*onboarding\b"]),
    ("request_personal_record_update", [r"\b(update|change)\b.*\b(address|phone|mobile|emergency contact)\b"]),
    ("get_my_profile", [r"\bmy (manager|hrbp|hr partner|profile|employee id)\b", r"\bprobation\b", r"\bwho is my\b"]),
    ("request_bank_account_change", [r"\b(change|update)\b.*\bbank\b"]),
    ("submit_transport_allowance_claim", [r"\bclaim\b.*\b(transport|travel|conveyance)\b"]),
    ("get_pf_details", [r"\b(pf|uan|provident fund|epf)\b"]),
    ("get_salary_structure", [r"\b(ctc|salary (structure|breakup|break-up)|tax regime)\b"]),
    ("get_payslip", [r"\bpay ?slip\b", r"\bnet pay\b", r"\bsalary\b"]),
    ("submit_timesheet_week", [r"\bsubmit\b.*\btimesheet\b"]),
    ("log_timesheet_hours", [r"\b(log|fill|book|add)\b.*\b(hours|hrs|timesheet)\b"]),
    ("get_pending_timesheets", [r"\b(pending|missing|unsubmitted)\b.*\btimesheets?\b"]),
    ("list_my_projects", [r"\bproject codes?\b", r"\bmy projects?\b"]),
    ("get_timesheet_week", [r"\btimesheet\b"]),
    ("request_application_access", [r"\b(need|request|get|give me)\b.*\baccess\b"]),
    ("list_requestable_applications", [r"\b(which|what) (apps|applications)\b"]),
    ("get_my_it_tickets", [r"\b(status|update)\b.*\bticket\b", r"\bmy tickets\b", r"\bTIMS-[A-Z]+-\d+\b"]),
    ("create_it_ticket", [r"\b(raise|create|log|open)\b.*\bticket\b", r"\b(not working|broken|unable to|can't|cannot|error)\b"]),
    ("get_my_assets", [r"\basset", r"\blaptop (tag|details|serial)\b"]),
    ("enroll_in_course", [r"\benrol+\b"]),
    ("search_courses", [r"\bcourses?\b.*\b(on|about|for)\b", r"\blearn\b"]),
    ("get_my_learning", [r"\b(mandatory|compliance) (training|course)", r"\btrainings?\b", r"\bmy learning\b"]),
    ("register_for_transport", [r"\bregister\b.*\b(transport|cab|bus|route)\b"]),
    ("get_transport_routes", [r"\b(cab|bus|shuttle|transport) (routes?|timings?|service)\b", r"\broutes?\b"]),
    ("get_id_card_status", [r"\b(id|access) card\b"]),
    ("track_my_shipments", [r"\b(shipment|courier|delivery|awb|tracking)\b"]),
    ("get_my_workspace", [r"\b(desk|seat|locker|workstation)\b"]),
    ("greeting", [r"^\s*(hi|hello|hey|good (morning|afternoon|evening)|thanks|thank you)\b"]),
]

POLICY_HINTS = [r"\bpolicy\b", r"\bhow (do|can|to)\b", r"\b(eligible|eligibility|rule|allowed|deadline|when should)\b", r"\bwhat is\b"]

DOMAIN_WORDS = {
    "hr": ["leave", "holiday", "probation", "onboarding", "maternity", "paternity"],
    "payroll": ["salary", "payslip", "pf", "uan", "tax", "bank", "allowance", "insurance", "gratuity"],
    "timesheet": ["timesheet", "hours", "project code"],
    "it": ["vpn", "password", "laptop", "access", "ticket", "mfa", "software", "tims"],
    "learning": ["training", "course", "posh", "certification"],
    "logistics": ["transport", "cab", "id card", "desk", "locker", "parking", "shipment"],
}


def guess_domain(text: str) -> str:
    low = text.lower()
    scores = {d: sum(w in low for w in words) for d, words in DOMAIN_WORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "hr"


def classify(text: str) -> list[str]:
    low = text.lower()
    is_policy = any(re.search(p, low) for p in POLICY_HINTS)
    for intent, patterns in RULES:
        if any(re.search(p, text, re.IGNORECASE) for p in patterns):
            if is_policy and intent not in ("human_handoff", "greeting") and not re.search(r"\b(my|me|i)\b", low):
                return ["policy_question"]
            return [intent]
    return ["policy_question"] if is_policy or len(low.split()) > 3 else ["out_of_scope"]
