import { Fragment, useCallback, useEffect, useState } from "react";
import { can, useMe } from "../auth";
import {
  api,
  authApi,
  credentialsApi,
  tokensApi,
  usersApi,
  type AccessToken,
  type ConnectInfo,
  type AppUser,
  type Role,
  notifyChanged,
  settingsApi,
  publishApi,
  qualityApi,
  type QualityCheck,
  type QualityRules,
  type PublishStore,
  type AcqNode,
  type AgentConfig,
  type ConfigExportResult,
  type NodeToken,
  type SettingField,
  type SamplingRules,
} from "../api";
import { Empty } from "../States";

// Connect a model from the screen. Secrets are written to a file the app
// owns on the host and never sent back; a field the server set in the
// environment is shown as such and cannot be changed here.

const LABELS: Record<string, { label: string; help: string; providers?: string[] }> = {
  PLENUM_LLM_PROVIDER: { label: "Provider", help: "anthropic — api.anthropic.com or any host that speaks the Messages API. bedrock — AWS Bedrock, or an enterprise gateway that looks like it." },
  PLENUM_LLM_MODEL: { label: "Model", help: "e.g. claude-sonnet-4-5 (anthropic) or us.anthropic.claude-sonnet-4-5 (bedrock)." },
  PLENUM_LLM_BASE_URL: { label: "Base URL", help: "Optional. Your gateway's endpoint; leave blank for the provider's own." },
  ANTHROPIC_API_KEY: { label: "API key", help: "", providers: ["anthropic"] },
  AWS_ACCESS_KEY_ID: { label: "AWS access key ID", help: "", providers: ["bedrock"] },
  AWS_SECRET_ACCESS_KEY: { label: "AWS secret access key", help: "", providers: ["bedrock"] },
  AWS_SESSION_TOKEN: { label: "AWS session token", help: "Only for temporary credentials.", providers: ["bedrock"] },
  AWS_REGION: { label: "AWS region", help: "Default us-west-2.", providers: ["bedrock"] },
};

// A client connected over MCP (plenum serve, or /mcp with an access token)
// reads and dry-runs only, until an admin allows builds here: over MCP
// nothing in Plenum hears the go. It is the master switch for both.
function McpPanel() {
  const [allow, setAllow] = useState<boolean | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    settingsApi
      .mcp()
      .then((r) => setAllow(r.allow_builds))
      .catch((e) => setErr(e.message));
  }, []);
  async function set(v: boolean) {
    try {
      setAllow((await settingsApi.saveMcp(v)).allow_builds);
    } catch (e) {
      setErr((e as Error).message);
    }
  }
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2>MCP</h2>
      <label
        className="row"
        data-tip="Off: an assistant connected over MCP can read the model and show dry runs, and cannot change anything. On: it can build, and its own approval prompt is the only check."
      >
        <input type="checkbox" checked={allow === true} disabled={allow === null} onChange={(e) => void set(e.target.checked)} />
        Allow builds over MCP
      </label>
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

