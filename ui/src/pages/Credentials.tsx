import { useEffect, useState } from "react";
import { can, useMe } from "../auth";
import { credentialsApi, notifyChanged, type CredentialEvent, type KeyStatus, type StoredCredential } from "../api";
import { Empty } from "../States";

const KIND_HELP: Record<string, string> = {
  login: "username and password (Distech REST, most controllers)",
  token: "an API token",
  certificate: "a private key or certificate (PEM)",
};

// What each kind of data source logs in with; the first is the default.
const SOURCE_CREDENTIAL_KINDS: Record<string, string[]> = {
  "distech-rest": ["login"],
  mqtt: ["login"], // a broker's
  haystack: ["login"], // a Haystack server's
};
export const usesCredentials = (source: string) => source in SOURCE_CREDENTIAL_KINDS;

// The logins one kind of data source uses (decisions 2026-11-09, 0.6.2),
// stored encrypted. Write-only: a secret can be set or replaced here, never
// shown — not to this screen, the API or the agent. An operator's to manage.
export default function CredentialsTool({ source, label }: { source: string; label: string }) {
  const me = useMe();
  const canEdit = can(me, "operator");
  const kinds = SOURCE_CREDENTIAL_KINDS[source] ?? ["login"];
  const [creds, setCreds] = useState<StoredCredential[]>([]);
  const [key, setKey] = useState<KeyStatus | null>(null);
  const [events, setEvents] = useState<CredentialEvent[] | null>(null);
  const [open, setOpen] = useState(false);
  const [replacing, setReplacing] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [kind, setKind] = useState(kinds[0]);
  const [username, setUsername] = useState("");
  const [secret, setSecret] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const load = () =>
    credentialsApi
      .list(source)
      .then((r) => {
        setCreds(r.credentials);
        setKey(r.key);
      })
      .catch((e) => setErr(e.message));
  useEffect(() => {
    setEvents(null);
    load();
  }, [source]);
  function reset() {
    setOpen(false);
    setReplacing(null);
    setName("");
    setKind(kinds[0]);
    setUsername("");
    setSecret("");
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    try {
      const r = replacing
        ? await credentialsApi.update(replacing, { secret, username: username || undefined })
        : await credentialsApi.create({ name: name.trim(), kind, secret, username: username || undefined, source_kind: source });
      setSecret("");
      if (r.problems.length) return setErr(r.problems.join("; "));
      reset();
      load();
      notifyChanged();
    } catch (ex) {
      setSecret("");
      setErr((ex as Error).message);
    }
  }
  async function remove(c: StoredCredential) {
    if (!window.confirm(`Delete the credential ${c.name}?`)) return;
    try {
      const r = await credentialsApi.remove(c.name);
      if (r.problems.length) return setErr(r.problems.join("; "));
      load();
    } catch (ex) {
      setErr((ex as Error).message);
    }
  }
  const form = open || replacing;
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>Credentials</h2>
      <p className="muted" style={{ marginTop: 0 }}>
        The logins {label} devices use, encrypted before they reach the database. A secret can be set or replaced
        here but never shown again. A device picks one by name (Add device, or its popup); the node that polls it
        fetches the login with its own token.
      </p>
      {key && !key.ok ? (
        <div className="err">
          The master key is not usable: {key.problem} — set on the host (runbook §8.6).
        </div>
      ) : null}
      {creds.length ? (
        <table className="checks">
          <thead>
            <tr>
              <th>name</th>
              <th>kind</th>
              <th>username</th>
              <th>used by</th>
              <th>last used</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {creds.map((c) => (
              <tr key={c.name}>
                <td>
                  <b>{c.name}</b>
                  <div className="mono small muted">{c.ref}</div>
                </td>
                <td>{c.kind}</td>
                <td>{c.username ?? "—"}</td>
                <td>
                  {c.used_by} device{c.used_by === 1 ? "" : "s"}
                  {c.nodes.length ? <span className="muted"> ({c.nodes.join(", ")})</span> : null}
                </td>
                <td>{c.last_used_at ? new Date(c.last_used_at).toLocaleString() : "never"}</td>
                <td>
                  {canEdit ? (
                    <>
                      <button
                        className="small"
                        onClick={() => {
                          reset();
                          setReplacing(c.name);
                          setKind(c.kind);
                          setUsername(c.username ?? "");
                        }}
                      >
                        Replace secret
                      </button>{" "}
                      <button className="small" disabled={c.used_by > 0} title={c.used_by ? "in use" : ""} onClick={() => void remove(c)}>
                        Delete
                      </button>
                    </>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty>No {label} credentials yet.</Empty>
      )}
      {form ? (
        <form className="editform" onSubmit={(e) => void save(e)} autoComplete="off">
          <div className="row">
            {replacing ? (
              <b>{replacing}</b>
            ) : (
              <>
                <input autoFocus placeholder="name, e.g. lakeside" value={name} onChange={(e) => setName(e.target.value)} />
                {kinds.length > 1 ? (
                  <select value={kind} onChange={(e) => setKind(e.target.value)} title={KIND_HELP[kind]}>
                    {kinds.map((k) => (
                      <option key={k} value={k}>
                        {k}
                      </option>
                    ))}
                  </select>
                ) : null}
              </>
            )}
            {kind === "login" ? (
              <input placeholder="username" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" />
            ) : null}
          </div>
          <div className="row">
            {kind === "certificate" && !replacing ? (
              <textarea placeholder="PEM" value={secret} onChange={(e) => setSecret(e.target.value)} rows={4} style={{ width: "100%" }} />
            ) : (
              <input
                type="password"
                autoFocus={!!replacing}
                placeholder={replacing ? "new secret" : kind === "token" ? "token" : "password"}
                value={secret}
                onChange={(e) => setSecret(e.target.value)}
                autoComplete="new-password"
              />
            )}
            <button className="primary" type="submit" disabled={!secret || (!replacing && !name.trim())}>
              {replacing ? "Replace" : "Save"}
            </button>
            <button type="button" onClick={reset}>
              Cancel
            </button>
          </div>
          <p className="muted small">Once saved, the secret cannot be read back. Nodes pick up a replaced secret the next time a device refuses the old one.</p>
        </form>
      ) : canEdit ? (
        <div className="row" style={{ marginTop: 8 }}>
          <button onClick={() => setOpen(true)} disabled={key ? !key.ok : true}>
            New credential
          </button>
          <button onClick={() => (events ? setEvents(null) : void credentialsApi.events(source).then((r) => setEvents(r.events)).catch((e) => setErr(e.message)))}>
            {events ? "Hide activity" : "Activity"}
          </button>
        </div>
      ) : null}
      {events ? (
        <table className="checks small" style={{ marginTop: 8 }}>
          <tbody>
            {events.map((e, i) => (
              <tr key={i}>
                <td>{new Date(e.at).toLocaleString()}</td>
                <td>
                  <b>{e.action}</b>
                </td>
                <td>{e.credential ?? ""}</td>
                <td>{e.node ?? ""}</td>
                <td className="muted">{e.actor ?? ""}</td>
                <td className="muted">{e.detail ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}
