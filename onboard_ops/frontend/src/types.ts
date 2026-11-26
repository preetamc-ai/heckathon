export type Role = "employee" | "intern" | "manager" | "hr" | "payroll" | "it_support" | "admin";

export interface User {
  id: number;
  username: string;
  display_name: string;
  employee_id: string;
  role: Role;
  permissions: string[];
}

export interface Citation {
  label: string;
  doc_id: string;
  title: string;
  section: string;
  source_file: string;
  score: number;
  excerpt: string;
  cited: boolean;
}

export interface PreparedAction {
  id: string;
  tool: string;
  domain: string;
  summary: string;
  requires_approval: boolean;
  approver: string | null;
  approval_reason: string | null;
  warnings: string[];
  status: string;
}

export interface Escalation {
  id: string;
  queue: string;
  team: string;
  reason: string;
}

export interface Step {
  node: string;
  label: string;
  detail: string;
  ms?: number;
}

export interface MessageMeta {
  citations?: Citation[];
  action?: PreparedAction | null;
  escalation?: Escalation | null;
  outcome?: { status: string; message: string } | null;
  steps?: Step[];
  trace_id?: string;
  trace_url?: string | null;
  intents?: { intent: string; domain: string }[];
  kind?: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  meta: MessageMeta;
  feedback?: number | null;
  created_at: string;
  pending?: boolean;
}

export interface Conversation {
  id: string;
  title: string;
  updated_at: string;
}

export interface ActionView {
  id: string;
  tool: string;
  domain: string;
  summary: string;
  status: string;
  requires_approval: boolean;
  approver_role: string | null;
  approval_reason: string | null;
  decided_by: string | null;
  decision_comment: string | null;
  conversation_id: string;
  error: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  requester?: { name: string; employee_id: string; role: string };
}

export interface EscalationView {
  id: string;
  domain: string;
  queue: string;
  question: string;
  reason: string;
  status: string;
  resolution: string | null;
  resolved_by: string | null;
  conversation_id: string;
  trace_id: string | null;
  created_at: string;
  requester?: { name: string; employee_id: string };
}

export interface AuditEvent {
  id: number;
  ts: string;
  trace_id: string | null;
  username: string | null;
  conversation_id: string | null;
  event_type: string;
  node: string | null;
  data: Record<string, unknown>;
}