// Where Plenum publishes the model (0.14.0). The password is written to the
// credential store and never sent back.
function PublishStorePanel() {
  const [f, setF] = useState({ host: "", username: "", port: "8123", database: "plenum", secure: false, password: "", days: "90" });
  const [saved, setSaved] = useState<PublishStore | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const show = (s: PublishStore) => {
    setSaved(s);
    setF({ host: s.host ?? "", username: s.username ?? "", port: String(s.port), database: s.database, secure: s.secure, password: "", days: String(s.sample_days) });
  };
  useEffect(() => {
    publishApi
      .store()
      .then(show)
      .catch((e) => setMsg({ ok: false, text: e.message }));
  }, []);
  async function save() {
    setBusy("saving");
    setMsg(null);
    try {
      const s = await publishApi.saveStore({
        host: f.host.trim(),
        username: f.username.trim(),
        port: Number(f.port) || 0,
        database: f.database.trim(),
        secure: f.secure,
        sample_days: Number(f.days) || 0,
        ...(f.password ? { password: f.password } : {}),
      });
      if (s.problems.length) setMsg({ ok: false, text: s.problems.join("; ") });
      else {
        show(s);
        setMsg({ ok: s.configured, text: s.configured ? "Saved." : "Saved; the password is still missing." });
      }
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }
  async function test() {
    setBusy("testing");
    setMsg(null);
    try {
      const r = await publishApi.testStore();
      setMsg(r.ok ? { ok: true, text: `Connected: ClickHouse ${r.version}, database ${r.database}. Plenum can make its tables there.` } : { ok: false, text: r.problems.join("; ") });
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2>Analytics store</h2>
      <div className="settings">
        <label className="field">
          <span>Host</span>
          <input value={f.host} placeholder="clickhouse.example.org" data-tip="the ClickHouse server's name or address, with no http:// in front" onChange={(e) => setF({ ...f, host: e.target.value })} />
        </label>
        <label className="field">
          <span>Port</span>
          <input value={f.port} data-tip="ClickHouse's HTTP port: 8123, or 8443 over https" onChange={(e) => setF({ ...f, port: e.target.value })} />
        </label>
        <label className="row" data-tip="tick when the server answers over https">
          <input type="checkbox" checked={f.secure} onChange={(e) => setF({ ...f, secure: e.target.checked })} />
          Connect over https
        </label>
        <label className="field">
          <span>Database</span>
          <input value={f.database} data-tip="the empty database made for Plenum; Plenum makes its own tables in it" onChange={(e) => setF({ ...f, database: e.target.value })} />
        </label>
        <label className="field">
          <span>Account</span>
          <input value={f.username} autoComplete="off" data-tip="Plenum's own account on the store, with full rights on that database only" onChange={(e) => setF({ ...f, username: e.target.value })} />
        </label>
        <label className="field">
          <span>Password{saved?.password_set ? <em> · saved</em> : null}</span>
          <input
            type="password"
            autoComplete="new-password"
            placeholder={saved?.password_set ? "set — type to replace" : "not set"}
            value={f.password}
            onChange={(e) => setF({ ...f, password: e.target.value })}
          />
        </label>
        <label className="field">
          <span>Keep samples in Plenum (days)</span>
          <input
            value={f.days}
            data-tip="how long Plenum keeps a sample after it is in the store. A sample that was not sent is never deleted by age. Inside this window Plenum still has what the device sent"
            onChange={(e) => setF({ ...f, days: e.target.value })}
          />
        </label>
      </div>
      <div className="row" style={{ marginTop: 14 }}>
        <button className="primary" disabled={!!busy || !f.host.trim() || !f.username.trim()} onClick={() => void save()}>
          {busy === "saving" ? "…" : "Save"}
        </button>
        <button disabled={!!busy || !saved?.configured} onClick={() => void test()}>
          {busy === "testing" ? "Testing…" : "Test connection"}
        </button>
        {msg ? <span className={msg.ok ? "pill ok" : "err"}>{msg.text}</span> : null}
      </div>
    </div>
  );
}

// Sampling rules (0.19.1): which of a point's samples are kept in the analytics
// store. Read here; set by asking the agent, which says how many points a
// rule changes before it is set.
function SamplingPanel() {
  const [got, setGot] = useState<SamplingRules | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    publishApi
      .sampling()
      .then(setGot)
      .catch((e) => setErr(e.message));
  }, []);
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2 data-tip="which of a point's samples are kept in the analytics store. Plenum reads every point at its device's rate and holds every sample; a rule keeps fewer in the store for a group of points">
        Sampling rules
      </h2>
      {err ? <div className="err">{err}</div> : null}
      {got ? (
        <table className="checks" style={{ marginTop: 8 }}>
          <thead>
            <tr>
              <th>Points</th>
              <th>Kept in the store</th>
              <th data-tip="bound points this line decides for now">Decides for</th>
              <th>Set by</th>
            </tr>
          </thead>
          <tbody>
            {got.rules.map((r, i) => (
              <Fragment key={r.id}>
                {i === 0 || got.rules[i - 1].default !== r.default ? (
                  <tr>
                    <td colSpan={4} className="muted small">
                      {r.default ? (
                        <span data-tip="what is kept for a point no rule below covers, by its kind of value. Plenum ships with these; ask the agent to change one">
                          Default
                        </span>
                      ) : (
                        <span data-tip="a rule covers a Brick class and every class under it, and decides before a default does. The nearest class to a point wins">
                          Rules
                        </span>
                      )}
                    </td>
                  </tr>
                ) : null}
                <tr>
                  <td>{r.group_words}</td>
                  <td>
                    {r.problem ? (
                      <span className="pill advisory" data-tip={r.problem}>
                        not in use
                      </span>
                    ) : (
                      <>
                        {r.words}
                        {r.keep === "every" && got.read_every ? (
                          <span className="muted" data-tip="every sample is every reading of the device. How often a device is read is its tuning, under Data sources">
                            {" "}
                            · {got.read_every}, as the devices are read
                          </span>
                        ) : null}
                        {r.keep === "change" ? (
                          <span className="muted" data-tip="the point is still read at its device's rate. A sample is kept when its value or a status flag differs from the last one kept, and at least this often">
                            {" "}
                            · as read
                          </span>
                        ) : null}
                      </>
                    )}
                  </td>
                  <td>
                    {r.points.toLocaleString()} <span className="muted">of {got.points.toLocaleString()}</span>
                  </td>
                  <td className="muted">{r.set_by === "plenum" ? "Plenum" : `${r.set_by ?? ""}${r.set_at ? ` · ${new Date(r.set_at).toLocaleDateString()}` : ""}`}</td>
                </tr>
              </Fragment>
            ))}
            {got.rules.every((r) => r.default) ? (
              <tr>
                <td colSpan={4} className="muted small">
                  Rules: none. The defaults decide for every point.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      ) : null}
      <div className="muted small" style={{ marginTop: 8 }}>Set by asking the agent, for example "keep energy sensors every 15 minutes".</div>
    </div>
  );
}

// Data quality sensitivity rules (0.20.3): what a check takes for a finding,
// for a group of points. Read here; set by asking the agent.
const CHECK_WORDS: Record<string, string> = {
  missing: "Missing",
  flatline: "Flatline",
  range: "Out of range",
  spike: "Spike",
  counter: "Counter fault",
};
// Custom checks (0.20.6): an owner's own conditions, run with the five.
// Read here; set by asking the agent.
function QualityChecksPanel() {
  const [got, setGot] = useState<QualityCheck[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    qualityApi
      .checks()
      .then((r) => setGot(r.checks))
      .catch((e) => setErr(e.message));
  }, []);
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2 data-tip="checks of your own, beside the five Plenum ships with: a condition that is true of a bad sample, for a group of points. What one finds is listed on the Data quality page like any other finding">
        Custom data quality checks
      </h2>
      {err ? <div className="err">{err}</div> : null}
      {got ? (
        <table className="checks" style={{ marginTop: 8 }}>
          <thead>
            <tr>
              <th>Name</th>
              <th>Points</th>
              <th>A finding when</th>
              <th data-tip="points in the store the check runs on, of those in its group. A point is left out when its equipment has no point the condition names in [ ], or more than one">Checks</th>
              <th>Set by</th>
            </tr>
          </thead>
          <tbody>
            {got.map((c) => (
              <tr key={c.id}>
                <td>{c.name}</td>
                <td>{c.group_words}</td>
                <td>
                  {c.problem ? (
                    <span className="pill advisory" data-tip={c.problem}>
                      not in use
                    </span>
                  ) : (
                    <>
                      <code>{c.words}</code>
                      {c.off ? <span className="pill advisory"> off</span> : null}
                    </>
                  )}
                </td>
                <td>
                  {c.checked.toLocaleString()}
                  {c.checked < c.points ? <span className="muted"> of {c.points.toLocaleString()}</span> : null}
                </td>
                <td className="muted">{c.set_by ?? ""}</td>
              </tr>
            ))}
            {got.length ? null : (
              <tr>
                <td colSpan={5} className="muted small">
                  None. Plenum runs its five checks.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      ) : null}
      <div className="muted small" style={{ marginTop: 8 }}>
        Set by asking the agent, for example "flag any flow sensor that reads zero while its fan runs", or "look for zone temperatures more than 4 degrees above setpoint for an hour last week" to look once without saving. A check is used from the next
        run of the checks.
      </div>
    </div>
  );
}

function QualityRulesPanel() {
  const [got, setGot] = useState<QualityRules | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  useEffect(() => {
    qualityApi
      .rules()
      .then(setGot)
      .catch((e) => setErr(e.message));
  }, []);
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2 data-tip="what each data quality check takes for a finding. Plenum ships with defaults by Brick class and unit; a rule changes one check for a group of points, and the most specific rule decides">
        Data quality rules
      </h2>
      {err ? <div className="err">{err}</div> : null}
      {got ? (
        <table className="checks" style={{ marginTop: 8 }}>
          <thead>
            <tr>
              <th>Check</th>
              <th>Points</th>
              <th>What it takes</th>
              <th data-tip="points in the store this rule's group has now">Covers</th>
              <th>Set by</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td colSpan={5} className="muted small">
                Rules
              </td>
            </tr>
            {got.rules.map((r) => (
              <tr key={r.id}>
                <td>{CHECK_WORDS[r.check]}</td>
                <td>{r.group_words}</td>
                <td>
                  {r.problem ? (
                    <span className="pill advisory" data-tip={r.problem}>
                      not in use
                    </span>
                  ) : (
                    r.words
                  )}
                </td>
                <td>{r.points.toLocaleString()}</td>
                <td className="muted">
                  {r.set_by ?? ""}
                  {r.set_at ? ` · ${new Date(r.set_at).toLocaleDateString()}` : ""}
                </td>
              </tr>
            ))}
            {got.rules.length ? null : (
              <tr>
                <td colSpan={5} className="muted small">
                  None. The defaults decide for every point.
                </td>
              </tr>
            )}
            <tr>
              <td colSpan={5} className="muted small">
                <button className="small" onClick={() => setAll(!all)} aria-expanded={all}>
                  {all ? "Hide the defaults" : `Show the ${got.defaults.length} defaults`}
                </button>
              </td>
            </tr>
            {all
              ? got.defaults.map((d, i) => (
                  <tr key={i}>
                    <td>{CHECK_WORDS[d.check]}</td>
                    <td>
                      {d.group_words}
                      {d.unit ? <span className="muted"> in {d.unit}</span> : null}
                    </td>
                    <td>{d.words}</td>
                    <td />
                    <td className="muted">Plenum</td>
                  </tr>
                ))
              : null}
          </tbody>
        </table>
      ) : null}
      <div className="muted small" style={{ marginTop: 8 }}>
        Set by asking the agent, for example "flag supply air temperature flatlines after 30 minutes". A rule is used from the next run of the checks.
      </div>
    </div>
  );
}

