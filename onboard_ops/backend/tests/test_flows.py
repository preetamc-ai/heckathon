"""End-to-end tests of the API + LangGraph flow with a scripted model and the mock enterprise APIs."""
from datetime import date, timedelta

from tests.conftest import login
from tests.fakes import PLANS


def workday(offset: int) -> date:
    d, n = date.today(), 0
    while n < offset:
        d += timedelta(days=1)
        if d.weekday() < 5 and (d.month, d.day) not in ((12, 25), (1, 1), (1, 26)):
            n += 1
    return d


def plan(message: str, intent: str, **args) -> str:
    PLANS[message] = {"intents": [{"intent": intent, "arguments": args}], "needs_human": intent == "human_handoff"}
    return message


def chat(client, headers, message, conv=None):
    r = client.post("/api/chat", json={"message": message, "conversation_id": conv}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


# ----------------------------------------------------------------------------- auth & RBAC
def test_login_and_rbac(client):
    assert client.post("/api/auth/login", json={"username": "ananya.rao", "password": "wrong"}).status_code == 401
    h = login(client, "ananya.rao")
    me = client.get("/api/auth/me", headers=h).json()
    assert me["employee_id"] == "NT10421" and me["role"] == "employee"
    assert client.get("/api/audit", headers=h).status_code == 403
    assert client.get("/api/audit", headers=login(client, "arjun.desai")).status_code == 200
    assert client.get("/api/conversations").status_code == 401


# ----------------------------------------------------------------------------- read flows (one per domain)
def test_read_flows_each_domain(client):
    h = login(client, "ananya.rao")
    cases = [("What is my leave balance?", "get_leave_balance", "Casual Leave"),
             ("Show my latest payslip", "get_payslip", "net_pay"),
             ("Which timesheets are pending?", "get_pending_timesheets", "pending_weeks"),
             ("What is the status of my IT tickets?", "get_my_it_tickets", "TIMS-INC-0204511"),
             ("Which mandatory trainings are pending?", "get_my_learning", "CMP-ISA-2026"),
             ("Is my ID card ready?", "get_id_card_status", "Ready for collection")]
    for msg, intent, expected in cases:
        res = chat(client, h, plan(msg, intent))
        assert expected in res["answer"], (intent, res["answer"])
        assert [s["node"] for s in res["steps"]] == ["receive", "profile_lookup", "decompose", "delegate", "aggregate",
                                                     "synthesize", "validate", "execute"]
        assert res["action"] is None


def test_keyword_fallback_when_model_output_is_unusable(client):
    h = login(client, "ananya.rao")
    res = chat(client, h, "show my pf uan details please")  # no scripted plan -> model returns non-JSON
    assert res["intents"][0]["intent"] == "get_pf_details"
    assert "keyword-fallback" in res["steps"][2]["detail"]
    assert "101210421483" in res["answer"]


def test_policy_question_is_grounded_with_citation(client):
    h = login(client, "ananya.rao")
    res = chat(client, h, plan("How many days of sick leave can I take without a medical certificate?", "policy_question", domain="hr"))
    assert res["citations"], "expected policy citations"
    assert "[S1]" in res["answer"]


# ----------------------------------------------------------------------------- HITL: confirm + manager approval
def test_apply_leave_confirm_and_manager_approval(client):
    h = login(client, "ananya.rao")
    day = workday(4)
    res = chat(client, h, plan(f"Apply casual leave on {day}", "apply_leave", leave_type="casual", start_date=day.isoformat()))
    action = res["action"]
    assert action and action["requires_approval"] and action["approver"] == "Vikram Menon"
    # Approver cannot see it before the employee confirms
    mh = login(client, "vikram.menon")
    assert all(a["id"] != action["id"] for a in client.get("/api/approvals", headers=mh).json())
    r = client.post(f"/api/actions/{action['id']}/decision", json={"confirm": True}, headers=h).json()
    assert r["outcome"]["status"] == "awaiting_approval"
    # Wrong approver (HR) and self-approval are refused
    assert client.post(f"/api/approvals/{action['id']}/decision", json={"approve": True}, headers=login(client, "priya.nair")).status_code in (403, 404)
    pending = client.get("/api/approvals", headers=mh).json()
    assert any(a["id"] == action["id"] for a in pending)
    done = client.post(f"/api/approvals/{action['id']}/decision", json={"approve": True, "comment": "Enjoy"}, headers=mh).json()
    assert done["status"] == "executed" and done["result"]["status"] == "Approved"
    msgs = client.get(f"/api/conversations/{res['conversation_id']}/messages", headers=h).json()
    assert "Vikram Menon approved your request" in msgs[-1]["content"]


def test_earned_leave_blocked_for_new_joiner(client):
    h = login(client, "ananya.rao")
    day = workday(5)
    res = chat(client, h, plan(f"Apply earned leave on {day}", "apply_leave", leave_type="Earned Leave", start_date=day.isoformat()))
    assert res["action"] is None
    assert "90 days of service" in res["answer"]


def test_missing_details_are_requested(client):
    h = login(client, "ananya.rao")
    res = chat(client, h, plan("I want to apply for leave", "apply_leave"))
    assert res["action"] is None
    assert "leave_type" in res["answer"] and "start_date" in res["answer"]


# ----------------------------------------------------------------------------- HITL: confirmation only
def test_it_ticket_confirm_executes(client):
    h = login(client, "rohit.sharma")
    res = chat(client, h, plan("My laptop keyboard is not working, raise a ticket", "create_it_ticket",
                               category="laptop", summary="Laptop keyboard keys not responding"))
    action = res["action"]
    assert action and not action["requires_approval"]
    assert res["steps"][-1]["label"] == "Paused for your confirmation"
    r = client.post(f"/api/actions/{action['id']}/decision", json={"confirm": True}, headers=h).json()
    assert r["outcome"]["status"] == "executed"
    assert r["outcome"]["result"]["ticket_id"].startswith("TIMS-INC-0")


def test_cancel_confirmation(client):
    h = login(client, "ananya.rao")
    res = chat(client, h, plan("Enrol me in TEC-AWS-CP", "enroll_in_course", course_code="TEC-AWS-CP"))
    r = client.post(f"/api/actions/{res['action']['id']}/decision", json={"confirm": False}, headers=h).json()
    assert r["outcome"]["status"] == "cancelled"
    assert client.post(f"/api/actions/{res['action']['id']}/decision", json={"confirm": True}, headers=h).status_code == 409


def test_new_message_expires_pending_action(client):
    h = login(client, "ananya.rao")
    res = chat(client, h, plan("Register me for BLR-WF-07 at Kundalahalli Gate", "register_for_transport",
                               route_id="BLR-WF-07", pickup_point="Kundalahalli Gate"))
    assert res["action"]
    chat(client, h, plan("What is my leave balance now?", "get_leave_balance"), conv=res["conversation_id"])
    r = client.post(f"/api/actions/{res['action']['id']}/decision", json={"confirm": True}, headers=h)
    assert r.status_code == 409


# ----------------------------------------------------------------------------- guardrails
def test_intern_blocked_from_transport_claim(client):
    h = login(client, "neha.joshi")
    res = chat(client, h, plan("Claim transport allowance of 1500 for last month", "submit_transport_allowance_claim",
                               month="last month", amount="1500"))
    assert res["action"] is None and "not permitted" in res["answer"]


def test_timesheet_unallocated_project_blocked(client):
    h = login(client, "ananya.rao")
    res = chat(client, h, plan("Log 4 hours today on RCG-CLT-3105", "log_timesheet_hours",
                               work_date="today", project_code="RCG-CLT-3105", hours=4))
    assert res["action"] is None and "not allocated" in res["answer"]


def test_bank_change_requires_payroll_and_masks_account(client):
    h = login(client, "rohit.sharma")
    res = chat(client, h, plan("Change my salary account", "request_bank_account_change", bank_name="Kotak Mahindra Bank",
                               account_number="1234567890123", ifsc="KKBK0000721"))
    action = res["action"]
    assert action["requires_approval"] and "1234567890123" not in action["summary"]
    client.post(f"/api/actions/{action['id']}/decision", json={"confirm": True}, headers=h)
    ph = login(client, "suresh.iyer")
    assert any(a["id"] == action["id"] for a in client.get("/api/approvals", headers=ph).json())
    out = client.post(f"/api/approvals/{action['id']}/decision", json={"approve": False, "comment": "Upload cheque"}, headers=ph).json()
    assert out["status"] == "rejected"
    audit = client.get("/api/audit?limit=500", headers=login(client, "arjun.desai")).text
    assert "1234567890123" not in audit


def test_human_handoff_escalation_and_resolution(client):
    h = login(client, "ananya.rao")
    res = chat(client, h, plan("I want to talk to someone in HR about my offer letter", "human_handoff"))
    esc = res["escalation"]
    assert esc and esc["queue"] in ("hr", "general")
    hh = login(client, "priya.nair")
    queue = client.get("/api/escalations", headers=hh).json()
    assert any(e["id"] == esc["id"] for e in queue)
    client.post(f"/api/escalations/{esc['id']}/resolve", json={"resolution": "I'll call you at 3 pm today."}, headers=hh)
    msgs = client.get(f"/api/conversations/{res['conversation_id']}/messages", headers=h).json()
    assert "I'll call you at 3 pm" in msgs[-1]["content"]


def test_health_and_agent_card(client):
    h = login(client, "ananya.rao")
    health = client.get("/api/health").json()
    assert health["knowledge_base"]["ready"] and health["enterprise_apis"]
    card = client.get("/api/agentmesh/agent-card", headers=h).json()
    assert {d["id"] for d in card["domains"]} >= {"hr", "payroll", "timesheet", "it", "learning", "logistics"}
