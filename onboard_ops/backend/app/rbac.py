"""Role-based access control.

Every user is also an employee, so all roles get self-service tools. Some roles
get extra permissions (approving, handling escalations, reading the audit log).
Interns are deliberately restricted to show the validate step blocking actions.
"""
from __future__ import annotations

SELF_SERVICE_TOOLS = {
    # HR
    "get_my_profile", "get_onboarding_checklist", "get_leave_balance", "list_my_leave_requests",
    "get_holiday_calendar", "apply_leave", "cancel_leave", "request_personal_record_update",
    # Payroll
    "get_payslip", "get_salary_structure", "get_pf_details", "submit_transport_allowance_claim",
    "request_bank_account_change",
    # Timesheet
    "get_timesheet_week", "get_pending_timesheets", "list_my_projects", "log_timesheet_hours", "submit_timesheet_week",
    # IT
    "create_it_ticket", "get_my_it_tickets", "list_requestable_applications", "request_application_access", "get_my_assets",
    # Learning
    "get_my_learning", "search_courses", "enroll_in_course",
    # Logistics
    "get_transport_routes", "register_for_transport", "get_id_card_status", "get_my_workspace",
    "track_my_shipments", "raise_admin_service_request",
    # Knowledge
    "search_policies",
}

INTERN_BLOCKED_TOOLS = {"submit_transport_allowance_claim", "request_bank_account_change", "get_pf_details"}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "intern": {"chat"},
    "employee": {"chat"},
    "manager": {"chat", "approve:manager"},
    "hr": {"chat", "approve:hr", "escalations:hr", "escalations:general"},
    "payroll": {"chat", "approve:payroll", "escalations:payroll"},
    "it_support": {"chat", "escalations:it"},
    "admin": {"chat", "approve:manager", "approve:hr", "approve:payroll", "escalations:hr", "escalations:payroll",
              "escalations:it", "escalations:general", "audit:read"},
}

ROLES = tuple(ROLE_PERMISSIONS)


def allowed_tools(role: str) -> set[str]:
    tools = set(SELF_SERVICE_TOOLS)
    if role == "intern":
        tools -= INTERN_BLOCKED_TOOLS
    return tools


def can_use_tool(role: str, tool: str) -> bool:
    return tool in allowed_tools(role)


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())


def escalation_roles_for(role: str) -> list[str]:
    """Which escalation queues (assigned_role values) a role can see."""
    perms = ROLE_PERMISSIONS.get(role, set())
    return [p.split(":", 1)[1] for p in perms if p.startswith("escalations:")]