// One Plenum is one owner; the owner is the root of the tree. Another owner
// is another Plenum.
function OwnerPanel() {
  const [name, setName] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    settingsApi
      .owner()
      .then((o) => {
        setName(o.owner_name ?? "");
        setSaved(o.owner_name);
      })
      .catch((e) => setErr(e.message));
  }, []);
  async function save() {
    try {
      const o = await settingsApi.saveOwner(name.trim() || null);
      setSaved(o.owner_name);
      notifyChanged();
    } catch (e) {
      setErr((e as Error).message);
    }
  }
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2>Owner</h2>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <input placeholder="e.g. Example Health" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="primary" type="submit" disabled={(name.trim() || null) === saved}>
          Save
        </button>
        {saved ? <span className="muted">tree root: {saved}</span> : null}
      </form>
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

// "2 min ago": the exact time is on hover
function ago(iso: string | null): string {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return "just now";
  if (s < 7200) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

function NodesPanel() {
  const [nodes, setNodes] = useState<AcqNode[]>([]);
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [host, setHost] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [exported, setExported] = useState<ConfigExportResult | null>(null);
  const [tokens, setTokens] = useState<Record<string, NodeToken | undefined>>({});
  const load = () =>
    api
      .nodes()
      .then(async (r) => {
        setNodes(r.nodes);
        // the day's count of samples takes seconds on a busy install: the
        // block is shown first and the count is filled in when it arrives
        api
          .nodes(true)
          .then((full) => setNodes(full.nodes))
          .catch(() => undefined);
        const t: Record<string, NodeToken | undefined> = {};
        await Promise.all(
          r.nodes.map((n) =>
            credentialsApi
              .tokens(n.code)
              .then((x) => (t[n.code] = x.tokens.find((k) => !k.revoked_at)))
              .catch(() => undefined),
          ),
        );
        setTokens(t);
      })
      .catch((e) => setErr(e.message));
  useEffect(() => {
    load();
  }, []);
  async function revoke(code: string) {
    if (!window.confirm(`Revoke ${code}'s token? Its drivers keep polling with what they hold, but cannot fetch a login again until a new token is installed.`)) return;
    try {
      const r = await credentialsApi.revokeTokens(code);
      if (r.problems.length) return setErr(r.problems.join("; "));
      load();
    } catch (ex) {
      setErr((ex as Error).message);
    }
  }
  async function register(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    try {
      const r = await api.registerNode({ code, label: label || undefined, host: host || undefined });
      if (r.problems.length) return setErr(r.problems.join("; "));
      setOpen(false);
      setCode("");
      setLabel("");
      setHost("");
      load();
    } catch (ex) {
      setErr((ex as Error).message);
    }
  }
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2>Nodes</h2>
      {nodes.length ? (
        <div className="node-list">
          {nodes.map((n) => {
            const tok = tokens[n.code];
            return (
              <div className="node-block" key={n.id}>
                <div className="node-head">
                  <span>
                    <b>{n.code}</b>
                    {n.label !== n.code ? <span className="muted"> {n.label}</span> : null}
                    <span className="muted"> · host </span>
                    <span
                      className="mono"
                      title="double-click to change (ip/prefix the node's BACnet proxy binds)"
                      onDoubleClick={() => {
                        const v = window.prompt(`Host for ${n.code} (ip/prefix, e.g. 10.0.0.5/24)`, n.host ?? "");
                        if (v === null) return;
                        void api
                          .setNode(n.code, { code: n.code, host: v.trim() || null })
                          .then((r) => (r.problems.length ? setErr(r.problems.join("; ")) : load()))
                          .catch((e) => setErr(e.message));
                      }}
                    >
                      {n.host ?? "—"}
                    </span>
                  </span>
                  <button onClick={() => void api.exportConfig(n.code).then(setExported).catch((e) => setErr(e.message))}>
                    Export VOLTTRON config
                  </button>
                </div>
                <dl className="node-facts">
                  <div>
                    <dt>devices</dt>
                    <dd>
                      {n.connections} <span className="muted">({n.enabled} enabled)</span>
                    </dd>
                  </div>
                  <div>
                    <dt>bound points</dt>
                    <dd>{n.bound_points.toLocaleString()}</dd>
                  </div>
                  <div>
                    <dt>last sample</dt>
                    <dd title={n.last_sample_at ? new Date(n.last_sample_at).toLocaleString() : undefined}>{ago(n.last_sample_at)}</dd>
                  </div>
                  <div>
                    <dt>samples, last 24 h</dt>
                    <dd>{n.samples_24h == null ? <span className="muted">counting…</span> : n.samples_24h.toLocaleString()}</dd>
                  </div>
                  <div>
                    <dt title="whether the node has fetched and applied the device configs Plenum wants it to poll">device configs</dt>
                    <dd
                      title={
                        n.config === "never"
                          ? "the node has not asked for its configs: plenum-node-sync is not running on it"
                          : n.config === "error"
                            ? (n.config_error ?? "")
                            : n.config_applied_at
                              ? `applied ${new Date(n.config_applied_at).toLocaleString()}`
                              : "asked, not applied yet"
                      }
                    >
                      {n.config === "current" ? (
                        "current"
                      ) : n.config === "behind" ? (
                        "applying…"
                      ) : n.config === "error" ? (
                        <span className="err">failed</span>
                      ) : (
                        <span className="muted">not syncing</span>
                      )}
                    </dd>
                  </div>
                </dl>
                <div className="node-token">
                  <span className="muted" title="what the node uses to fetch logins and its device configs; issued on the host">
                    token
                  </span>{" "}
                  {tok ? (
                    <>
                      <span className="mono" title={`issued ${new Date(tok.created_at).toLocaleString()}`}>
                        {tok.prefix}…
                      </span>{" "}
                      <span className="muted small" title={tok.last_used_at ? new Date(tok.last_used_at).toLocaleString() : undefined}>
                        {tok.last_used_at ? `used ${ago(tok.last_used_at)}` : "never used"}
                      </span>{" "}
                      <button className="small" onClick={() => void revoke(n.code)}>
                        Revoke
                      </button>
                    </>
                  ) : (
                    <span className="muted small" title={`On the Plenum host: plenum node token ${n.code} --out FILE`}>
                      none
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <Empty>No nodes yet.</Empty>
      )}
      {open ? (
        <form className="row editform" onSubmit={(e) => void register(e)}>
          <input autoFocus placeholder="code, e.g. node-1" value={code} onChange={(e) => setCode(e.target.value)} />
          <input placeholder="label" value={label} onChange={(e) => setLabel(e.target.value)} />
          <input placeholder="host (IP)" value={host} onChange={(e) => setHost(e.target.value)} />
          <button className="primary" type="submit" disabled={!code.trim()}>
            Register
          </button>
          <button type="button" onClick={() => setOpen(false)}>
            Cancel
          </button>
        </form>
      ) : (
        <button style={{ marginTop: 8 }} onClick={() => setOpen(true)}>
          New node
        </button>
      )}
      {exported ? (
        <div className="editform">
          <b>{exported.node}</b>: {exported.devices.length} device config(s) written
          {exported.deleted.length ? `, ${exported.deleted.length} withdrawn` : ""}
          {exported.skipped.length ? `, ${exported.skipped.length} skipped (nothing bound)` : ""} to{" "}
          <span className="mono">{exported.out_dir}</span>. On the node, run <span className="mono">{exported.script}</span>:
          <pre className="mono small" style={{ maxHeight: 180, overflow: "auto" }}>
            {exported.script_text}
          </pre>
          <button onClick={() => setExported(null)}>Close</button>
        </div>
      ) : null}
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

// Everyone: their own password. A change ends their other sessions.
function MyAccountPanel() {
  const [open, setOpen] = useState(false);
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (next !== again) return setMsg({ ok: false, text: "the two new passwords differ" });
    try {
      const r = await authApi.changePassword(cur, next);
      setMsg(r.problems.length ? { ok: false, text: r.problems.join("; ") } : { ok: true, text: "Password changed; your other sessions were signed out." });
      if (!r.problems.length) setOpen(false);
    } catch (ex) {
      setMsg({ ok: false, text: (ex as Error).message });
    } finally {
      setCur("");
      setNext("");
      setAgain("");
    }
  }
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2>My account</h2>
      {open ? (
        <form className="row editform" onSubmit={(e) => void save(e)} autoComplete="off">
          <input type="password" placeholder="current password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} />
          <input type="password" placeholder="new password (12+)" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
          <input type="password" placeholder="again" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
          <button className="primary" type="submit" disabled={!cur || next.length < 12}>
            Change
          </button>
          <button type="button" onClick={() => setOpen(false)}>
            Cancel
          </button>
        </form>
      ) : (
        <button onClick={() => setOpen(true)}>Change password</button>
      )}
      {msg ? <div className={msg.ok ? "muted" : "err"}>{msg.text}</div> : null}
    </div>
  );
}

// Copy one value, and say that it was copied.
function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="small"
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        });
      }}
    >
      {done ? "Copied" : "Copy"}
    </button>
  );
}

