import { createContext, useContext, useState } from "react";
import { authApi, type Me, type Role } from "./api";

// Who is signed in (0.5.6). The server enforces every role check; the screens
// use this only to hide what a role cannot do.
export const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);
const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };
export function can(me: Me | null, role: Role) {
  return !!me && RANK[me.role] >= RANK[role];
}

export function SignIn({ onSignedIn, note }: { onSignedIn: (me: Me) => void; note?: string | null }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      onSignedIn(await authApi.login(username.trim(), password));
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setPassword("");
      setBusy(false);
    }
  }
  return (
    <div className="signin">
      <form className="panel" onSubmit={(e) => void submit(e)}>
        <picture>
          <source media="(prefers-color-scheme: dark)" srcSet="/plenum-logo-dark.svg" />
          <img className="logo" src="/plenum-logo.svg" alt="Plenum GDF" />
        </picture>
        <div className="muted small tagline">Grounded Data Foundation for Buildings</div>
        <h2>Sign in</h2>
        {note ? (
          <div className="note" role="status">
            {note}
          </div>
        ) : null}
        <label>
          Username
          <input autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label>
          Password
          <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        <button className="primary" type="submit" disabled={busy || !username.trim() || !password}>
          Sign in
        </button>
        {err ? <div className="err">{err}</div> : null}
      </form>
    </div>
  );
}
