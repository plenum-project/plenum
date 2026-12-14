import { useCallback, useEffect, useState } from "react";
import { can, useMe } from "./auth";
import { credentialsApi, haystackApi, syncApi, type HaystackCheck, type HaystackSource, type HaystackSourceBody } from "./api";
import { Empty, Loading } from "./States";
import { BoundPoints } from "./SyncSources";

// Haystack sources (0.34.0; docs/data-integration.md, Haystack sources). A
// server that already keeps history and answers the open Haystack protocol:
// a building controller with a Haystack service, or another historian.
// Plenum's reader (a part of Plenum itself) signs in to it and reads the
// stored history of the points a person bound, one small request at a time.
// It never subscribes to live values and never writes to the server.
// Here an admin says where the server is and how hard it may be asked;
// everyone sees whether the reader is signed in and how its last round went.
// The points are bound on Data integration, where the source opens as a
// tree, exactly as a sync source does.

const n = (v: number) => v.toLocaleString();
function ago(ts: string | null): string {
  if (!ts) return "never";
  const s = (Date.now() - new Date(ts).getTime()) / 1000;
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}
function span(s: number): string {
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}
const PILL: Record<HaystackSource["status"], [string, string, string]> = {
  connected: ["ok", "signed in", "the reader is signed in to the server"],
  "not connected": ["blocking", "not signed in", "the reader cannot sign in to the server; it tries again every minute"],
  "no reader": ["blocking", "no reader", "Plenum has not read for two minutes. It starts reading by itself when it starts: restart Plenum on its host"],
  off: ["status", "off", "switched off: Plenum does not read this server"],
};
const SIGN_INS: [HaystackSource["sign_in"], string, string][] = [
  ["auto", "Ask the server", "Plenum asks the server how it signs in. Right for nearly every server"],
  ["haystack", "Haystack's own", "the protocol's own sign-in: the password is proven, never sent"],
  ["station", "Controller's web sign-in", "a Haystack service inside a building controller, which signs in through the controller's own sign-in page. The password is proven, never sent"],
  ["basic", "Name and password with every call", "the password is sent with every request: only over https, and only if the server offers nothing else"],
];

type Form = {
  code: string; // "" when editing
  label: string;
  uri: string;
  credential: string;
  sign_in: HaystackSource["sign_in"];
  ca_file: string;
  learn_filter: string;
  group_tag: string;
  every_min: string;
  pause_ms: string;
  enabled: boolean;
};
const blank: Form = {
  code: "",
  label: "",
  uri: "",
  credential: "",
  sign_in: "auto",
  ca_file: "",
  learn_filter: "point and his",
  group_tag: "siteRef",
  every_min: "15",
  pause_ms: "250",
  enabled: true,
};
const editOf = (s: HaystackSource): Form => ({
  code: "",
  label: s.label,
  uri: s.uri,
  credential: s.credential ?? "",
  sign_in: s.sign_in,
  ca_file: s.ca_file ?? "",
  learn_filter: s.learn_filter,
  group_tag: s.group_tag,
  every_min: String(Math.round(s.every_s / 60)),
  pause_ms: String(s.pause_ms),
  enabled: s.enabled,
});

