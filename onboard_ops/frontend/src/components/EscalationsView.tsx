import { useEffect, useState } from "react";
import { api } from "../api";
import type { EscalationView } from "../types";
import StatusBadge from "./StatusBadge";

export default function EscalationsView() {
  const [items, setItems] = useState<EscalationView[]>([]);
  const [status, setStatus] = useState("open");
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = () => api.escalations(status).then(setItems).catch((e) => setError(e.message));
  useEffect(() => { load(); }, [status]);

  const resolve = async (id: string) => {
    try {
      await api.resolveEscalation(id, replies[id] ?? "");
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed");
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <h2>Escalations</h2>
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="open">Open</option><option value="resolved">Resolved</option><option value="all">All</option>
        </select>
      </div>
      <p className="muted">Questions OnboardMate could not answer confidently, or where the employee asked for a person. Your reply is posted in the employee's chat.</p>
      {error && <div className="error">{error}</div>}
      <div className="cards">
        {items.map((e) => (
          <div key={e.id} className="card">
            <div className="card-head">
              <strong>{e.requester?.name}</strong>
              <span className="muted small">{e.requester?.employee_id} · queue {e.queue.toUpperCase()}</span>
              <StatusBadge status={e.status} />
            </div>
            <div className="question">"{e.question}"</div>
            <div className="muted small">Why escalated: {e.reason}</div>
            {e.status === "open" ? (
              <>
                <textarea rows={3} placeholder="Reply to the employee" value={replies[e.id] ?? ""}
                  onChange={(ev) => setReplies({ ...replies, [e.id]: ev.target.value })} />
                <button className="primary" disabled={(replies[e.id] ?? "").trim().length < 3} onClick={() => resolve(e.id)}>Send reply & resolve</button>
              </>
            ) : (
              <div className="resolution">{e.resolution} <span className="muted small">- {e.resolved_by}</span></div>
            )}
          </div>
        ))}
        {!items.length && <p className="muted">No escalations in this view.</p>}
      </div>
    </div>
  );
}
