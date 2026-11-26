import type { ActionView, AuditEvent, ChatMessage, Conversation, EscalationView, User } from "./types";

const TOKEN_KEY = "onboardmate.token";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let onUnauthorized: () => void = () => {};
export const setUnauthorizedHandler = (fn: () => void) => (onUnauthorized = fn);

export const getToken = () => {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
};
const setToken = (t: string | null) => {
  try {
    if (t) sessionStorage.setItem(TOKEN_KEY, t);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: session lasts for this page only */
  }
};

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init.headers ?? {}),
    },
  });
  if (res.status === 401 && path !== "/auth/login") {
    setToken(null);
    onUnauthorized();
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export interface ChatResponse {
  conversation_id: string;
  message_id: string;
  title: string;
  answer: string;
  citations: ChatMessage["meta"]["citations"];
  action: ChatMessage["meta"]["action"];
  escalation: ChatMessage["meta"]["escalation"];
  outcome: ChatMessage["meta"]["outcome"];
  steps: ChatMessage["meta"]["steps"];
  intents: ChatMessage["meta"]["intents"];
  trace_id: string;
  trace_url: string | null;
}

export const api = {
  async login(username: string, password: string): Promise<User> {
    const res = await post<{ token: string; user: User }>("/auth/login", { username, password });
    setToken(res.token);
    return res.user;
  },
  async logout() {
    try {
      await post("/auth/logout");
    } finally {
      setToken(null);
    }
  },
  me: () => request<User>("/auth/me"),
  conversations: () => request<Conversation[]>("/conversations"),
  messages: (id: string) => request<ChatMessage[]>(`/conversations/${id}/messages`),
  chat: (message: string, conversation_id?: string | null) => post<ChatResponse>("/chat", { message, conversation_id }),
  decide: (actionId: string, confirm: boolean) =>
    post<ChatResponse & { action: ActionView }>(`/actions/${actionId}/decision`, { confirm }),
  feedback: (messageId: string, rating: number) => post(`/messages/${messageId}/feedback`, { rating }),
  myRequests: () => request<{ actions: ActionView[]; escalations: EscalationView[] }>("/my/requests"),
  approvals: () => request<ActionView[]>("/approvals"),
  approvalHistory: () => request<ActionView[]>("/approvals/history"),
  decideApproval: (id: string, approve: boolean, comment: string) =>
    post<ActionView>(`/approvals/${id}/decision`, { approve, comment }),
  escalations: (status = "open") => request<EscalationView[]>(`/escalations?status=${status}`),
  resolveEscalation: (id: string, resolution: string) => post(`/escalations/${id}/resolve`, { resolution }),
  audit: (params: Record<string, string>) =>
    request<AuditEvent[]>(`/audit?${new URLSearchParams({ limit: "300", ...params })}`),
  stats: () => request<Record<string, any>>("/admin/stats"),
  health: () => request<Record<string, any>>("/health"),
};
