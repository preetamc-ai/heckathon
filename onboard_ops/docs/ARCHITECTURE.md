# OnboardMate: Architecture and Design Decisions

## 1. From the architecture diagram to the code

| Diagram block | Implementation |
|---|---|
| Employee / New Joiner (Teams, portal, mobile) | React + TypeScript web chat (`frontend/`). Teams can be added later as another client of the same REST API |
| Conversational Interface (intent detection, employee context, SSO auth) | `POST /api/chat`. Username/password sessions with RBAC (`app/security.py`, `app/rbac.py`). Nodes `receive`, `profile_lookup`, `decompose` |
| Agentic AI Orchestrator / AgentMesh | One LangGraph **Onboarding Agent** (`app/agent/graph.py`) behind the `Orchestrator` interface (`app/orchestration/`). An AgentMesh adapter can plug in here |
| HR, Payroll, Timesheet, IT Support, Learning, Logistics agents | Six **domain toolsets** (`app/agent/tools.py`, field `domain`). In `delegate`, each acts as a domain agent with its own system prompt and only its tools bound to the model |
| Knowledge layer: RAG + vector search | FAISS index over `backend/knowledge/*.md` (`app/rag/store.py`), exposed as the `search_policies` tool and run automatically in `aggregate` |
| Enterprise tools and secure APIs | Adapters in `app/integrations/clients.py` call the mock service (`enterprise_mock/`) with an API key. Read tools run in `delegate`. Write tools run only in `execute` or after approval |
| Human approval checkpoint | `validate` (rules + approval routing) → `execute` (`interrupt` for employee confirmation) → approval queue (`/api/approvals`) |
| Employee outcome | Grounded answer with citations, request card, My Requests tracking, approval and escalation updates posted back into the chat |
| Cross-cutting controls | RBAC, least-privilege tool allow-list, data minimisation in `profile_lookup`, masking in logs, audit log, Langfuse traces |

## 2. Why one agent with six toolsets

Your brief asked for a **single consolidated Onboarding Agent that chooses the right tool at each step**. The diagram shows **six departmental agents**.
This build does both:

* There is one LangGraph graph and one plan per turn, so a request that spans domains ("apply leave and tell me my pending trainings") is handled consistently, with a single validation and audit path.
* Each domain still behaves like a specialised agent. It has its own persona and its own toolset, and it cannot call another domain's tools.
* Small local models call tools much more reliably when they see 2–6 tools instead of 33. That is the practical reason for scoping tools per domain.

If you later want physically separate agents (for example, registered individually in AgentMesh), each toolset already has a clean boundary.
`agent_card()` exports the toolsets in that shape.

## 3. Graph

```mermaid
flowchart LR
  R[receive] --> P[profile_lookup] --> D[decompose] --> G[delegate] --> A[aggregate] --> S[synthesize] --> V[validate] --> E[execute]
  G -- read tools --> API[(Enterprise APIs)]
  G -- search_policies --> KB[(FAISS)]
  A -- retrieval --> KB
  V -- rules --> API
  E -- interrupt: Confirm/Cancel --> U((Employee))
  E -- no approval needed --> API
  E -- approval needed --> Q[[Approval queue]] --> H((Manager / HR / Payroll)) --> API
  V -- low confidence / asks for human --> X[[Escalation queue]]
```

State is checkpointed per conversation in `data/checkpoints.db` (LangGraph `AsyncSqliteSaver`). A paused confirmation therefore survives restarts,
and the agent keeps multi-turn context. For example, it can ask for a missing date and then complete the request.

## 4. Flows per agent (all run against the mock systems)

| Agent | Read flows | Action flows (confirmation; approver where needed) |
|---|---|---|
| HR | profile/manager/probation, onboarding checklist, leave balance, leave history/status, holiday calendar | apply leave (**manager**), cancel leave, update address/phone/emergency contact (**HR**) |
| Payroll | payslip (latest or by month), salary structure, PF/UAN details | transport allowance claim (**Payroll**), bank account change (**Payroll**) |
| Timesheet | week view, pending/missing weeks, project codes | log hours, submit week |
| IT Support | ticket and access-request status, requestable app catalogue, my assets | raise IT TIMS ticket, request application access (**manager**) |
| Learning | mandatory training status, deadlines and overdue items, course search | enrol in course |
| Logistics | cab routes and seats, ID card status, desk/locker, shipment tracking | register for transport, admin service request (desk, locker, parking, wait-list, lost card) |
| All | policy questions answered from RAG with citations | escalation to a human queue |

## 5. Guardrails

| Control | Where |
|---|---|
| Authentication, lockout after 5 failures, hashed passwords, server-side session tokens | `app/security.py` |
| Role permissions (approve, escalations, audit). Interns blocked from PF, claims and privileged access | `app/rbac.py` |
| Employee ID always taken from the session, never from model output | `ToolContext` in `app/agent/tools.py` |
| Schema validation and normalisation of every tool argument (dates, leave types, IFSC, account numbers) | Pydantic models in `tools.py` |
| Plan allow-list: the model can only call tools for intents in the plan (plus `search_policies`) | `delegate` in `app/agent/nodes.py` |
| Business rules before anything executes, mirroring the cited policies | `app/agent/rules.py` |
| Employee confirmation for every write. Re-validation at confirm time | `execute` node (`interrupt`) |
| Human approval for leave, access, record changes, bank changes and transport claims. No self-approval. Only the named manager or the right role can approve | `app/agent/executor.py` |
| Abstain and escalate when no policy source passes the threshold, a system is down, or the employee asks for a person | `validate` node |
| Retrieved text and tool output are treated as data. Suspected prompt injection is flagged in the audit log | prompts, `receive` |
| Masking of account-like numbers in audit logs and Langfuse events | `app/observability.py::redact` |
| Full audit trail: query, plan, tool calls, retrievals, validation, decisions, approvals, results, escalations, feedback | `audit_events` table + Langfuse |

## 6. Data stores

| File | Contents |
|---|---|
| `backend/data/onboardmate.db` | users, sessions, conversations, messages (with feedback), actions (requests and approvals), escalations, audit_events |
| `backend/data/checkpoints.db` | LangGraph state per conversation |
| `backend/data/enterprise_mock.db` | Mock systems of record |
| `backend/data/faiss/` | `index.faiss`, `chunks.json`, `meta.json` (embedding model, dimension, build time) |

## 7. Assumptions made for this build

* **Approvals:** an in-app queue by role. The reporting manager approves leave and access requests. HR approves personal record changes. Payroll approves bank changes and transport claims. Admin can approve anything except their own requests.
* **Langfuse:** optional. The local SQLite audit log is always on, so the app runs before Langfuse is available.
* **Embeddings:** `nomic-embed-text` is a small, dedicated Ollama embedding model. Chat and tool calls use `llama3.1:8b`. Switching embeddings to llama3.1 is a single setting.
* **Data:** the company (Nimbus Technologies), people, policies, IDs and amounts are fictional but internally consistent.
  Examples: payslips follow the salary structure and new-regime TDS, PF matches payslip deductions, and policy rules match the validation code.
