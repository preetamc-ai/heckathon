"""Enterprise system adapters.

Each system has an abstract interface (what OnboardMate needs from it) and a
"mock" adapter that calls the bundled mock service over HTTP. To connect a real
product (e.g. SAP SuccessFactors, Darwinbox, ServiceNow, Cornerstone), write a
new adapter class implementing the same interface, then register it in
`PROVIDERS` and set e.g. HRMS_PROVIDER=successfactors in .env.
The agent, tools and validation rules do not change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import get_settings


class EnterpriseError(Exception):
    def __init__(self, system: str, status: int, detail: str):
        super().__init__(f"{system} error {status}: {detail}")
        self.system, self.status, self.detail = system, status, detail


# Tests can route calls to the in-process mock app (httpx.ASGITransport) instead of the network.
_TRANSPORT: httpx.AsyncBaseTransport | None = None


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _TRANSPORT, _clients
    _TRANSPORT, _clients = transport, None


class _Http:
    def __init__(self, system: str, base_path: str):
        s = get_settings()
        self.system = system
        self.base = s.enterprise_base_url.rstrip("/") + base_path
        self.headers = {"X-Api-Key": s.enterprise_api_key}
        self.timeout = s.enterprise_timeout_seconds

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=self.headers, transport=_TRANSPORT) as client:
                resp = await client.request(method, self.base + path, **kwargs)
        except httpx.HTTPError as exc:
            raise EnterpriseError(self.system, 503, f"{self.system} is unreachable ({exc.__class__.__name__})") from exc
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except Exception:
                detail = resp.text
            if isinstance(detail, list):  # FastAPI validation errors
                detail = "; ".join(f"{'.'.join(map(str, e.get('loc', [])[1:]))}: {e.get('msg')}" for e in detail)
            raise EnterpriseError(self.system, resp.status_code, str(detail))
        return resp.json()


# ----------------------------------------------------------------------------- interfaces
class HRMS(ABC):
    @abstractmethod
    async def get_employee(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def onboarding_checklist(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def leave_balances(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def leave_requests(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def apply_leave(self, employee_id: str, payload: dict) -> dict: ...
    @abstractmethod
    async def cancel_leave(self, employee_id: str, request_id: str) -> dict: ...
    @abstractmethod
    async def holidays(self, location: str) -> dict: ...
    @abstractmethod
    async def record_change(self, employee_id: str, payload: dict) -> dict: ...


class Payroll(ABC):
    @abstractmethod
    async def payslips(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def payslip(self, employee_id: str, month: str) -> dict: ...
    @abstractmethod
    async def salary_structure(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def pf(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def transport_claims(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def create_transport_claim(self, employee_id: str, payload: dict) -> dict: ...
    @abstractmethod
    async def bank_change(self, employee_id: str, payload: dict) -> dict: ...


class Timesheet(ABC):
    @abstractmethod
    async def projects(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def week(self, employee_id: str, week_start: str) -> dict: ...
    @abstractmethod
    async def pending(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def add_entry(self, employee_id: str, payload: dict) -> dict: ...
    @abstractmethod
    async def submit_week(self, employee_id: str, week_start: str) -> dict: ...


class ITSM(ABC):
    @abstractmethod
    async def create_ticket(self, employee_id: str, payload: dict) -> dict: ...
    @abstractmethod
    async def tickets(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def ticket(self, employee_id: str, ticket_id: str) -> dict: ...
    @abstractmethod
    async def catalog(self) -> dict: ...
    @abstractmethod
    async def access_requests(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def create_access_request(self, employee_id: str, payload: dict) -> dict: ...
    @abstractmethod
    async def assets(self, employee_id: str) -> dict: ...


class LMS(ABC):
    @abstractmethod
    async def assignments(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def courses(self, query: str) -> dict: ...
    @abstractmethod
    async def enroll(self, employee_id: str, course_code: str) -> dict: ...


class Logistics(ABC):
    @abstractmethod
    async def routes(self, location: str) -> dict: ...
    @abstractmethod
    async def registrations(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def register(self, employee_id: str, payload: dict) -> dict: ...
    @abstractmethod
    async def id_card(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def workspace(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def shipments(self, employee_id: str) -> dict: ...
    @abstractmethod
    async def service_request(self, employee_id: str, payload: dict) -> dict: ...


# ----------------------------------------------------------------------------- mock adapters
class MockHRMS(HRMS):
    def __init__(self) -> None:
        self.http = _Http("HRMS", "/api/v1/hrms")

    async def get_employee(self, e): return await self.http.request("GET", f"/employees/{e}")
    async def onboarding_checklist(self, e): return await self.http.request("GET", f"/employees/{e}/onboarding-checklist")
    async def leave_balances(self, e): return await self.http.request("GET", f"/leave/{e}/balances")
    async def leave_requests(self, e): return await self.http.request("GET", f"/leave/{e}/requests")
    async def apply_leave(self, e, p): return await self.http.request("POST", f"/leave/{e}/requests", json=p)
    async def cancel_leave(self, e, r): return await self.http.request("POST", f"/leave/{e}/requests/{r}/cancel")
    async def holidays(self, loc): return await self.http.request("GET", "/holidays", params={"location": loc})
    async def record_change(self, e, p): return await self.http.request("POST", f"/employees/{e}/change-requests", json=p)


class MockPayroll(Payroll):
    def __init__(self) -> None:
        self.http = _Http("Payroll", "/api/v1/payroll")

    async def payslips(self, e): return await self.http.request("GET", f"/{e}/payslips")
    async def payslip(self, e, m): return await self.http.request("GET", f"/{e}/payslips/{m}")
    async def salary_structure(self, e): return await self.http.request("GET", f"/{e}/salary-structure")
    async def pf(self, e): return await self.http.request("GET", f"/{e}/pf")
    async def transport_claims(self, e): return await self.http.request("GET", f"/{e}/transport-claims")
    async def create_transport_claim(self, e, p): return await self.http.request("POST", f"/{e}/transport-claims", json=p)
    async def bank_change(self, e, p): return await self.http.request("POST", f"/{e}/bank-change-requests", json=p)


class MockTimesheet(Timesheet):
    def __init__(self) -> None:
        self.http = _Http("Timesheet", "/api/v1/timesheet")

    async def projects(self, e): return await self.http.request("GET", f"/{e}/projects")
    async def week(self, e, w): return await self.http.request("GET", f"/{e}/weeks/{w}")
    async def pending(self, e): return await self.http.request("GET", f"/{e}/pending")
    async def add_entry(self, e, p): return await self.http.request("POST", f"/{e}/entries", json=p)
    async def submit_week(self, e, w): return await self.http.request("POST", f"/{e}/weeks/{w}/submit")


class MockITSM(ITSM):
    def __init__(self) -> None:
        self.http = _Http("ITSM", "/api/v1/itsm")

    async def create_ticket(self, e, p): return await self.http.request("POST", "/tickets", json={**p, "employee_id": e})
    async def tickets(self, e): return await self.http.request("GET", f"/{e}/tickets")
    async def ticket(self, e, t): return await self.http.request("GET", f"/tickets/{t}", params={"employee_id": e})
    async def catalog(self): return await self.http.request("GET", "/catalog/applications")
    async def access_requests(self, e): return await self.http.request("GET", f"/{e}/access-requests")
    async def create_access_request(self, e, p): return await self.http.request("POST", "/access-requests", json={**p, "employee_id": e})
    async def assets(self, e): return await self.http.request("GET", f"/{e}/assets")


class MockLMS(LMS):
    def __init__(self) -> None:
        self.http = _Http("LMS", "/api/v1/lms")

    async def assignments(self, e): return await self.http.request("GET", f"/{e}/assignments")
    async def courses(self, q): return await self.http.request("GET", "/courses", params={"q": q})
    async def enroll(self, e, c): return await self.http.request("POST", f"/{e}/enrollments", json={"course_code": c})


class MockLogistics(Logistics):
    def __init__(self) -> None:
        self.http = _Http("Logistics", "/api/v1/logistics")

    async def routes(self, loc): return await self.http.request("GET", "/transport/routes", params={"location": loc})
    async def registrations(self, e): return await self.http.request("GET", f"/{e}/transport-registrations")
    async def register(self, e, p): return await self.http.request("POST", f"/{e}/transport-registrations", json=p)
    async def id_card(self, e): return await self.http.request("GET", f"/{e}/id-card")
    async def workspace(self, e): return await self.http.request("GET", f"/{e}/workspace")
    async def shipments(self, e): return await self.http.request("GET", f"/{e}/shipments")
    async def service_request(self, e, p): return await self.http.request("POST", f"/{e}/service-requests", json=p)


PROVIDERS: dict[str, dict[str, type]] = {
    "hrms": {"mock": MockHRMS},
    "payroll": {"mock": MockPayroll},
    "timesheet": {"mock": MockTimesheet},
    "itsm": {"mock": MockITSM},
    "lms": {"mock": MockLMS},
    "logistics": {"mock": MockLogistics},
}


@dataclass
class EnterpriseClients:
    hrms: HRMS
    payroll: Payroll
    timesheet: Timesheet
    itsm: ITSM
    lms: LMS
    logistics: Logistics


_clients: EnterpriseClients | None = None


def get_clients() -> EnterpriseClients:
    global _clients
    if _clients is None:
        s = get_settings()
        pick = lambda system, name: PROVIDERS[system][name]()  # noqa: E731
        _clients = EnterpriseClients(
            hrms=pick("hrms", s.hrms_provider), payroll=pick("payroll", s.payroll_provider),
            timesheet=pick("timesheet", s.timesheet_provider), itsm=pick("itsm", s.itsm_provider),
            lms=pick("lms", s.lms_provider), logistics=pick("logistics", s.logistics_provider))
    return _clients


async def health() -> dict:
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(s.enterprise_base_url.rstrip("/") + "/health")
        return {"reachable": r.status_code == 200, "base_url": s.enterprise_base_url}
    except httpx.HTTPError as exc:
        return {"reachable": False, "base_url": s.enterprise_base_url, "error": exc.__class__.__name__}
