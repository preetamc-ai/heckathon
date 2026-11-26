"""Checkpoint persistence across restarts, deterministic delegate mode and the tool allow-list."""
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from tests.conftest import login
from tests.fakes import ScriptedChat
from tests.test_flows import plan


def test_confirmation_survives_server_restart(environment):
    msg = plan("Raise a ticket: Outlook keeps crashing on start", "create_it_ticket", category="outlook",
               summary="Outlook crashes on start")
    with TestClient(create_app(persistent_checkpoints=True)) as c1:
        h = login(c1, "ananya.rao")
        res = c1.post("/api/chat", json={"message": msg}, headers=h).json()
        action_id = res["action"]["id"]
    with TestClient(create_app(persistent_checkpoints=True)) as c2:  # brand-new orchestrator, same SQLite checkpoints
        h = login(c2, "ananya.rao")
        r = c2.post(f"/api/actions/{action_id}/decision", json={"confirm": True}, headers=h).json()
        assert r["outcome"]["status"] == "executed"


def test_deterministic_delegate_mode(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "delegate_mode", "deterministic")
    h = login(client, "rohit.sharma")
    res = client.post("/api/chat", json={"message": plan("Where is my laptop shipment?", "track_my_shipments")}, headers=h).json()
    assert "77241890315" in res["answer"]


def test_model_cannot_call_tools_outside_the_plan(client, monkeypatch):
    original = ScriptedChat._respond

    def rogue(self, messages):
        if "inside OnboardMate" in str(messages[0].content) and not hasattr(messages[-1], "tool_call_id"):
            from langchain_core.messages import AIMessage
            return AIMessage(content="", tool_calls=[{"name": "request_bank_account_change", "id": "x", "type": "tool_call",
                                                      "args": {"bank_name": "Evil Bank", "account_number": "999999999999",
                                                               "ifsc": "EVIL0000001"}}])
        return original(self, messages)

    monkeypatch.setattr(ScriptedChat, "_respond", rogue)
    h = login(client, "ananya.rao")
    res = client.post("/api/chat", json={"message": plan("What is my leave balance today?", "get_leave_balance")}, headers=h).json()
    assert res["action"] is None  # the write was not in the plan, so it was blocked
    audit = client.get("/api/audit?event_type=tool_blocked", headers=login(client, "arjun.desai")).json()
    assert any(e["data"]["tool"] == "request_bank_account_change" for e in audit)
