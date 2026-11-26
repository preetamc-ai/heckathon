import { useEffect, useState } from "react";
import { api } from "../api";
import type { ActionView, EscalationView } from "../types";
import StatusBadge from "./StatusBadge";

const ref = (r: Record<string, unknown> | null) =>
  r ? (["request_id", "ticket_id", "claim_id", "registration_id", "course_code"].map((k) => r[k]).find(Boolean) as string) : "";

export default function RequestsView({ onOpenConversation }: { onOpenConversation: (id: string) => void }) {
  const [data, setData] = useState<{ actions: ActionView[]; escalations: EscalationView[] } | null>(null);
  const [error, setError] = useState("");
  const load = () => api.myRequests().then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);

  return (
    <div className="page">
      <div className="page-head">
        <h2>My Requests</h2>
        <button className="secondary" onClick={load}>Refresh</button>
      </div>
      {error && <div className="error">{error}</div>}
      <h3>Requests prepared by OnboardMate</h3>
      <table className="table">
        <thead><tr><th>Request</th><th>Status</th><th>Reference</th><th>Approver</th><th>Updated</th><th /></tr></thead>
        <tbody>
          {data?.actions.map((a) => (
            <tr key={a.id}>
              <td>{a.summary}{a.error && <div className="error-text small">{a.error}</div>}
                {a.decision_comment && <div className="muted small">Comment: {a.decision_comment}</div>}</td>
              <td><StatusBadge status={a.status} /></td>
              <td>{ref(a.result) || "-"}</td>
              <td>{a.requires_approval ? (a.decided_by ?? a.approver_role) : "Not required"}</td>
              <td>{new Date(a.updated_at).toLocaleString()}</td>
              <td><button className="link" onClick={() => onOpenConversation(a.conversation_id)}>Open chat</button></td>
            </tr>
          ))}
          {data && !data.actions.length && <tr><td colSpan={6} className="muted">No requests yet.</td></tr>}
        </tbody>
      </table>
      <h3>Questions escalated to support teams</h3>
      <table className="table">
        <thead><tr><th>Question</th><th>Team</th><th>Status</th><th>Reply</th><th /></tr></thead>
        <tbody>
          {data?.escalations.map((e) => (
            <tr key={e.id}>
              <td>{e.question}<div className="muted small">{e.reason}</div></td>
              <td>{e.queue.toUpperCase()}</td>
              <td><StatusBadge status={e.status} /></td>
              <td>{e.resolution ?? "-"}</td>
              <td><button className="link" onClick={() => onOpenConversation(e.conversation_id)}>Open chat</button></td>
            </tr>
          ))}
          {data && !data.escalations.length && <tr><td colSpan={5} className="muted">No escalations.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
