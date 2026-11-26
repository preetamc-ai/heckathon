# OnboardMate: Agentic AI Employee Buddy

A working implementation of the OnboardMate proposal: one consolidated **Onboarding Agent** built on LangGraph. It runs the flow
`receive → profile_lookup → decompose → delegate → aggregate → synthesize → validate → execute` over six domain toolsets
(HR, Payroll, Timesheet, IT Support, Learning, Logistics). It uses FAISS RAG over policy documents, mock enterprise APIs,
username/password auth with RBAC, employee confirmation, human approvals, escalation and a full audit trail, with optional Langfuse tracing.
It runs **entirely on local Ollama models**.

| Layer | Technology |
|---|---|
| LLM runtime | Ollama: `llama3.1:8b` (chat + tool calling), `nomic-embed-text` (embeddings) |
| Orchestration | LangGraph 1.x (StateGraph, `interrupt` for human-in-the-loop, SQLite checkpointer) + LangChain Core |
| Knowledge | FAISS (cosine) over 12 sample policy documents, with section-level citations |
| API | FastAPI (Python 3.14), SQLAlchemy 2 + SQLite |
| Enterprise systems | Mock HRMS (incl. leave), Payroll, Timesheet, ITSM (IT TIMS), LMS, Logistics: a separate FastAPI service behind swappable adapters |
| Web | React 19 + TypeScript + Vite (Node 24) |
| Observability | Local audit log (always on) + Langfuse (optional, self-hosted or cloud) |
| AgentMesh | Abstraction layer: `Orchestrator` interface + agent card export, ready for an AgentMesh adapter |

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how the architecture diagram maps to code, and
[docs/TEST_CHECKLIST.md](docs/TEST_CHECKLIST.md) for the acceptance test script (4 flows per agent plus guardrail tests).

---

## 1. Prerequisites (Windows, 16 GB RAM)

| Need | How | Check |
|---|---|---|
| Python 3.14+ | python.org installer (tick *Add to PATH* and *py launcher*) | `py -3.14 --version` |
| Node.js 24+ | nodejs.org LTS installer | `node --version` |
| Ollama | ollama.com/download (runs as a background service) | `ollama --version` |
| Git (optional) | git-scm.com | `git --version` |

**Memory budget.** `llama3.1:8b` (Q4) uses about 5–6 GB of RAM. `nomic-embed-text` uses about 0.3 GB. The app itself uses under 1 GB.
Close heavy apps while testing. Without a GPU, expect **20–90 seconds per chat turn**, because each turn makes 3–4 model calls.
To make it faster, see *Performance* below.

## 2. One-time setup

Open **PowerShell** in the project folder (where this README is).

```powershell
# allow local scripts for this session only
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

.\scripts\setup.ps1
```

The script pulls the two Ollama models, creates `backend\.venv`, installs the Python packages and creates `backend\.env`.
It also seeds the mock enterprise data and demo users, builds the FAISS index and runs `npm install`.

<details><summary>Manual steps (same as the script)</summary>

```powershell
ollama pull llama3.1:8b
ollama pull nomic-embed-text

cd backend
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy .env.example .env
python -m enterprise_mock.seed --reset     # realistic mock HRMS/Payroll/ITSM/LMS/Logistics data
python -m app.seed                         # demo users (prints the password)
python -m app.rag.store --rebuild          # embeds backend\knowledge\*.md into FAISS

cd ..\frontend
npm install
```
</details>

## 3. Run

```powershell
.\scripts\start-all.ps1
```

This opens three windows and then the browser at http://localhost:5173:

| Service | URL | Command (if starting manually, from `backend` with the venv active) |
|---|---|---|
| Mock enterprise APIs | http://localhost:8100/docs | `uvicorn enterprise_mock.main:app --port 8100` |
| OnboardMate API | http://localhost:8000/docs | `uvicorn app.main:app --port 8000` |
| Web app | http://localhost:5173 | `npm run dev` (in `frontend`) |

Health check: http://localhost:8000/api/health shows whether Ollama, the models, the mock APIs, the FAISS index and Langfuse are reachable.

