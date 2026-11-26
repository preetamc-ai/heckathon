import { useState } from "react";
import Markdown from "react-markdown";
import { api } from "../api";
import type { ChatMessage } from "../types";
import ActionCard from "./ActionCard";

const NODE_LABEL: Record<string, string> = {
  receive: "1 Receive", profile_lookup: "2 Profile lookup", decompose: "3 Decompose", delegate: "4 Delegate",
  aggregate: "5 Aggregate", synthesize: "6 Synthesize", validate: "7 Validate", execute: "8 Execute",
};

export default function MessageBubble({ message, onDecide, busy }: {
  message: ChatMessage; onDecide: (id: string, confirm: boolean) => void; busy: boolean;
}) {
  const [rating, setRating] = useState<number | null>(message.feedback ?? null);
  const [openCite, setOpenCite] = useState<string | null>(null);
  const meta = message.meta ?? {};

  if (message.role === "user") {
    return <div className="bubble user"><div className="content">{message.content}</div></div>;
  }

  const rate = (r: number) => {
    setRating(r);
    api.feedback(message.id, r).catch(() => setRating(null));
  };
  const special = meta.kind === "approval_update" || meta.kind === "escalation_reply";

  return (
    <div className={`bubble assistant ${special ? "update" : ""}`}>
      {special && <div className="update-tag">{meta.kind === "approval_update" ? "Approval update" : "Reply from support team"}</div>}
      <div className="content markdown"><Markdown>{message.content}</Markdown></div>

      {meta.action && <ActionCard action={meta.action} onDecide={onDecide} busy={busy} />}

      {meta.escalation && (
        <div className="escalation-note">Escalated to <strong>{meta.escalation.team}</strong> · ref {meta.escalation.id}</div>
      )}

      {!!meta.citations?.length && (
        <div className="citations">
          <span className="muted small">Sources:</span>
          {meta.citations.map((c) => (
            <button key={c.label} className={`cite ${openCite === c.label ? "open" : ""}`}
              onClick={() => setOpenCite(openCite === c.label ? null : c.label)} title={`${c.doc_id} · relevance ${c.score}`}>
              [{c.label}] {c.title} › {c.section}
            </button>
          ))}
          {meta.citations.filter((c) => c.label === openCite).map((c) => (
            <blockquote key={c.label} className="cite-excerpt">{c.excerpt}...<div className="muted small">{c.doc_id} · {c.source_file}</div></blockquote>
          ))}
        </div>
      )}

      {!!meta.steps?.length && (
        <details className="trace">
          <summary>How I handled this{meta.intents?.length ? ` · ${meta.intents.map((i) => i.intent).join(", ")}` : ""}</summary>
          <ol>
            {meta.steps.map((s, i) => (
              <li key={i}>
                <span className="node">{NODE_LABEL[s.node] ?? s.node}</span>
                <span>{s.label}</span>
                {s.detail && <span className="muted"> - {s.detail}</span>}
                {s.ms !== undefined && <span className="ms">{(s.ms / 1000).toFixed(1)}s</span>}
              </li>
            ))}
          </ol>
          {meta.trace_id && (
            <div className="muted small">Trace {meta.trace_id}{meta.trace_url && <> · <a href={meta.trace_url} target="_blank" rel="noreferrer">Open in Langfuse</a></>}</div>
          )}
        </details>
      )}

      {!special && (
        <div className="feedback">
          <button className={rating === 1 ? "on" : ""} onClick={() => rate(1)} aria-label="Helpful">👍</button>
          <button className={rating === -1 ? "on" : ""} onClick={() => rate(-1)} aria-label="Not helpful">👎</button>
        </div>
      )}
    </div>
  );
}
