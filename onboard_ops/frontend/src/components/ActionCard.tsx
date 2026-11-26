import type { PreparedAction } from "../types";
import StatusBadge from "./StatusBadge";

export default function ActionCard({ action, onDecide, busy }: {
  action: PreparedAction; onDecide: (id: string, confirm: boolean) => void; busy: boolean;
}) {
  const pending = action.status === "awaiting_confirmation";
  return (
    <div className={`action-card ${pending ? "pending" : ""}`}>
      <div className="action-head">
        <span className="action-title">Prepared request</span>
        <StatusBadge status={action.status} />
      </div>
      <div className="action-summary">{action.summary}</div>
      {action.requires_approval && (
        <div className="approval-line">
          After you confirm, this goes to <strong>{action.approver}</strong> for approval.
          {action.approval_reason && <div className="muted small">{action.approval_reason}</div>}
        </div>
      )}
      {!!action.warnings?.length && (
        <ul className="warnings">{action.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
      )}
      {pending && (
        <div className="action-buttons">
          <button className="primary" disabled={busy} onClick={() => onDecide(action.id, true)}>Confirm</button>
          <button className="secondary" disabled={busy} onClick={() => onDecide(action.id, false)}>Cancel</button>
        </div>
      )}
    </div>
  );
}
