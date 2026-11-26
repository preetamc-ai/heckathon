import { useEffect, useState } from "react";
import { api } from "../api";
import type { AuditEvent } from "../types";

const TYPES = ["", "turn_received", "plan", "tool_call", "tool_blocked", "retrieval", "validation", "employee_decision",
  "approval_requested", "approval_decision", "action_executed", "action_failed", "escalated", "llm_error", "feedback", "login"];

export default function AuditView() {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [stats, setStats] = useState<Record<string, any> | null>(null);
  const [health, setHealth] = useState<Record<string, any> | null>(null);
  const [filters, setFilters] = useState({ event_type: "", trace_id: "", username: "" });
  const [open, setOpen] = useState<number | null>(null);

  const load = () => {
    const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => v));
    api.audit(params).then(setEvents).catch(() => {});
    api.stats().then(setStats).catch(() => {});
    api.health().then(setHealth).catch(() => {});
  };
  useEffect(() => { load(); }, []);

  return (
    <div className="page">
      <div className="page-head"><h2>Audit & Insights</h2><button className="secondary" onClick={load}>Refresh</button></div>

      {health && (
        <div className="health">
          <span className={`dot ${health.ollama?.reachable ? "ok" : "bad"}`} /> Ollama {health.ollama?.chat_model ?? ""}
          <span className={`dot ${health.enterprise_apis?.reachable ? "ok" : "bad"}`} /> Enterprise APIs
          <span className={`dot ${health.knowledge_base?.ready ? "ok" : "bad"}`} /> Knowledge base {health.knowledge_base?.chunks ? `(${health.knowledge_base.chunks} chunks)` : ""}
          <span className={`dot ${health.langfuse?.reachable ? "ok" : health.langfuse?.enabled ? "bad" : "off"}`} /> Langfuse {health.langfuse?.enabled ? "" : "(off - local audit only)"}
        </div>
      )}

      {stats && (
        <div className="stats">
          <div className="stat"><div className="stat-n">{stats.turns}</div><div className="muted small">Chat turns</div></div>
          <div className="stat"><div className="stat-n">{stats.actions_by_status?.executed ?? 0}</div><div className="muted small">Requests completed</div></div>
          <div className="stat"><div className="stat-n">{stats.actions_by_status?.awaiting_approval ?? 0}</div><div className="muted small">Awaiting approval</div></div>
          <div className="stat"><div className="stat-n">{Object.values(stats.escalations_by_queue ?? {}).reduce((a: number, b) => a + (b as number), 0) as number}</div><div className="muted small">Escalations</div></div>
          <div className="stat"><div className="stat-n">{stats.feedback?.up ?? 0} / {stats.feedback?.down ?? 0}</div><div className="muted small">👍 / 👎</div></div>
          <div className="stat wide"><div className="muted small">Top intents</div>
            {Object.entries(stats.intents ?? {}).slice(0, 6).map(([k, v]) => <div key={k} className="small">{k}: {String(v)}</div>)}
          </div>
        </div>
      )}

      <div className="filters">
        <select value={filters.event_type} onChange={(e) => setFilters({ ...filters, event_type: e.target.value })}>
          {TYPES.map((t) => <option key={t} value={t}>{t || "All events"}</option>)}
        </select>
        <input placeholder="Trace ID" value={filters.trace_id} onChange={(e) => setFilters({ ...filters, trace_id: e.target.value })} />
        <input placeholder="Username" value={filters.username} onChange={(e) => setFilters({ ...filters, username: e.target.value })} />
        <button className="primary" onClick={load}>Apply</button>
      </div>
      <table className="table audit">
        <thead><tr><th>Time</th><th>User</th><th>Event</th><th>Node</th><th>Trace</th><th>Details</th></tr></thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.id} onClick={() => setOpen(open === e.id ? null : e.id)}>
              <td>{new Date(e.ts).toLocaleTimeString()}</td><td>{e.username ?? "-"}</td><td>{e.event_type}</td>
              <td>{e.node ?? "-"}</td>
              <td><button className="link" onClick={(ev) => { ev.stopPropagation(); setFilters({ ...filters, trace_id: e.trace_id ?? "" }); }}>{e.trace_id?.slice(0, 8) ?? "-"}</button></td>
              <td>{open === e.id ? <pre>{JSON.stringify(e.data, null, 2)}</pre> : <span className="muted small">{JSON.stringify(e.data).slice(0, 90)}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
