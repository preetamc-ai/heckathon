import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { ChatMessage, Conversation, User } from "../types";
import MessageBubble from "./MessageBubble";

const SUGGESTIONS: { agent: string; items: string[] }[] = [
  { agent: "HR", items: ["What's pending in my onboarding checklist?", "How many leaves do I have?", "Apply casual leave next Friday", "What are the upcoming holidays?"] },
  { agent: "Payroll", items: ["Show my latest payslip", "What is my UAN and PF balance?", "Explain my salary structure", "Claim transport allowance of Rs 1,500 for last month"] },
  { agent: "Timesheet", items: ["Which timesheets are pending?", "What are my project codes?", "Log 8 hours today on NTD-ONB-001", "Submit this week's timesheet"] },
  { agent: "IT Support", items: ["VPN disconnects after the MFA prompt, please raise a ticket", "What's the status of my IT tickets?", "I need Confluence access for project documentation", "How do I reset my password?"] },
  { agent: "Learning", items: ["Which mandatory trainings are overdue?", "Find courses on AWS", "Enrol me in TEC-AWS-CP", "What happens if I miss a training deadline?"] },
  { agent: "Logistics", items: ["Is my ID card ready?", "Show company cab routes for my location", "Where is my desk?", "Track my laptop shipment"] },
];

const FLOW = ["Receiving", "Loading your profile", "Understanding the request", "Consulting domain agents",
  "Gathering results", "Writing the answer", "Checking policy & permissions", "Finishing"];

export default function ChatView({ user, initialConversation }: { user: User; initialConversation: string | null }) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [current, setCurrent] = useState<string | null>(initialConversation);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  const loadConversations = () => api.conversations().then(setConversations).catch(() => {});
  useEffect(() => { loadConversations(); }, []);
  useEffect(() => {
    if (current) api.messages(current).then(setMessages).catch((e) => setError(e.message));
    else setMessages([]);
  }, [current]);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, busy]);
  useEffect(() => {
    if (!busy) return;
    setProgress(0);
    const t = setInterval(() => setProgress((p) => Math.min(p + 1, FLOW.length - 1)), 4000);
    return () => clearInterval(t);
  }, [busy]);

  const send = async (text: string) => {
    const message = text.trim();
    if (!message || busy) return;
    setInput("");
    setError("");
    setBusy(true);
    const temp: ChatMessage = { id: `tmp-${Date.now()}`, role: "user", content: message, meta: {}, created_at: new Date().toISOString() };
    setMessages((m) => [...m, temp]);
    try {
      const res = await api.chat(message, current);
      if (res.conversation_id !== current) setCurrent(res.conversation_id);
      const fresh = await api.messages(res.conversation_id);
      setMessages(fresh);
      loadConversations();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  };

  const decide = async (actionId: string, confirm: boolean) => {
    if (!current) return;
    setBusy(true);
    setError("");
    try {
      await api.decide(actionId, confirm);
      setMessages(await api.messages(current));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not record your decision");
      setMessages(await api.messages(current));
    } finally {
      setBusy(false);
    }
  };

  const firstName = user.display_name.split(" ")[0];

  return (
    <div className="chat-layout">
      <section className="conversations">
        <button className="primary block" onClick={() => setCurrent(null)}>+ New conversation</button>
        <div className="conv-list">
          {conversations.map((c) => (
            <button key={c.id} className={`conv ${c.id === current ? "active" : ""}`} onClick={() => setCurrent(c.id)}>
              <span className="conv-title">{c.title}</span>
              <span className="conv-date">{new Date(c.updated_at).toLocaleDateString()}</span>
            </button>
          ))}
          {!conversations.length && <p className="muted small">No conversations yet.</p>}
        </div>
      </section>

      <section className="thread">
        <div className="messages">
          {!messages.length && !busy && (
            <div className="welcome">
              <h1>Hi {firstName}, how can I help today?</h1>
              <p className="muted">I can answer policy questions and get routine HR, payroll, timesheet, IT, learning and logistics tasks done.
                I always show you a request before submitting it, and sensitive requests go to the right approver.</p>
              <div className="suggestion-grid">
                {SUGGESTIONS.map((g) => (
                  <div key={g.agent} className="suggestion-group">
                    <div className="suggestion-head">{g.agent} Agent</div>
                    {g.items.map((s) => <button key={s} className="chip" onClick={() => send(s)}>{s}</button>)}
                  </div>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <MessageBubble key={m.id} message={m} onDecide={decide} busy={busy} />
          ))}
          {busy && (
            <div className="bubble assistant thinking">
              <div className="dots"><span /><span /><span /></div>
              <div>
                <div>{FLOW[progress]}...</div>
                <div className="muted small">Running on a local model; this can take up to a minute on CPU.</div>
              </div>
            </div>
          )}
          {error && <div className="error inline">{error}</div>}
          <div ref={endRef} />
        </div>
        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(input); }}>
          <textarea value={input} maxLength={2000} placeholder="Ask about leave, payslips, timesheets, IT, training, transport..."
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); } }} rows={2} />
          <button className="primary" disabled={busy || !input.trim()}>Send</button>
        </form>
        <p className="disclaimer">OnboardMate uses approved company sources and your own records only. Verify important details; it never approves leave or changes payroll on its own.</p>
      </section>
    </div>
  );
}