function SourceForm({
  editing,
  start,
  logins,
  onSaved,
  onClose,
}: {
  editing: HaystackSource | null; // null: adding
  start: Form;
  logins: string[];
  onSaved: () => void;
  onClose: () => void;
}) {
  const [f, setF] = useState<Form>(start);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (p: Partial<Form>) => setF((x) => ({ ...x, ...p }));
  const https = f.uri.trim().toLowerCase().startsWith("https://");

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    setBusy(true);
    const body: HaystackSourceBody = {
      label: f.label.trim() || null,
      credential: f.credential,
      sign_in: f.sign_in,
      ca_file: f.ca_file.trim(),
      learn_filter: f.learn_filter.trim() || "point and his",
      group_tag: f.group_tag.trim() || "siteRef",
      every_s: Math.round(Number(f.every_min || "15") * 60),
      pause_ms: Math.round(Number(f.pause_ms || "250")),
    };
    try {
      const r = editing
        ? await haystackApi.set(editing.code, { ...body, uri: f.uri.trim(), enabled: f.enabled }, true)
        : await haystackApi.add(f.code.trim().toLowerCase(), f.uri.trim(), body, true);
      if (r.problems.length) return setErr(r.problems.join("; "));
      onSaved();
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const row = (label: string, tip: string, field: React.ReactNode) => (
    <div style={{ display: "grid", gridTemplateColumns: "120px minmax(0, 1fr)", gap: 10, alignItems: "start", marginTop: 8 }}>
      <span className="muted" data-tip={tip || undefined} style={{ paddingTop: 6 }}>
        {label}
      </span>
      <div style={{ minWidth: 0 }}>{field}</div>
    </div>
  );
  return (
    <div className="modal-back">
      <form className="modal" style={{ maxWidth: 720, width: "100%" }} onSubmit={(e) => void save(e)}>
        <h3>{editing ? `${editing.label}` : "Add a Haystack source"}</h3>
        {err ? <div className="err">{err}</div> : null}
        <div>
          {editing
            ? null
            : row(
                "Short name",
                "lowercase letters, digits and dashes. It starts the paths of the source's points and cannot be changed",
                <input autoFocus placeholder="e.g. plant" value={f.code} onChange={(e) => set({ code: e.target.value })} />,
              )}
          {row("Name", "what people call it", <input value={f.label} onChange={(e) => set({ label: e.target.value })} style={{ width: "100%" }} />)}
          {row(
            "Address",
            "where the server's Haystack service is: the address its other Haystack clients use, ending before the operation's name",
            <span className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              <input placeholder="https://10.0.0.5/haystack" value={f.uri} onChange={(e) => set({ uri: e.target.value })} style={{ flex: 1, minWidth: 260 }} />
              {f.uri.trim() && !https ? (
                <span className="pill blocking" data-tip="without https the sign-in and every answer cross the network in the clear">
                  not encrypted
                </span>
              ) : null}
            </span>,
          )}
          {https
            ? row(
                "Certificate",
                "for a server with a private (self-signed) certificate: the file of the authority that signed it, on the Plenum host. Leave it empty for a certificate the host already trusts",
                <input placeholder="certificate authority file, for a private certificate" value={f.ca_file} onChange={(e) => set({ ca_file: e.target.value })} style={{ width: "100%" }} />,
              )
            : null}
          {row(
            "Login",
            "a server login from Credentials on the left. Give Plenum a user of its own on the server, one that may only read",
            <select value={f.credential} onChange={(e) => set({ credential: e.target.value })}>
              <option value="">none (the server asks for no login)</option>
              {[...new Set([...logins, ...(f.credential ? [f.credential] : [])])].map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>,
          )}
          {row(
            "Sign-in",
            "how the server signs a caller in",
            <select value={f.sign_in} onChange={(e) => set({ sign_in: e.target.value as Form["sign_in"] })} data-tip={SIGN_INS.find((s) => s[0] === f.sign_in)?.[2]}>
              {SIGN_INS.map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>,
          )}
          {row(
            "Points to list",
            "a Haystack filter: which of the server's records Learn lists. 'point and his' is every point that keeps history. On a large server, narrow it, for example: point and his and siteRef->dis == \"East Wing\"",
            <input className="mono" value={f.learn_filter} onChange={(e) => set({ learn_filter: e.target.value })} style={{ width: "100%" }} />,
          )}
          {row(
            "Group by",
            "where a point is. Leave it: Plenum uses the site, building and floor a point is tagged with, or the folders the server keeps it in. For a server that names its places with other tags, give the tags, outermost first, separated by commas",
            <input className="mono" value={f.group_tag} onChange={(e) => set({ group_tag: e.target.value })} style={{ width: 320 }} />,
          )}
          {row(
            "Pace",
            "how gently the server is read. Plenum asks one point at a time, a day of history at most a request, and waits longer by itself when the server answers slowly",
            <span className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <span>new history every</span>
              <input value={f.every_min} onChange={(e) => set({ every_min: e.target.value })} style={{ width: 60 }} data-tip="minutes between two rounds over the bound points. 15 suits history kept every 15 minutes" />
              <span>min, pausing</span>
              <input value={f.pause_ms} onChange={(e) => set({ pause_ms: e.target.value })} style={{ width: 70 }} data-tip="milliseconds between two requests. Raise it to go easier on a small controller" />
              <span>ms between requests</span>
            </span>,
          )}
          {editing
            ? row(
                "",
                "",
                <label data-tip="off: Plenum stops reading this server">
                  <input type="checkbox" checked={f.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> on
                </label>,
              )
            : null}
        </div>
        <div className="row" style={{ marginTop: 14, gap: 6 }}>
          <button
            className="primary"
            type="submit"
            disabled={busy || !f.uri.trim() || (!editing && !/^[a-z0-9][a-z0-9-]*$/.test(f.code.trim().toLowerCase()))}
          >
            {editing ? "Save" : "Add"}
          </button>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
}

function CheckResult({ source, got, onClose }: { source: HaystackSource; got: HaystackCheck | "busy" | string; onClose: () => void }) {
  return (
    <div className="modal-back">
      <div className="modal" style={{ maxWidth: 640, width: "100%" }}>
        <h3>Test {source.label}</h3>
        {got === "busy" ? (
          <Loading />
        ) : typeof got === "string" ? (
          <div className="err">{got}</div>
        ) : got.problems.length ? (
          <div className="err">{got.problems.join("; ")}</div>
        ) : (
          <div>
            <p style={{ marginTop: 0 }}>
              <span className="pill ok">signed in</span>{" "}
              <span className="muted">
                {got.signed_in_as === "none" ? "with no login" : `the ${got.signed_in_as} way`} · {[got.server.productName, got.server.productVersion].filter(Boolean).join(" ")}
                {got.server.moduleName ? ` · ${got.server.moduleName} ${got.server.moduleVersion ?? ""}` : ""}
              </span>
            </p>
            {got.points.length ? (
              <table className="checks thin" style={{ width: "100%" }}>
                <thead>
                  <tr>
                    <th>a few of its points</th>
                    <th>kind</th>
                    <th>unit</th>
                    <th>group</th>
                    <th>equipment</th>
                  </tr>
                </thead>
                <tbody>
                  {got.points.map((p) => (
                    <tr key={p.id}>
                      <td>{p.name}</td>
                      <td>{p.kind}</td>
                      <td>{p.unit ?? ""}</td>
                      <td>{p.group}</td>
                      <td>{String(p.attributes.equip ?? "")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="muted">No record matches the filter "{source.learn_filter}".</p>
            )}
            {got.history ? (
              <p>
                History of {got.history.point}, last day: <b>{n(got.history.samples)}</b> samples
                {got.history.last ? <span className="muted"> · newest {ago(got.history.last)}</span> : null}
              </p>
            ) : null}
            <p className="muted small">Five requests were made. Nothing was written, here or on the server.</p>
          </div>
        )}
        <div className="row" style={{ marginTop: 14 }}>
          <button onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}

export function HaystackSourcesTool({ onDone }: { onDone: () => void }) {
  const me = useMe();
  const admin = can(me, "admin");
  const [list, setList] = useState<HaystackSource[] | null>(null);
  const [logins, setLogins] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [form, setForm] = useState<{ editing: HaystackSource | null; start: Form } | null>(null);
  const [pointsOf, setPointsOf] = useState<string | null>(null);
  const [check, setCheck] = useState<{ source: HaystackSource; got: HaystackCheck | "busy" | string } | null>(null);

  const load = useCallback(() => {
    haystackApi
      .sources()
      .then((r) => setList(r.sources))
      .catch((e) => setErr((e as Error).message));
  }, []);
  const busy = !!list?.some((s) => s.learn_asked_at || s.learning || s.behind);
  useEffect(() => {
    load();
    const t = window.setInterval(load, busy ? 3000 : 10000);
    return () => window.clearInterval(t);
  }, [load, busy]);
  useEffect(() => {
    if (!form) return;
    credentialsApi
      .list("haystack")
      .then((r) => setLogins(r.credentials.map((c) => c.name)))
      .catch(() => setLogins([]));
  }, [form]);

  async function learn(s: HaystackSource) {
    setErr(null);
    try {
      const r = await syncApi.learn(s.code, true);
      if (r.problems.length) setErr(r.problems.join("; "));
      load();
    } catch (x) {
      setErr((x as Error).message);
    }
  }
  function test(s: HaystackSource) {
    setCheck({ source: s, got: "busy" });
    haystackApi
      .check(s.code)
      .then((got) => setCheck({ source: s, got }))
      .catch((x) => setCheck({ source: s, got: (x as Error).message }));
  }

  return (
    <div style={{ overflow: "auto", minHeight: 0 }}>
      <div className="panel" style={{ padding: "12px 16px" }}>
        <h2 style={{ marginTop: 0 }}>Haystack sources</h2>
        <p className="muted" style={{ marginTop: 0 }}>
          Servers that already keep history and answer the open Haystack protocol, such as a building controller with a Haystack
          service. Plenum signs in and reads the stored history of the points you bind, one small request at a time. It never
          subscribes to live values and never writes to the server.
        </p>
        {err ? <div className="err">{err}</div> : null}
        {list === null ? (
          <Loading />
        ) : list.length === 0 ? (
          <Empty>No Haystack source yet. {admin ? "Add the server's login under Credentials first, then add the source below." : "An admin adds one."}</Empty>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="checks thin" style={{ marginTop: 8, width: "100%" }}>
              <thead>
                <tr>
                  <th>source</th>
                  <th data-tip="where the server is, the login Plenum uses there, and what the server says it is">server</th>
                  <th data-tip="whether Plenum's reader is signed in to the server">status</th>
                  <th data-tip="the points its last Learn listed, in how many groups, and how many of them a person has bound. Learn reads the server's point list once, when you press it">points</th>
                  <th data-tip="the last round over the bound points: how many were read and how long it took. Behind: points still catching up on older history, a day a request">last round</th>
                  <th data-tip="samples taken since it was added. Not taken: older than Plenum keeps, or ahead of Plenum's clock">samples</th>
                </tr>
              </thead>
              <tbody>
                {list.map((s) => (
                  <tr key={s.code} className={(pointsOf === s.code ? "sel " : "") + (s.enabled ? "" : "off")}>
                    <td>
                      {s.label} <span className="muted mono">{s.code}</span>
                      {admin ? (
                        <div className="row" style={{ marginTop: 2, gap: 4 }}>
                          <button className="small" onClick={() => setForm({ editing: s, start: editOf(s) })}>
                            Edit…
                          </button>
                          <button className="small" data-tip="sign in and read a little: three points and a day of one point's history. Writes nothing" onClick={() => test(s)}>
                            Test
                          </button>
                        </div>
                      ) : null}
                    </td>
                    <td>
                      <span className="mono" style={{ wordBreak: "break-all" }}>
                        {s.uri}
                      </span>{" "}
                      {s.uri.toLowerCase().startsWith("https://") ? null : (
                        <span className="pill status" data-tip="the sign-in and every answer cross the network in the clear">
                          not encrypted
                        </span>
                      )}
                      <div className="small muted">login {s.credential ?? "none"}</div>
                      {s.server ? <div className="small muted">{s.server}</div> : null}
                    </td>
                    <td>
                      <span className={"pill " + PILL[s.status][0]} data-tip={PILL[s.status][2]}>
                        {PILL[s.status][1]}
                      </span>
                      {s.status === "not connected" && s.last_error ? <div className="small muted">{s.last_error}</div> : null}
                      {s.status === "connected" && s.since ? <div className="small muted">since {ago(s.since)}</div> : null}
                    </td>
                    <td>
                      {n(s.bound_points)} bound of {n(s.points)}
                      <span className="muted">
                        {" "}
                        · {n(s.groups)} {s.groups === 1 ? "group" : "groups"}
                      </span>
                      <div className="row" style={{ gap: 4, marginTop: 2 }}>
                        {admin ? (
                          <button
                            className="small"
                            disabled={!!s.learn_asked_at || s.learning || !s.enabled}
                            data-tip={`read the server's point list once: every record that matches "${s.learn_filter}". Nothing reaches the model by this`}
                            onClick={() => void learn(s)}
                          >
                            {s.learn_asked_at || s.learning ? "Learning…" : "Learn"}
                          </button>
                        ) : null}
                        <button className="small" data-tip="its points that are in the model" onClick={() => setPointsOf(pointsOf === s.code ? null : s.code)}>
                          Points
                        </button>
                      </div>
                      <div className="small muted">{s.learned_at ? `learned ${ago(s.learned_at)}` : "not learned yet"}</div>
                      {s.learn_error ? <div className="small">{s.learn_error}</div> : null}
                    </td>
                    <td>
                      {s.cycle_at ? (
                        <>
                          {n(s.cycle_points ?? 0)} points in {span(s.cycle_s ?? 0)}
                          <span className="muted small"> · {ago(s.cycle_at)}</span>
                        </>
                      ) : (
                        <span className="muted">none yet</span>
                      )}
                      {s.behind ? (
                        <div className="small">
                          <span className="pill status" data-tip="points still catching up on older history, a day a request. Rounds follow one another until none is behind">
                            {n(s.behind)} catching up
                          </span>
                        </div>
                      ) : null}
                      <div className="small muted" data-tip="the pause grows by itself when the server answers slowly, and comes back down">
                        every {span(s.every_s)} · pause {n(s.pause_in_use_ms ?? s.pause_ms)} ms
                        {s.failed ? ` · ${n(s.failed)} of ${n(s.requests)} requests not answered` : ""}
                      </div>
                    </td>
                    <td>
                      {n(s.samples)} taken
                      {s.refused ? (
                        <span className="muted" data-tip={s.last_refusal ? `the last not taken: ${s.last_refusal}` : undefined}>
                          {" "}
                          · {n(s.refused)} not taken
                        </span>
                      ) : null}
                      {s.last_sample_at ? <div className="small muted">last {ago(s.last_sample_at)}</div> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {admin && list !== null ? (
          <div className="row" style={{ marginTop: 12 }}>
            <button className="primary" onClick={() => setForm({ editing: null, start: blank })}>
              Add a Haystack source…
            </button>
          </div>
        ) : null}
        <p className="muted small" style={{ marginTop: 10 }}>
          Plenum reads by itself, with nothing to install or start, here or on the server. Press Learn to list the server's points;
          on Data integration the source then opens as a tree of its groups, equipment and points. Only a bound point is read: its
          history arrives a round behind, stamped with the server's own times, and a point bound today first catches up on the days
          Plenum keeps.
        </p>
        {form ? (
          <SourceForm
            editing={form.editing}
            start={form.start}
            logins={logins}
            onClose={() => setForm(null)}
            onSaved={() => {
              setForm(null);
              load();
              onDone();
            }}
          />
        ) : null}
        {check ? <CheckResult source={check.source} got={check.got} onClose={() => setCheck(null)} /> : null}
      </div>
      {list?.filter((s) => s.code === pointsOf).map((s) => <BoundPoints key={s.code} source={s} onClose={() => setPointsOf(null)} />)}
    </div>
  );
}
