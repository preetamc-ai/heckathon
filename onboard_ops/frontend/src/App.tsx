import { useCallback, useEffect, useState } from "react";
import { api, getToken, setUnauthorizedHandler } from "./api";
import type { User } from "./types";
import Login from "./components/Login";
import ChatView from "./components/ChatView";
import RequestsView from "./components/RequestsView";
import ApprovalsView from "./components/ApprovalsView";
import EscalationsView from "./components/EscalationsView";
import AuditView from "./components/AuditView";

type Page = "chat" | "requests" | "approvals" | "escalations" | "audit";

const ROLE_LABEL: Record<string, string> = {
  employee: "Employee", intern: "Intern", manager: "Manager", hr: "HR Business Partner",
  payroll: "Payroll", it_support: "IT Service Desk", admin: "Administrator",
};

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(!!getToken());
  const [page, setPage] = useState<Page>("chat");
  const [openConversation, setOpenConversation] = useState<string | null>(null);

  const signOut = useCallback(() => {
    setUser(null);
    setPage("chat");
    setOpenConversation(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(signOut);
    if (getToken()) {
      api.me().then(setUser).catch(() => setUser(null)).finally(() => setChecking(false));
    }
  }, [signOut]);

  if (checking) return <div className="splash">Loading OnboardMate...</div>;
  if (!user) return <Login onLogin={setUser} />;

  const can = (p: string) => user.permissions.includes(p);
  const canApprove = can("approve:manager") || can("approve:hr") || can("approve:payroll");
  const canEscalations = user.permissions.some((p) => p.startsWith("escalations:"));

  const nav: { id: Page; label: string; show: boolean }[] = [
    { id: "chat", label: "Chat", show: true },
    { id: "requests", label: "My Requests", show: true },
    { id: "approvals", label: "Approvals", show: canApprove },
    { id: "escalations", label: "Escalations", show: canEscalations },
    { id: "audit", label: "Audit & Insights", show: can("audit:read") },
  ];

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="logo">OM</div>
          <div>
            <div className="brand-name">OnboardMate</div>
            <div className="brand-sub">Nimbus Technologies</div>
          </div>
        </div>
        <nav>
          {nav.filter((n) => n.show).map((n) => (
            <button key={n.id} className={`nav-item ${page === n.id ? "active" : ""}`} onClick={() => setPage(n.id)}>
              {n.label}
            </button>
          ))}
        </nav>
        <div className="user-card">
          <div className="avatar">{user.display_name.split(" ").map((p) => p[0]).join("")}</div>
          <div className="user-meta">
            <div className="user-name">{user.display_name}</div>
            <div className="user-role">{ROLE_LABEL[user.role] ?? user.role} · {user.employee_id}</div>
          </div>
          <button className="link" onClick={() => api.logout().finally(signOut)}>Sign out</button>
        </div>
      </aside>
      <main className="main">
        {page === "chat" && <ChatView user={user} initialConversation={openConversation} />}
        {page === "requests" && (
          <RequestsView onOpenConversation={(id) => { setOpenConversation(id); setPage("chat"); }} />
        )}
        {page === "approvals" && <ApprovalsView />}
        {page === "escalations" && <EscalationsView />}
        {page === "audit" && <AuditView />}
      </main>
    </div>
  );
}