## 4. Demo accounts

Password for all accounts: **`Onboard@2026`** (set `DEMO_PASSWORD` in `.env` and run `python -m app.seed --reset` to change it).

| Username | Role | Use it to test |
|---|---|---|
| `ananya.rao` | employee | New joiner (~45 days), Bengaluru, hybrid. Overdue training, missing timesheet, ID card ready |
| `rohit.sharma` | employee | New joiner (~23 days), Pune, remote. Laptop in transit, no payslip yet |
| `neha.joshi` | intern | Restricted: no PF, transport claims or privileged access |
| `vikram.menon` | manager | Reporting manager of the three joiners. Approves leave and access requests |
| `priya.nair` | hr | Approves personal record changes. HR and general escalation queues |
| `suresh.iyer` | payroll | Approves bank account changes and transport claims. Payroll escalations |
| `kavya.reddy` | it_support | IT escalation queue |
| `arjun.desai` | admin | Audit log, analytics, health, all queues |

## 5. How a request flows

1. **receive**: stores the message, expires any unconfirmed request in the conversation and flags likely prompt injection.
2. **profile_lookup**: fetches the employee's context from HRMS, keeping only the fields the agent needs.
3. **decompose**: the LLM (JSON mode) picks intents from a catalogue and extracts arguments. A keyword classifier takes over if the model output is unusable.
4. **delegate**: the domain agent for each intent uses native tool calling with only its tools plus `search_policies`. Read tools run immediately. Write tools become *proposed actions* and never execute here. Calls outside the plan are blocked and audited. Any planned tool the model skipped is run deterministically.
5. **aggregate**: merges system results and retrieves policy excerpts from FAISS (labelled S1, S2, ...).
6. **synthesize**: the LLM writes the answer using only that data, with `[S#]` citations.
7. **validate**: RBAC and policy rules check the proposed action and decide the approval route. It also runs a confidence check that abstains and escalates when nothing reliable was found or the user asked for a person.
8. **execute**: `interrupt()` pauses the graph and the employee sees **Confirm / Cancel**. On confirm, the action is re-validated, then either executed through the enterprise API or sent to the approver's queue. The AI never approves anything.

Every step is written to the local audit log (Admin → Audit & Insights) and, when configured, to Langfuse as one trace per turn.

## 6. Langfuse (optional)

Without Langfuse, everything still works and every step is audited in SQLite. To turn it on:

**Option A: self-hosted (your stated target).** Langfuse's Docker Compose stack runs Postgres, ClickHouse, Redis and MinIO.
Langfuse recommends **4 cores and 16 GB RAM** for it, so running it *and* Ollama on one 16 GB laptop will be tight.
Prefer a separate VM or a team server.
1. Install Docker Desktop for Windows (needs WSL 2 and admin rights).
2. `git clone https://github.com/langfuse/langfuse.git` then `cd langfuse` then `docker compose up -d`. Wait 2–3 minutes for http://localhost:3000.
3. Sign up in the UI, create an organisation and project, then create API keys.
4. In `backend\.env` set `LANGFUSE_HOST` (for example `http://localhost:3000` or the VM URL), `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`. Restart the API.

**Option B: Langfuse Cloud** (interim). Create a project at cloud.langfuse.com and set the same three variables.
Prompts and tool results, including employee data, are then sent to the cloud. Check this against your data policy first.

Each chat turn appears as an `onboardmate-turn` trace, with LangGraph node spans, LLM generations and tool calls.
Audit events (plan, validation, confirmation, approval, execution, escalation) are attached as events. The session is the conversation and the user is the username.
Confirmations and approval decisions appear as their own traces.

## 7. Configuration (`backend\.env`)