// Everyone: access tokens for an AI client that connects to Plenum over the
// network (/mcp). A token stands for its user and carries their role. It is
// shown once. An admin can also see and revoke everyone's.
function TokensPanel() {
  const me = useMe();
  const admin = can(me, "admin");
  const [everyone, setEveryone] = useState(false);
  const [tokens, setTokens] = useState<AccessToken[]>([]);
  const [name, setName] = useState("");
  const [days, setDays] = useState(90);
  const [made, setMade] = useState<{ secret: string; name: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [info, setInfo] = useState<ConnectInfo | null>(null);
  const load = useCallback(() => {
    tokensApi
      .list(everyone)
      .then((r) => setTokens(r.tokens))
      .catch((e) => setErr(e.message));
    tokensApi
      .connect()
      .then(setInfo)
      .catch(() => setInfo(null));
  }, [everyone]);
  useEffect(load, [load]);
  async function create(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    try {
      const r = await tokensApi.create(name, days);
      if (!r.ok || !r.secret) return setErr(r.problems.join("; "));
      setMade({ secret: r.secret, name });
      setName("");
      load();
    } catch (ex) {
      setErr((ex as Error).message);
    }
  }
  async function revoke(t: AccessToken) {
    setErr(null);
    try {
      const r = await tokensApi.revoke(t.id);
      if (!r.ok) setErr(r.problems.join("; "));
      load();
    } catch (ex) {
      setErr((ex as Error).message);
    }
  }
  const url = `${window.location.origin}/mcp`;
  const state = (t: AccessToken) => (t.active ? "active" : t.revoked_at ? "revoked" : "expired");
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2>Access tokens</h2>
      <div className="row" style={{ marginBottom: 8 }}>
        <span className="muted">
          MCP address <span className="mono">{url}</span>
        </span>
        <CopyButton text={url} />
        {info?.ca ? (
          <a className="button" href="/api/auth/ca.crt" download="plenum-ca.crt" data-tip="For a computer that does not trust this host's certificate yet. Help says how to install it.">
            Download certificate
          </a>
        ) : null}
        <button type="button" onClick={load} data-tip="Read the tokens' last use, and any refused connection, again">
          Check connection
        </button>
      </div>
      {made ? (
        <div className="panel made-token">
          <div>
            Token for <b>{made.name}</b>. Copy what your client asks for now: the token is not shown again.
          </div>
          <table className="copy-rows">
            <tbody>
              {(
                [
                  ["URL", url],
                  ["Header name", "Authorization"],
                  ["Header value", `Bearer ${made.secret}`],
                  ["Token only", made.secret],
                ] as [string, string][]
              ).map(([label, value]) => (
                <tr key={label}>
                  <th>{label}</th>
                  <td>
                    <input readOnly className="mono" value={value} aria-label={label} onFocus={(e) => e.currentTarget.select()} />
                  </td>
                  <td>
                    <CopyButton text={value} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <button type="button" onClick={() => setMade(null)}>
            Done
          </button>
        </div>
      ) : null}
      {info?.refused.length ? (
        <div className="note refused" role="status">
          <b>Refused in the last 15 minutes</b>
          <ul>
            {info.refused.slice(0, 5).map((r, i) => (
              <li key={i}>
                {new Date(r.at).toLocaleTimeString()}: {r.reason}
                {admin && r.ip ? <span className="muted"> · from {r.ip}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <form className="row editform" onSubmit={(e) => void create(e)}>
        <input placeholder="what it is for (Claude Desktop on my Mac)" style={{ minWidth: 300 }} value={name} onChange={(e) => setName(e.target.value)} />
        <select value={days} onChange={(e) => setDays(Number(e.target.value))} data-tip="A token stops working after this long.">
          <option value={30}>30 days</option>
          <option value={90}>90 days</option>
          <option value={365}>1 year</option>
        </select>
        <button className="primary" type="submit" disabled={!name.trim()}>
          Create token
        </button>
      </form>
      {admin ? (
        <label className="row" style={{ marginTop: 8 }}>
          <input type="checkbox" checked={everyone} onChange={(e) => setEveryone(e.target.checked)} />
          Show everyone's tokens
        </label>
      ) : null}
      {tokens.length ? (
        <table className="checks" style={{ marginTop: 8 }}>
          <thead>
            <tr>
              {everyone ? <th>user</th> : null}
              <th>for</th>
              <th>token</th>
              <th>expires</th>
              <th>last used</th>
              <th />
              <th />
            </tr>
          </thead>
          <tbody>
            {tokens.map((t) => (
              <tr key={t.id}>
                {everyone ? <td>{t.username}</td> : null}
                <td>{t.name}</td>
                <td className="mono">{t.prefix}…</td>
                <td>{t.expires_at.slice(0, 10)}</td>
                <td>{t.last_used_at ? new Date(t.last_used_at).toLocaleString() : "never"}</td>
                <td>
                  <span className={"pill " + (t.active ? "ok" : "advisory")}>{state(t)}</span>
                </td>
                <td>{t.revoked_at ? null : <button onClick={() => void revoke(t)}>Revoke</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

const ROLE_HELP: Record<Role, string> = {
  admin: "Settings: users, nodes, the model connection — and everything an operator does",
  operator: "builds the model and data sources (their credentials too), learns and binds, runs the agent",
  viewer: "reads everything, changes nothing",
};

// Admin: who can sign in, and as what.
function UsersPanel() {
  const me = useMe();
  const [list, setList] = useState<AppUser[]>([]);
  const [open, setOpen] = useState(false);
  const [username, setUsername] = useState("");
  const [role, setRole] = useState<Role>("operator");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const load = () => usersApi.list().then((r) => setList(r.users)).catch((e) => setErr(e.message));
  useEffect(() => {
    load();
  }, []);
  async function act(p: Promise<{ problems: string[] }>) {
    setErr(null);
    try {
      const r = await p;
      if (r.problems.length) setErr(r.problems.join("; "));
      load();
      return !r.problems.length;
    } catch (ex) {
      setErr((ex as Error).message);
      return false;
    }
  }
  async function add(e: React.FormEvent) {
    e.preventDefault();
    const ok = await act(usersApi.add({ username: username.trim(), password, role }));
    setPassword("");
    if (ok) {
      setOpen(false);
      setUsername("");
    }
  }
  return (
    <div className="panel step" style={{ maxWidth: 720 }}>
      <h2>Users</h2>
      <table className="checks">
        <thead>
          <tr>
            <th>user</th>
            <th>role</th>
            <th>last sign-in</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {list.map((u) => (
            <tr key={u.username} className={u.disabled ? "muted" : ""}>
              <td>
                <b>{u.username}</b> {u.disabled ? <span className="pill">disabled</span> : null}
                {u.username === me?.username ? <span className="muted small"> (you)</span> : null}
              </td>
              <td>
                <select
                  value={u.role}
                  title={ROLE_HELP[u.role]}
                  onChange={(e) => void act(usersApi.update(u.username, { role: e.target.value as Role }))}
                >
                  <option value="admin">admin</option>
                  <option value="operator">operator</option>
                  <option value="viewer">viewer</option>
                </select>
              </td>
              <td>{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : "never"}</td>
              <td>
                <button
                  className="small"
                  onClick={() => {
                    const pw = window.prompt(`New password for ${u.username} (12+ characters). Tell them to change it after signing in.`);
                    if (pw) void act(usersApi.update(u.username, { password: pw }));
                  }}
                >
                  Reset password
                </button>{" "}
                <button className="small" onClick={() => void act(usersApi.update(u.username, { disabled: !u.disabled }))}>
                  {u.disabled ? "Enable" : "Disable"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {open ? (
        <form className="row editform" onSubmit={(e) => void add(e)} autoComplete="off">
          <input autoFocus placeholder="username" value={username} onChange={(e) => setUsername(e.target.value)} />
          <select value={role} onChange={(e) => setRole(e.target.value as Role)} title={ROLE_HELP[role]}>
            <option value="admin">admin</option>
            <option value="operator">operator</option>
            <option value="viewer">viewer</option>
          </select>
          <input type="password" placeholder="first password (12+)" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          <button className="primary" type="submit" disabled={!username.trim() || password.length < 12}>
            Add
          </button>
          <button type="button" onClick={() => setOpen(false)}>
            Cancel
          </button>
        </form>
      ) : (
        <button style={{ marginTop: 8 }} onClick={() => setOpen(true)}>
          New user
        </button>
      )}
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

export default function Settings() {
  const me = useMe();
  if (!can(me, "admin"))
    return (
      <>
        <h1>Settings</h1>
        <MyAccountPanel />
        <TokensPanel />
      </>
    );
  return <AdminSettings />;
}

function AdminSettings() {
  const [fields, setFields] = useState<SettingField[]>([]);
  const [cfg, setCfg] = useState<AgentConfig | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [advanced, setAdvanced] = useState(false);

  const load = () =>
    settingsApi
      .agent()
      .then((r) => {
        setFields(r.fields);
        setCfg(r.config);
      })
      .catch((e) => setMsg({ ok: false, text: e.message }));
  useEffect(() => {
    void load();
  }, []);

  const current = (k: string) => edits[k] ?? fields.find((f) => f.key === k)?.value ?? "";
  const provider = current("PLENUM_LLM_PROVIDER") || "anthropic";

  async function save() {
    setBusy("saving");
    setMsg(null);
    try {
      const r = await settingsApi.save(edits);
      setFields(r.fields);
      setCfg(r.config);
      setEdits({});
      setMsg({ ok: r.config.configured, text: r.config.configured ? "Saved." : `Saved; still missing: ${r.config.reason}` });
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function test() {
    setBusy("testing");
    setMsg(null);
    try {
      const r = await settingsApi.test();
      setMsg(r.ok ? { ok: true, text: `Connected to ${r.model}. It said: "${r.reply}"` } : { ok: false, text: r.error ?? "failed" });
    } finally {
      setBusy(null);
    }
  }

  // what the server says is missing, in the words of the form below
  const stillNeeded = (reason: string) =>
    reason === "set PLENUM_LLM_MODEL"
      ? "Choose a model under Model connection, below."
      : reason === "set ANTHROPIC_API_KEY"
        ? "Add the API key under Model connection, below."
        : reason.startsWith("set AWS_")
          ? "Add the AWS access key and secret under Model connection, below."
          : reason;
  return (
    <>
      <h1>Settings</h1>
      {cfg ? (
        <p>
          <span className={"pill " + (cfg.configured ? "ok" : "blocking")}>
            {cfg.configured ? "agent configured" : "agent not configured"}
          </span>{" "}
          {!cfg.configured ? <span className="muted">{stillNeeded(cfg.reason)}</span> : null}
        </p>
      ) : null}
      <MyAccountPanel />
      <TokensPanel />
      <OwnerPanel />
      <UsersPanel />
      <NodesPanel />
      <McpPanel />
      <PublishStorePanel />
      <SamplingPanel />
      <QualityRulesPanel />
      <QualityChecksPanel />
      <div className="panel step" style={{ maxWidth: 720 }}>
        <h2>Model connection</h2>
        <div className="settings">
          {fields
            .filter((f) => !LABELS[f.key]?.providers || LABELS[f.key].providers!.includes(provider))
            .filter((f) => f.key !== "AWS_SESSION_TOKEN" || advanced || f.length > 0)
            .map((f) => {
              const meta = LABELS[f.key] ?? { label: f.key, help: "" };
              const locked = f.source === "server";
              return (
                <label key={f.key} className="field" data-tip={meta.help || undefined}>
                  <span>
                    {meta.label}
                    {locked ? <em> · set by the server</em> : f.source === "app" ? <em> · saved</em> : null}
                  </span>
                  {f.key === "PLENUM_LLM_PROVIDER" ? (
                    <select value={current(f.key) || "anthropic"} disabled={locked} onChange={(e) => setEdits({ ...edits, [f.key]: e.target.value })}>
                      <option value="anthropic">anthropic</option>
                      <option value="bedrock">bedrock</option>
                    </select>
                  ) : f.secret ? (
                    <input
                      type="password"
                      autoComplete="off"
                      disabled={locked}
                      placeholder={f.length ? `set (${f.length} characters) — type to replace` : "not set"}
                      value={edits[f.key] ?? ""}
                      onChange={(e) => setEdits({ ...edits, [f.key]: e.target.value })}
                    />
                  ) : (
                    <input disabled={locked} value={current(f.key)} onChange={(e) => setEdits({ ...edits, [f.key]: e.target.value })} />
                  )}
                </label>
              );
            })}
        </div>
        {provider === "bedrock" && !advanced ? (
          <button style={{ marginTop: 10 }} onClick={() => setAdvanced(true)}>
            advanced: temporary credentials (session token)
          </button>
        ) : null}
        <div className="row" style={{ marginTop: 14 }}>
          <button className="primary" disabled={!!busy || Object.keys(edits).length === 0} onClick={save}>
            {busy === "saving" ? "…" : "Save"}
          </button>
          <button disabled={!!busy || !cfg?.configured} onClick={test}>
            {busy === "testing" ? "Testing…" : "Test connection"}
          </button>
          {msg ? <span className={msg.ok ? "pill ok" : "err"}>{msg.text}</span> : null}
        </div>
      </div>
    </>
  );
}
