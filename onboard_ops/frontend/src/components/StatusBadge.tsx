const LABELS: Record<string, [string, string]> = {
  awaiting_confirmation: ["Needs your confirmation", "amber"],
  awaiting_approval: ["Awaiting approval", "blue"],
  executed: ["Completed", "green"],
  rejected: ["Declined", "red"],
  failed: ["Failed", "red"],
  cancelled: ["Cancelled", "grey"],
  expired: ["Expired", "grey"],
  open: ["Open", "amber"],
  resolved: ["Resolved", "green"],
};

export default function StatusBadge({ status }: { status: string }) {
  const [label, tone] = LABELS[status] ?? [status, "grey"];
  return <span className={`badge ${tone}`}>{label}</span>;
}