| Variable | Default | Notes |
|---|---|---|
| `OLLAMA_CHAT_MODEL` | `llama3.1:8b` | `llama3.2:3b` is roughly 2–3× faster on CPU, with weaker tool calling |
| `OLLAMA_EMBED_MODEL` | `nomic-embed-text` | If you change this, run `python -m app.rag.store --rebuild` |
| `DELEGATE_MODE` | `llm` | `deterministic` skips the tool-calling LLM call (one fewer call per turn) |
| `RAG_MIN_SCORE` | `0.45` | Abstain threshold. Tune with `python -m app.rag.store --query "..."` |
| `OLLAMA_NUM_CTX` | `8192` | Lower to 4096 to save RAM |
| `ENTERPRISE_BASE_URL` | `http://localhost:8100` | Point at real systems via adapters (see below) |
| `ORCHESTRATOR` | `langgraph` | `agentmesh` once the adapter is implemented |
| `LANGFUSE_*` | empty | Tracing is off when the keys are blank |

## 8. Tests

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m pytest -q
```

The 18 automated tests run the **real graph, API and mock enterprise services**. A scripted stand-in model and hash embeddings replace Ollama, so the tests need no Ollama.
They cover read flows in every domain, keyword fallback, grounded citations, and leave → confirm → manager approval → HRMS update.
They also cover policy blocks (Earned Leave in the first 90 days, unallocated project codes, interns and claims), missing-detail prompts, cancel and expiry, and bank-account masking.
The rest are escalation and resolution, the tool allow-list against a "rogue" model, deterministic mode, and **confirmation surviving a server restart**.
Use the manual checklist in `docs/TEST_CHECKLIST.md` to validate behaviour with the real Ollama model.

## 9. Connecting real systems and AgentMesh

* **Enterprise APIs:** `backend/app/integrations/clients.py` defines one interface per system (`HRMS`, `Payroll`, `Timesheet`, `ITSM`, `LMS`, `Logistics`).
  Write an adapter class for your product, register it in `PROVIDERS` and set, for example, `HRMS_PROVIDER=yourhrms`.
  Tools, rules, guardrails and the UI stay unchanged. When an approver approves in OnboardMate, the adapter receives `approved_by`.
  If your HRMS has its own approval workflow, the adapter can submit the request as pending instead.
* **AgentMesh:** the API depends only on `app/orchestration/base.py::Orchestrator`. `agentmesh_adapter.py` has a stub `AgentMeshOrchestrator`
  and `agent_card()`, served at `GET /api/agentmesh/agent-card`. The card describes the agent, its six domain toolsets, the JSON schemas and the approval needs, ready for registration.

## 10. Performance tips (CPU-only laptops)

* Keep the model warm: `OLLAMA_KEEP_ALIVE=30m` is already set per request. The first call after a restart is slower.
* Try `DELEGATE_MODE=deterministic` and/or `OLLAMA_CHAT_MODEL=llama3.2:3b`.
* Set `OLLAMA_NUM_CTX=4096` if memory is tight.
* A GPU with 8 GB+ VRAM brings turns down to a few seconds.

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| `py -3.14` not found | Install Python 3.14 with the *py launcher* option |
| Health shows `chat_model_pulled: false` | `ollama pull llama3.1:8b` |
| "FAISS index not built" | `python -m app.rag.store --rebuild` (Ollama must be running) |
| "Index was built with ..." | You changed the embed model: rebuild the index |
| Answers often escalate with "couldn't find this in the approved policies" | Lower `RAG_MIN_SCORE` (check scores with `--query`) |
| Chat request times out in the browser | The local model is slow. See *Performance*. The Vite proxy allows 10 minutes |
| Mock data looks stale or you want a clean slate | Stop the services, delete `backend\data\`, re-run the seed commands |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope Process Bypass` |

## 12. Before any shared or production use

This is a pilot build. Before real employee data is used:

* **Identity:** replace the demo passwords and add enterprise SSO.
* **Network and storage:** serve over HTTPS and encrypt the SQLite files, or move to Postgres. Store the pending bank-change payload encrypted.
* **Retention:** set retention for the audit, messages and checkpoints tables (the privacy notice says 12 months).
* **Testing:** run a red-team pass on prompt injection, and periodically review answer quality across employee groups.
* **Policies:** replace the sample documents in `backend/knowledge` with HR-approved versions.
