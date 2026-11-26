import { useEffect, useState } from "react";
import { api } from "../api";
import type { ActionView } from "../types";
import StatusBadge from "./StatusBadge";

export default function ApprovalsView() {
  const [pending, setPending] = useState<ActionView[]>([]);
  const [history, setHistory] = useState<ActionView[]>([]);
  const [comments, setComments] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = () => {
    api.approvals().then(setPending).catch((e) => setError(e.message));
    api.approvalHistory().then(setHistory).catch(() => {});
  };
  useEffect(() => { load(); }, []);

  const decide = async (id: string, approve: boolean) => {
    setBusy(id);
    setError("");
    try {
      await api.decideApproval(id, approve, comments[id] ?? "");
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <h2>Approvals</h2>
        <button className="secondary" onClick={load}>Refresh</button>
      </div>
      <p className="muted">Requests employees have confirmed. Nothing is written to HRMS, Payroll or IT systems until you approve.</p>
      {error && <div className="error">{error}</div>}
      <div className="cards">
        {pending.map((a) => (
          <div key={a.id} className="card">
            <div className="card-head">
              <strong>{a.requester?.name}</strong>
              <span className="muted small">{a.requester?.employee_id} · {a.domain.toUpperCase()}</span>
            </div>
            <div className="action-summary">{a.summary}</div>
            {a.approval_reason && <div className="muted small">{a.approval_reason}</div>}
            <div className="muted small">Requested {new Date(a.created_at).toLocaleString()}</div>
            <textarea placeholder="Comment (optional)" rows={2} value={comments[a.id] ?? ""}
              onChange={(e) => setComments({ ...comments, [a.id]: e.target.value })} />
            <div className="action-buttons">
              <button className="primary" disabled={busy === a.id} onClick={() => decide(a.id, true)}>Approve</button>
              <button className="danger" disabled={busy === a.id} onClick={() => decide(a.id, false)}>Decline</button>
            </div>
          </div>
        ))}
        {!pending.length && <p className="muted">Nothing waiting for your approval.</p>}
      </div>
      <h3>Recently decided</h3>
      <table className="table">
        <thead><tr><th>Employee</th><th>Request</th><th>Outcome</th><th>When</th></tr></thead>
        <tbody>
          {history.map((a) => (
            <tr key={a.id}>
              <td>{a.requester?.name}</td><td>{a.summary}</td>
              <td><StatusBadge status={a.status} /></td><td>{new Date(a.updated_at).toLocaleString()}</td>
            </tr>
          ))}
          {!history.length && <tr><td colSpan={4} className="muted">No decisions yet.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
