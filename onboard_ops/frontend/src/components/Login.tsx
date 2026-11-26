import { useState } from "react";
import { api } from "../api";
import type { User } from "../types";

const DEMO = [
  ["ananya.rao", "New joiner, Bengaluru"],
  ["rohit.sharma", "New joiner, Pune (remote)"],
  ["neha.joshi", "Intern (restricted)"],
  ["vikram.menon", "Manager - approves leave & access"],
  ["priya.nair", "HR - record changes, HR escalations"],
  ["suresh.iyer", "Payroll - bank & transport claims"],
  ["kavya.reddy", "IT Service Desk - IT escalations"],
  ["arjun.desai", "Admin - audit & insights"],
];

export default function Login({ onLogin }: { onLogin: (u: User) => void }) {
  const [username, setUsername] = useState("ananya.rao");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onLogin(await api.login(username, password));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <form className="login-card" onSubmit={submit}>
        <div className="brand login-brand">
          <div className="logo">OM</div>
          <div>
            <div className="brand-name dark">OnboardMate</div>
            <div className="brand-sub dark">Your AI employee buddy</div>
          </div>
        </div>
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required /></label>
        <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></label>
        {error && <div className="error">{error}</div>}
        <button className="primary" disabled={busy}>{busy ? "Signing in..." : "Sign in"}</button>
        <details className="demo-users">
          <summary>Demo accounts (local testing only)</summary>
          <p>Password for all demo accounts is shown by <code>python -m app.seed</code>.</p>
          <ul>
            {DEMO.map(([u, d]) => (
              <li key={u}><button type="button" className="link" onClick={() => setUsername(u)}>{u}</button> - {d}</li>
            ))}
          </ul>
        </details>
      </form>
    </div>
  );
}
