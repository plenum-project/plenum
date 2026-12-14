import { useEffect, useMemo, useRef, useState } from "react";
import { useRowSplit } from "../Split";
import { Link } from "react-router-dom";
import CredentialsTool, { usesCredentials } from "./Credentials";
import ModbusPoints from "./ModbusPoints";
import UnitPicker from "../UnitPicker";
import {
  CHANGED,
  api,
  credentialsApi,
  notifyChanged,
  qualityApi,
  syncApi,
  type Health,
  type AcqNode,
  type Connection,
  type LearnedPoint,
  type ModbusTemplate,
  type TuningProfile,
} from "../api";
import { Empty, Loading } from "../States";
import { HealthMark } from "./DataQuality";
import { SyncSourcesTool } from "../SyncSources";
import { MqttBrokerTool } from "../MqttBroker";
import { MqttSourcesTool } from "../MqttSources";
import { HaystackSourcesTool } from "../HaystackSources";

// Data sources (decisions 2026-11-07): the source kinds across the top, that
// kind's tools down the left, one thin row per device in the middle — built
// for thousands. Double-click a row for everything about it, editable.
// Tuning is a named profile per kind that devices point at.

// 0.30.0: a fifth kind, Sync sources. Its "devices" are the groups of points
// a source sent; nothing is pinged, learned or added by hand, and the Add tool
// is the list of sources with their tokens.
// 0.31.0: a sixth, MQTT. A broker Plenum listens to. It is held as a sync
// source is (its groups are connections of kind "sync"), so it shares that
// kind's screens; what tells the two apart is whose source a group is.
// 0.34.0: a seventh, Haystack. A server Plenum signs in to and reads stored
// history from. Held as a sync source too, and told apart the same way.
type Kind = "bacnet" | "modbus" | "distech-rest" | "sync" | "mqtt" | "haystack";
const KINDS: { kind: Kind; label: string; address: string; hint: string; ready: boolean }[] = [
  {
    kind: "bacnet",
    label: "BACnet",
    address: "address — bacnet://host/deviceID, add ?dnet=&dadr= for a device behind a router",
    hint: "bacnet://10.0.0.11/202201  or  bacnet://10.0.0.41/201101?dnet=1010&dadr=04",
    ready: true,
  },
  {
    kind: "modbus",
    label: "Modbus",
    address: "address — modbus://host:port/unit (the device, or its gateway and the device's unit id)",
    hint: "modbus://10.0.0.20:502/1",
    ready: true,
  },
  { kind: "distech-rest", label: "Distech REST", address: "controller URL (REST API v1 or v2, detected)", hint: "https://10.0.0.30", ready: true },
  { kind: "sync", label: "Sync sources", address: "", hint: "", ready: true },
  { kind: "mqtt", label: "MQTT", address: "", hint: "", ready: true },
  { kind: "haystack", label: "Haystack", address: "", hint: "", ready: true },
];

type Tool = "devices" | "add" | "tuning" | "discovery" | "credentials" | "templates" | "broker";

function ago(ts: string | null): string {
  if (!ts) return "never";
  const s = Math.max(0, (Date.now() - new Date(ts).getTime()) / 1000);
  if (s < 90) return `${Math.round(s)}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  if (s < 172800) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

function topicSegment(s: string) {
  return s.trim().replace(/[^A-Za-z0-9_.\-]+/g, "_").replace(/^_+|_+$/g, "");
}

// A device's status: unknown until Plenum has asked it something (a ping or a
// learn) or samples arrive; then ok or fail, kept current by polling. Hover
// for why and since when.
// The pill is a dot and a word, so the status never rests on colour alone; a
// failure's reason is said beside it, where the eye already is.
const STATUS_PILL: Record<Connection["status"], string> = { ok: "ok", fail: "blocking", unknown: "status", disabled: "status" };
function StatusPill({ c, busy }: { c: Connection; busy?: boolean }) {
  if (busy) return <Loading inline label="Checking" />;
  const when = c.status_at ? ` · ${new Date(c.status_at).toLocaleString()}` : "";
  return (
    <>
      <span className={"pill " + STATUS_PILL[c.status]} title={(c.status_detail ?? "") + when}>
        {c.status}
      </span>
      {c.status === "fail" && c.status_detail ? <span className="status-detail">{c.status_detail}</span> : null}
    </>
  );
}

// --- tuning -------------------------------------------------------------------

function TuningTool({ kind, profiles, onDone }: { kind: Kind; profiles: TuningProfile[]; onDone: () => void }) {
  const [name, setName] = useState("");
  const [interval, setInterval] = useState("60");
  const [cov, setCov] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [edit, setEdit] = useState<{ name: string; interval: string; cov: boolean }>({ name: "", interval: "", cov: false });

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    const r = await api.addTuning({ kind, name: name.trim(), interval_s: Number(interval), use_cov: cov });
    if (r.problems.length) return setErr(r.problems.join("; "));
    setName("");
    onDone();
  }
  async function save(id: string) {
    setErr(null);
    const r = await api.setTuning(id, { name: edit.name.trim(), interval_s: Number(edit.interval), use_cov: edit.cov });
    if (r.problems.length) return setErr(r.problems.join("; "));
    setEditing(null);
    onDone();
  }
  async function remove(id: string) {
    setErr(null);
    const r = await api.removeTuning(id);
    if (r.problems.length) return setErr(r.problems.join("; "));
    onDone();
  }
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>Tuning</h2>
      <p className="muted" style={{ marginTop: 0 }}>
        Named polling profiles for {KINDS.find((k) => k.kind === kind)?.label}. Each device points at one; change
        the profile and every device on it follows. Assign from the device list (select rows → Set tuning).
      </p>
      <table className="checks">
        <thead>
          <tr>
            <th>profile</th>
            <th>poll every</th>
            {kind === "bacnet" ? <th>COV</th> : null}
            <th>devices</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {profiles.map((t) =>
            editing === t.id ? (
              <tr key={t.id}>
                <td>
                  <input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
                </td>
                <td>
                  <input type="number" min={1} style={{ width: 70 }} value={edit.interval} onChange={(e) => setEdit({ ...edit, interval: e.target.value })} /> s
                </td>
                {kind === "bacnet" ? (
                  <td>
                    <input type="checkbox" checked={edit.cov} onChange={(e) => setEdit({ ...edit, cov: e.target.checked })} />
                  </td>
                ) : null}
                <td>{t.connections}</td>
                <td className="row" style={{ gap: 4 }}>
                  <button className="primary" onClick={() => void save(t.id)}>
                    Save
                  </button>
                  <button onClick={() => setEditing(null)}>Cancel</button>
                </td>
              </tr>
            ) : (
              <tr key={t.id}>
                <td>
                  <b>{t.name}</b>
                </td>
                <td>{t.interval_s} s</td>
                {kind === "bacnet" ? <td>{t.use_cov ? "yes" : ""}</td> : null}
                <td>{t.connections}</td>
                <td className="row" style={{ gap: 4 }}>
                  <button
                    onClick={() => {
                      setEditing(t.id);
                      setEdit({ name: t.name, interval: String(t.interval_s), cov: t.use_cov });
                    }}
                  >
                    Edit
                  </button>
                  <button disabled={t.connections > 0} title={t.connections ? "devices use it" : ""} onClick={() => void remove(t.id)}>
                    Remove
                  </button>
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>
      <form className="row editform" onSubmit={(e) => void add(e)}>
        <span>New profile</span>
        <input placeholder="name, e.g. 30 s" value={name} onChange={(e) => setName(e.target.value)} />
        <label className="field">
          <span>poll every (s)</span>
          <input type="number" min={1} style={{ width: 70 }} value={interval} onChange={(e) => setInterval(e.target.value)} />
        </label>
        {kind === "bacnet" ? (
          <label className="field">
            <span>COV</span>
            <input type="checkbox" checked={cov} onChange={(e) => setCov(e.target.checked)} />
          </label>
        ) : null}
        <button className="primary" type="submit" disabled={!name.trim() || !(Number(interval) > 0)}>
          Add
        </button>
        {err ? <span className="err-inline">{err}</span> : null}
      </form>
    </div>
  );
}

// --- add a device -------------------------------------------------------------

// A login a controller uses, by name, from its data source's credentials (the
// Credentials tool on the left). The secret is never here; the node fetches it.
function CredentialPicker({ kind, value, onChange }: { kind: Kind; value: string; onChange: (v: string) => void }) {
  const [names, setNames] = useState<string[] | null>(null);
  useEffect(() => {
    credentialsApi
      .list(kind)
      .then((r) => setNames(r.credentials.map((c) => c.name)))
      .catch(() => setNames([]));
  }, [kind]);
  return (
    <label className="field">
      <span>credential — the login this controller uses</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">none yet</option>
        {(names ?? []).map((n) => (
          <option key={n} value={n}>
            {n}
          </option>
        ))}
      </select>
      {names && names.length === 0 ? (
        <small className="muted">
          No logins stored yet. Add one under Credentials, on the left.
        </small>
      ) : null}
    </label>
  );
}

function AddTool({
  kind,
  nodes,
  profiles,
  onDone,
}: {
  kind: Kind;
  nodes: AcqNode[];
  profiles: TuningProfile[];
  onDone: () => void;
}) {
  const spec = KINDS.find((k) => k.kind === kind)!;
  const [node, setNode] = useState(nodes[0]?.code ?? "");
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [instance, setInstance] = useState("");
  const [mbPort, setMbPort] = useState("502");
  const [mbUnit, setMbUnit] = useState("1");
  const [group, setGroup] = useState("");
  const [tuning, setTuning] = useState(profiles[0]?.name ?? "");
  const [credential, setCredential] = useState("");
  const [prefix, setPrefix] = useState(() => localStorage.getItem("draft.devprefix") ?? "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [made, setMade] = useState<string | null>(null);
  useEffect(() => {
    if (!node && nodes[0]) setNode(nodes[0].code);
  }, [nodes, node]);
  useEffect(() => {
    if (!tuning && profiles[0]) setTuning(profiles[0].name);
  }, [profiles, tuning]);
  const path = prefix.trim() ? `${prefix.trim().replace(/\/+$/, "")}/${topicSegment(name) || "…"}` : "";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    setMade(null);
    try {
      localStorage.setItem("draft.devprefix", prefix.trim());
      const r = await api.addConnection({
        node,
        kind,
        label: name.trim(),
        address: kind === "modbus" ? `modbus://${address.trim()}:${mbPort.trim() || "502"}/${mbUnit.trim() || "1"}` : address.trim(),
        device_path: path,
        device_instance: kind !== "bacnet" && kind !== "modbus" && instance ? Number(instance) : null,
        group: group.trim() || null,
        tuning: tuning || null,
      });
      if (r.problems.length) return setErr(r.problems.join("; "));
      if (kind === "distech-rest" && credential && r.id) {
        const c = await api.setConnection(r.id, { credential });
        if (c.problems.length) return setErr(c.problems.join("; "));
      }
      setMade(name.trim());
      setName("");
      setAddress("");
      setInstance("");
      notifyChanged();
      onDone();
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(false);
    }
  }
  if (!nodes.length)
    return (
      <div className="panel">
        <h2 style={{ marginTop: 0 }}>Add a {spec.label} device</h2>
        <p className="muted">
          Register a node first, in <Link to="/settings">Settings</Link> — the VOLTTRON instance that will poll it.
        </p>
      </div>
    );
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>Add a {spec.label} device</h2>
      <p className="muted small" style={{ marginTop: -6 }}>
        Many at once: drop a device list into the agent — Plenum's own CSV (
        <a href="/api/connections/template.csv">download the template</a>), an export from your BAS, or any
        spreadsheet with a name and address column; the agent maps it and builds on your go.
      </p>
      <form onSubmit={(e) => void submit(e)}>
        <div className="settings">
          <label className="field">
            <span>name</span>
            <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="VAV_201" />
          </label>
          {kind === "modbus" ? (
            <label className="field">
              <span>host — the device's IP, or its gateway's · port · unit id of the device</span>
              <span className="row" style={{ gap: 6 }}>
                <input className="mono" style={{ flex: 1 }} value={address} onChange={(e) => setAddress(e.target.value)} placeholder="10.0.0.20" />
                <input className="mono" style={{ width: 70 }} value={mbPort} onChange={(e) => setMbPort(e.target.value)} title="TCP port (502)" />
                <input className="mono" style={{ width: 56 }} value={mbUnit} onChange={(e) => setMbUnit(e.target.value)} title="unit (slave) id, 0–255" />
              </span>
            </label>
          ) : (
            <label className="field">
              <span>{spec.address}</span>
              <input className="mono" value={address} onChange={(e) => setAddress(e.target.value)} placeholder={spec.hint} />
            </label>
          )}
          {kind === "distech-rest" ? <CredentialPicker kind={kind} value={credential} onChange={setCredential} /> : null}
          <label className="field">
            <span>node</span>
            <select value={node} onChange={(e) => setNode(e.target.value)}>
              {nodes.map((n) => (
                <option key={n.code} value={n.code}>
                  {n.code}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>tuning</span>
            <select value={tuning} onChange={(e) => setTuning(e.target.value)}>
              {profiles.map((t) => (
                <option key={t.id} value={t.name}>
                  {t.name} · {t.interval_s} s{t.use_cov ? " · COV" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>group</span>
            <input value={group} onChange={(e) => setGroup(e.target.value)} placeholder="TerminalUnits" />
          </label>
          <label className="field">
            <span>topic prefix (campus/building) — permanent once data lands</span>
            <input value={prefix} onChange={(e) => setPrefix(e.target.value)} placeholder="campus/building" />
            <small className="muted">
              topic: <span className="mono">{path || "set a prefix"}/…</span>
            </small>
          </label>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <button className="primary" type="submit" disabled={busy || !name.trim() || !address.trim() || !path || !spec.ready}>
            Create
          </button>
          {!spec.ready ? <span className="muted">no {spec.label} driver yet — coming with its pilot</span> : null}
          {made ? <span className="pill ok">{made} added</span> : null}
          {err ? <span className="err-inline">{err}</span> : null}
        </div>
      </form>
    </div>
  );
}

// --- the device popup --------------------------------------------------------

function DevicePopup({
  c,
  profiles,
  onClose,
  onDone,
}: {
  c: Connection;
  profiles: TuningProfile[];
  onClose: () => void;
  onDone: () => void;
}) {
  const [f, setF] = useState({
    label: c.label,
    address: c.address,
    instance: c.device_instance != null ? String(c.device_instance) : "",
    group: c.group ?? "",
    tuning: c.tuning,
    vendor: c.vendor ?? "",
    model: c.model ?? "",
    credential: c.credential ?? "",
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [pinging, setPinging] = useState(false);
  async function doPing() {
    setPinging(true);
    setErr(null);
    try {
      const r = await api.ping([c.id]);
      if (r.problems.length) setErr(r.problems.join("; "));
      onDone(); // the answer is the device's status now
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setPinging(false);
    }
  }
  async function save() {
    setBusy("save");
    setErr(null);
    try {
      const r = await api.setConnection(c.id, {
        label: f.label.trim(),
        address: f.address.trim(),
        device_instance: c.kind !== "bacnet" && c.kind !== "modbus" && f.instance ? Number(f.instance) : null,
        group: f.group.trim() || null,
        tuning: f.tuning,
        vendor: f.vendor.trim() || null,
        model: f.model.trim() || null,
        ...(c.kind === "distech-rest" && f.credential !== (c.credential ?? "") ? { credential: f.credential } : {}),
      });
      if (r.problems.length) return setErr(r.problems.join("; "));
      notifyChanged();
      onDone();
      onClose();
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(null);
    }
  }
  async function act(what: "enable" | "remove") {
    if (what === "remove") {
      const bound = c.bound_points ? ` ${c.bound_points} bound point(s) stay in the model but stop sampling.` : "";
      if (!window.confirm(`Remove ${c.label} and its ${c.learned_points} learned point(s)?${bound}`)) return;
    }
    setBusy(what);
    setErr(null);
    try {
      const r = what === "remove" ? await api.removeConnection(c.id) : await api.setConnection(c.id, { enabled: !c.enabled });
      if (r.problems.length) setErr(r.problems.join("; "));
      else {
        notifyChanged();
        onDone();
        if (what === "remove") onClose();
      }
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(null);
    }
  }
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ margin: 0 }}>
            {c.label} <span className="muted">{c.kind}</span> <StatusPill c={c} busy={pinging} />
            {c.route_unknown ? <span className="pill advisory">router unknown</span> : null}
          </h2>
          <button onClick={onClose}>×</button>
        </div>
        <div className="muted small" style={{ margin: "4px 0 0" }}>
          status {c.status}
          {c.status_detail ? ` — ${c.status_detail}` : ""}
          {c.status_at ? ` · ${new Date(c.status_at).toLocaleString()}` : ""}
        </div>
        <div className="muted small" style={{ margin: "2px 0 10px" }}>
          node {c.node} · topic <span className="mono">{c.device_path}/…</span> · {c.kind === "modbus" ? "points" : "learned"} {c.learned_points} · bound{" "}
          {c.bound_points} · last sample {ago(c.last_sample_at)}
          {c.pushed_at ? " · config pushed" : ""}
          {c.equipment_id ? (
            <>
              {" "}
              · is an equipment in the <Link to="/tree">Tree</Link>
            </>
          ) : null}
        </div>
        <div className="settings">
          <label className="field">
            <span>name</span>
            <input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} />
          </label>
          <label className="field">
            <span>address</span>
            <input className="mono" value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} />
          </label>
          {c.kind === "distech-rest" ? (
            <CredentialPicker kind="distech-rest" value={f.credential} onChange={(v) => setF({ ...f, credential: v })} />
          ) : null}
          {c.kind === "bacnet" && c.route_unknown ? (
            <p className="muted small" style={{ margin: 0 }}>
              This device sits behind a BACnet router whose IP is not known. Replace <span className="mono">unknown</span> in
              the address with the router's IP; the device ID, dnet and dadr stay as they are.
            </p>
          ) : null}
          <label className="field">
            <span>tuning</span>
            <select value={f.tuning} onChange={(e) => setF({ ...f, tuning: e.target.value })}>
              {profiles.map((t) => (
                <option key={t.id} value={t.name}>
                  {t.name} · {t.interval_s} s{t.use_cov ? " · COV" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>group</span>
            <input value={f.group} onChange={(e) => setF({ ...f, group: e.target.value })} />
          </label>
          <label className="field">
            <span>vendor</span>
            <input value={f.vendor} onChange={(e) => setF({ ...f, vendor: e.target.value })} />
          </label>
          <label className="field">
            <span>model</span>
            <input value={f.model} onChange={(e) => setF({ ...f, model: e.target.value })} />
          </label>
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <button className="primary" disabled={!!busy || !f.label.trim() || !f.address.trim()} onClick={() => void save()}>
            {busy === "save" ? "…" : "Save"}
          </button>
          {c.kind !== "sync" ? (
            <button disabled={!!busy || pinging} onClick={() => void doPing()} title="does the device answer? reads nothing but its identity">
              Ping
            </button>
          ) : null}
          <button disabled={!!busy} onClick={() => void act("enable")}>
            {c.enabled ? "Disable" : "Enable"}
          </button>
          <button disabled={!!busy} onClick={() => void act("remove")} style={{ marginLeft: "auto" }} title="delete this device and its learned points">
            {busy === "remove" ? "…" : "Remove"}
          </button>
          {err ? <span className="err-inline">{err}</span> : null}
        </div>
      </div>
    </div>
  );
}

// --- Modbus templates -----------------------------------------------------------
//
// A template is one device's worked-out points, saved for the next device of
// that model (decisions 2026-11-09, 0.7.4). They are saved from a device's
// points; here they are listed, looked into, applied to devices and removed.

function TemplatesTool({ devices, onDone }: { devices: Connection[]; onDone: () => void }) {
  const [templates, setTemplates] = useState<ModbusTemplate[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ModbusTemplate | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => api.modbusTemplates().then((r) => setTemplates(r.templates)).catch((e) => setErr(e.message));
  useEffect(() => {
    void load();
  }, []);
  useEffect(() => {
    setDetail(null);
    setPicked(new Set());
    if (openId) api.modbusTemplates(openId).then((r) => setDetail(r.templates[0] ?? null)).catch(() => {});
  }, [openId]);
  async function apply(t: ModbusTemplate) {
    setErr(null);
    setMsg(null);
    const r = await api.applyModbusTemplate(t.id, [...picked]);
    if (r.problems.length) return setErr(r.problems.join("; "));
    setMsg(
      r.devices
        .map((d) => `${d.connection}: ${d.problem ?? `${d.created} added${d.skipped.length ? `, ${d.skipped.length} already there` : ""}`}`)
        .join(" · ") + " — open each device's Points and check what they read.",
    );
    setPicked(new Set());
    notifyChanged();
    onDone();
  }
  async function remove(t: ModbusTemplate) {
    if (!window.confirm(`Delete the template ${t.name}? Devices it was applied to keep their points.`)) return;
    const r = await api.removeModbusTemplate(t.id);
    if (r.problems.length) return setErr(r.problems.join("; "));
    setOpenId(null);
    void load();
  }
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>Templates</h2>
      <p className="muted" style={{ marginTop: 0 }}>
        A template is one device's points, saved for the next device of the same model. Save one from a device's
        Points (Save as template…); apply it here to several devices at once, or from a device's Points.
      </p>
      {err ? <div className="err">{err}</div> : null}
      {msg ? <p className="muted">{msg}</p> : null}
      {templates.length === 0 ? (
        <Empty>No templates yet. Build a device's points, then use Save as template.</Empty>
      ) : (
        <table className="checks">
          <thead>
            <tr>
              <th>template</th>
              <th>model</th>
              <th>points</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {templates.map((t) => (
              <tr key={t.id} className={openId === t.id ? "sel" : ""}>
                <td>
                  <b>{t.name}</b>
                </td>
                <td className="muted">{[t.vendor, t.model].filter(Boolean).join(" ")}</td>
                <td>{t.point_count}</td>
                <td className="row" style={{ gap: 4 }}>
                  <button onClick={() => setOpenId(openId === t.id ? null : t.id)}>{openId === t.id ? "Close" : "Open"}</button>
                  <button onClick={() => void remove(t)}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {detail ? (
        <div style={{ marginTop: 12 }}>
          <b>{detail.name}</b>
          <table className="checks thin" style={{ marginTop: 4 }}>
            <thead>
              <tr>
                <th>point</th>
                <th>table</th>
                <th>wire address</th>
                <th>data type</th>
                <th>byte order</th>
                <th>scale</th>
                <th>unit</th>
              </tr>
            </thead>
            <tbody>
              {detail.points.map((p) => (
                <tr key={p.name}>
                  <td>{p.name}</td>
                  <td className="muted">{p.table.replace("_", " ")}</td>
                  <td className="mono">{p.address}</td>
                  <td>{p.data_type}</td>
                  <td className="muted">
                    {p.data_type === "bool" ? "" : p.byte_order}
                    {p.word_swap ? " · words swapped" : ""}
                  </td>
                  <td className="mono">{p.scale === 1 ? "" : p.scale}</td>
                  <td>{p.unit ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div style={{ marginTop: 10 }}>
            <b>Apply to</b>
            {devices.length === 0 ? (
              <span className="muted"> — no Modbus devices yet</span>
            ) : (
              <div className="row" style={{ flexWrap: "wrap", gap: "4px 14px", marginTop: 4 }}>
                {devices.map((d) => (
                  <label key={d.id} className="row" style={{ gap: 4 }}>
                    <input
                      type="checkbox"
                      checked={picked.has(d.id)}
                      onChange={(e) => {
                        const n = new Set(picked);
                        if (e.target.checked) n.add(d.id);
                        else n.delete(d.id);
                        setPicked(n);
                      }}
                    />
                    {d.label}
                    <span className="muted">{d.learned_points ? `${d.learned_points} pts` : ""}</span>
                  </label>
                ))}
              </div>
            )}
            <div className="row" style={{ marginTop: 8 }}>
              <button className="primary" disabled={!picked.size} onClick={() => void apply(detail)}>
                Apply to {picked.size || ""} device{picked.size === 1 ? "" : "s"}
              </button>
              <span className="muted small">A device keeps any point of the same name it already has.</span>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

// --- the points panel ----------------------------------------------------------
//
// One device's points, under the device list (decisions 2026-11-09, 0.7.1):
// what a learn found on a BACnet or Distech device; on a Modbus device, the
// points built for it — and where they are built.

function PointsPanel({ c, onClose, onDone }: { c: Connection; onClose: () => void; onDone: () => void }) {
  const [points, setPoints] = useState<LearnedPoint[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [mapping, setMapping] = useState<string | null>(null); // the unmapped spelling being given a unit
  const learned = c.kind !== "modbus";
  const reload = () => api.learnedPoints(c.id).then((r) => setPoints(r.points)).catch(() => setPoints([]));
  // this spelling means that unit, on every device
  async function mapUnit(raw: string, unit: string) {
    setMapping(null);
    if (!unit) return;
    const r = await api.mapUnit(raw, unit);
    if (r.problems.length) return setErr(r.problems.join("; "));
    notifyChanged();
    void reload();
  }
  useEffect(() => {
    setErr(null);
    if (!learned) return;
    setPoints(null);
    api.learnedPoints(c.id).then((r) => setPoints(r.points)).catch(() => setPoints([]));
  }, [c.id, c.learned_at, c.learned_points, learned]);
  async function learn() {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.learn(c.id);
      if (r.problems.length) setErr(r.problems.join("; "));
      notifyChanged();
      onDone();
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="panel ds-points">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span>
          <b>Points</b> <span className="muted">{c.label}</span>{" "}
          {learned ? (
            <span className="muted small">
              {c.kind === "sync"
                ? `· ${c.bound_points} bound of the ${c.learned_points} the source lists here`
                : c.learned_at
                  ? `· ${c.learned_points} learned · ${c.bound_points} bound`
                  : "· not learned yet"}
            </span>
          ) : null}
        </span>
        <span className="row" style={{ gap: 6 }}>
          {learned && c.kind !== "sync" ? (
            <button disabled={busy} onClick={() => void learn()} title="read the device's object list">
              {busy ? "Learning…" : c.learned_at ? "Learn again" : "Learn"}
            </button>
          ) : null}
          <button onClick={onClose} title="close the points">
            ×
          </button>
        </span>
      </div>
      {err ? <div className="err">{err}</div> : null}
      {!learned ? (
        <ModbusPoints c={c} onDone={onDone} />
      ) : points === null ? (
        <Loading />
      ) : points.length === 0 ? (
        <Empty>
          {c.kind === "sync"
            ? "The source lists no points at this site now."
            : "Nothing learned yet. Learn reads what the device has; nothing is polled until a point is bound."}
        </Empty>
      ) : c.kind === "sync" && !points.some((p) => p.bound_to) ? (
        <Empty>None of this site's points is bound yet. Bind them on Data integration, where the source opens as a tree.</Empty>
      ) : (
        <table className="checks thin points" style={{ marginTop: 6 }}>
          <thead>
            <tr>
              <th>point</th>
              <th>object</th>
              <th>kind</th>
              <th>unit</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {(c.kind === "sync" ? points.filter((p) => p.bound_to) : points).map((p) => (
              <tr key={p.id} className={p.missing ? "missing" : ""}>
                <td>
                  {p.name}
                  {p.description ? <span className="muted"> — {p.description}</span> : null}
                </td>
                <td className="mono muted">{p.external_id}</td>
                <td className="muted">{p.kind ?? "?"}</td>
                <td>
                  {p.unit ? (
                    <span className="muted">{p.unit}</span>
                  ) : p.unit_raw ? (
                    mapping === p.unit_raw ? (
                      <UnitPicker autoFocus value="" onChange={(u) => void mapUnit(p.unit_raw!, u)} placeholder={`${p.unit_raw} means…`} />
                    ) : (
                      <button
                        className="pill advisory"
                        title={`The device calls its unit "${p.unit_raw}", which is not in Plenum's list. Click to say which unit it means — on every device.`}
                        onClick={() => setMapping(p.unit_raw)}
                      >
                        unmapped: {p.unit_raw}
                      </button>
                    )
                  ) : null}
                </td>
                <td>
                  {p.missing ? <span className="pill">gone</span> : null}
                  {p.bound_to ? <span className="pill ok">bound</span> : null}
                  {p.writable ? <span className="muted"> rw</span> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

// --- the page -------------------------------------------------------------------

export default function DataSources() {
  const [kind, setKind] = useState<Kind>(() => (localStorage.getItem("draft.dskind") as Kind) || "bacnet");
  const [tool, setTool] = useState<Tool>("devices");
  const [nodes, setNodes] = useState<AcqNode[]>([]);
  const [conns, setConns] = useState<Connection[]>([]);
  const [syncCount, setSyncCount] = useState(0);
  const [mqttCodes, setMqttCodes] = useState<Set<string>>(new Set());
  const [haystackCodes, setHaystackCodes] = useState<Set<string>>(new Set());
  const [profiles, setProfiles] = useState<TuningProfile[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [openId, setOpenId] = useState<string | null>(null);
  const [pointsId, setPointsId] = useState<string | null>(null); // the device whose points are shown below the list
  const rowSplit = useRowSplit("datasources"); // the grip between that list and those points
  const [bulkTuning, setBulkTuning] = useState("");
  // each device's delivery and data over the last 7 days (0.20.0), where it has points in the store
  const [health, setHealth] = useState<Map<string, Health>>(new Map());

  const load = () => {
    qualityApi
      .health()
      .then((r) => setHealth(new Map(r.devices.filter((d) => d.id).map((d) => [d.id as string, d.health]))))
      .catch(() => {});
    api.nodes().then((r) => setNodes(r.nodes)).catch((e) => setErr(e.message));
    api.connections().then((r) => setConns(r.connections)).catch(() => {});
    syncApi
      .sources()
      .then((r) => {
        setSyncCount(r.sources.filter((s) => s.via === "sender").length);
        setMqttCodes(new Set(r.sources.filter((s) => s.via === "mqtt").map((s) => s.code)));
        setHaystackCodes(new Set(r.sources.filter((s) => s.via === "haystack").map((s) => s.code)));
      })
      .catch(() => {});
    api.tuning().then((r) => setProfiles(r.profiles)).catch(() => {});
  };
  useEffect(() => {
    load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, []);
  useEffect(() => {
    localStorage.setItem("draft.dskind", kind);
    setSelected(new Set());
    setPointsId(null);
    if (!usesCredentials(kind)) setTool((t) => (t === "credentials" ? "devices" : t));
    if (kind !== "modbus") setTool((t) => (t === "templates" ? "devices" : t));
    if (kind !== "mqtt") setTool((t) => (t === "broker" ? "devices" : t));
    if (kind === "haystack") setTool((t) => (t === "tuning" ? "add" : t));
    if (kind === "sync" || kind === "mqtt" || kind === "haystack") setTool("add");
  }, [kind]);

  // a sync source and an MQTT source: nothing is polled, pinged or added by hand
  // nor is a Haystack source: Plenum reads it on a pace of its own
  const pushed = kind === "sync" || kind === "mqtt" || kind === "haystack";
  const kindOf = (c: Connection): string =>
    c.kind !== "sync" ? c.kind : mqttCodes.has(c.node) ? "mqtt" : haystackCodes.has(c.node) ? "haystack" : "sync";
  // how often an MQTT source's group is expected to be heard from is one of the sync kind's profiles
  const profileKind = kind === "mqtt" || kind === "haystack" ? "sync" : kind;
  const kindProfiles = profiles.filter((t) => t.kind === profileKind);
  const f = filter.trim().toLowerCase();
  const rows = useMemo(
    () =>
      conns.filter(
        (c) =>
          kindOf(c) === kind &&
          (!f || c.label.toLowerCase().includes(f) || c.address.includes(f) || (c.group ?? "").toLowerCase().includes(f)),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- kindOf reads only these
    [conns, kind, f, mqttCodes, haystackCodes],
  );
  const open = conns.find((c) => c.id === openId) ?? null;
  const pointsOf = (tool === "devices" && conns.find((c) => c.id === pointsId && kindOf(c) === kind)) || null;
  const only = selected.size === 1 ? [...selected][0] : null;
  // with the points open, selecting another single device shows that device's
  useEffect(() => {
    if (pointsId && only && only !== pointsId) setPointsId(only);
  }, [only, pointsId]);
  const counts = new Map<string, number>();
  for (const c of conns) counts.set(c.kind, (counts.get(c.kind) ?? 0) + 1);
  // sync sources and MQTT sources are counted as sources, not as their groups
  counts.set("sync", syncCount);
  counts.set("mqtt", mqttCodes.size);
  counts.set("haystack", haystackCodes.size);

  async function applyBulk() {
    if (!bulkTuning || !selected.size) return;
    setErr(null);
    const r = await api.assignTuning([...selected], bulkTuning);
    if (r.problems.length) return setErr(r.problems.join("; "));
    setSelected(new Set());
    load();
  }
  // bulk learn / remove: one device at a time, in order, with a running count;
  // a failure is noted and the run goes on
  const [progress, setProgress] = useState<{ what: string; done: number; total: number; fails: string[] } | null>(null);
  async function runBulk(what: "learn" | "remove") {
    const ids = rows.filter((c) => selected.has(c.id)).map((c) => c);
    if (!ids.length) return;
    if (what === "remove") {
      const learned = ids.reduce((n, c) => n + c.learned_points, 0);
      const bound = ids.reduce((n, c) => n + c.bound_points, 0);
      const extra = bound ? ` ${bound} bound point(s) stay in the model but stop sampling.` : "";
      if (!window.confirm(`Remove ${ids.length} device(s) and their ${learned} learned point(s)?${extra}`)) return;
    }
    setErr(null);
    const fails: string[] = [];
    setProgress({ what, done: 0, total: ids.length, fails });
    for (const [i, c] of ids.entries()) {
      try {
        const r = what === "learn" ? await api.learn(c.id) : await api.removeConnection(c.id);
        if (r.problems.length) fails.push(`${c.label}: ${r.problems[0]}`);
      } catch (ex) {
        fails.push(`${c.label}: ${(ex as Error).message}`);
      }
      setProgress({ what, done: i + 1, total: ids.length, fails: [...fails] });
      if (what === "remove" || (i + 1) % 10 === 0) load();
    }
    setSelected(new Set());
    notifyChanged();
    load();
    if (fails.length) setErr(`${fails.length} of ${ids.length} failed — ${fails.slice(0, 3).join("; ")}${fails.length > 3 ? " …" : ""}`);
    setTimeout(() => setProgress(null), 1500);
  }
  // ping: in batches, so a long selection shows each status as it comes in
  const [pinging, setPinging] = useState<Set<string>>(new Set());
  async function runPing() {
    const ids = rows.filter((c) => selected.has(c.id)).map((c) => c.id);
    if (!ids.length) return;
    setErr(null);
    const left = new Set(ids);
    setPinging(new Set(left));
    let failed = 0;
    setProgress({ what: "ping", done: 0, total: ids.length, fails: [] });
    for (let i = 0; i < ids.length; i += 20) {
      const batch = ids.slice(i, i + 20);
      try {
        failed += (await api.ping(batch)).failed;
        const r = await api.connections();
        setConns(r.connections);
      } catch (ex) {
        setErr((ex as Error).message);
      }
      for (const id of batch) left.delete(id);
      setPinging(new Set(left));
      setProgress({ what: "ping", done: Math.min(i + 20, ids.length), total: ids.length, fails: Array(failed).fill("") });
    }
    setTimeout(() => setProgress(null), 1500);
  }
  const allShown = rows.length > 0 && rows.every((c) => selected.has(c.id));
  // the list's toolbar stays put while the devices scroll; the column heads sit
  // right under it, so they need its height (it wraps on a narrow window)
  const listRef = useRef<HTMLDivElement>(null);
  const showList = tool === "devices";
  useEffect(() => {
    const list = listRef.current;
    const bar = list?.firstElementChild;
    if (!list || !bar) return;
    const set = () => list.style.setProperty("--ds-bar-h", bar.getBoundingClientRect().height + "px");
    set();
    const ro = new ResizeObserver(set);
    ro.observe(bar);
    return () => ro.disconnect();
  }, [showList]);

  return (
    <div className="page-fill ds">
      <h1>Data sources</h1>
      <div className="ds-kinds">
        {KINDS.map((k) => (
          <button key={k.kind} className={"ds-kind" + (kind === k.kind ? " active" : "")} onClick={() => setKind(k.kind)}>
            {k.label}
            <span className="muted"> {counts.get(k.kind) ?? 0}</span>
          </button>
        ))}
      </div>
      <div className="ds-body">
        <div className="ds-tools">
          {(
            [
              // a sync source is one data source: its sites are secondary
              ...(pushed ? [["add", "Sources"], ["devices", kind === "sync" ? "Sites" : "Groups"]] : [["devices", "Devices"], ["add", "Add device"]]),
              // a Haystack source's pace is the source's own (how often, the pause between requests)
              ...(kind === "haystack" ? [] : [["tuning", kind === "mqtt" ? "Expected every" : kind === "sync" ? "How often" : "Tuning"]]),
              ...(pushed ? [] : [["discovery", "Discovery"]]),
              ...(usesCredentials(kind) ? [["credentials", "Credentials"]] : []),
              ...(kind === "modbus" ? [["templates", "Templates"]] : []),
              // Plenum's own broker (0.32.0), for a site that has none
              ...(kind === "mqtt" ? [["broker", "Broker"]] : []),
            ] as [Tool, string][]
          ).map(([t, label]) => (
            <button key={t} className={"ds-tool" + (tool === t ? " active" : "")} onClick={() => setTool(t)} disabled={t === "discovery"} title={t === "discovery" ? "later: Who-Is on a network" : ""}>
              {label}
            </button>
          ))}
        </div>
        <div
          className={"ds-main" + (pointsOf ? " split" : "") + (pointsOf && rowSplit.pct !== null ? " sized" : "")}
          style={pointsOf && rowSplit.pct !== null ? ({ "--ds-list-h": rowSplit.pct + "%" } as React.CSSProperties) : undefined}
        >
          {err ? <div className="err">{err}</div> : null}
          {tool === "tuning" ? <TuningTool kind={profileKind} profiles={kindProfiles} onDone={load} /> : null}
          {tool === "credentials" && usesCredentials(kind) ? (
            <CredentialsTool source={kind} label={KINDS.find((k) => k.kind === kind)?.label ?? kind} />
          ) : null}
          {tool === "templates" && kind === "modbus" ? (
            <TemplatesTool devices={conns.filter((c) => c.kind === "modbus")} onDone={load} />
          ) : null}
          {tool === "add" && kind === "sync" ? <SyncSourcesTool onDone={load} /> : null}
          {tool === "add" && kind === "mqtt" ? <MqttSourcesTool onDone={load} /> : null}
          {tool === "broker" && kind === "mqtt" ? <MqttBrokerTool onDone={load} /> : null}
          {tool === "add" && kind === "haystack" ? <HaystackSourcesTool onDone={load} /> : null}
          {tool === "add" && !pushed ? <AddTool kind={kind} nodes={nodes} profiles={kindProfiles} onDone={load} /> : null}
          {tool === "devices" ? (
            <div className="panel ds-list" ref={listRef}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <span>
                  <b>{rows.length}</b>{" "}
                  <span className="muted">{kind === "mqtt" ? "groups of devices, as their messages name them" : kind === "haystack" ? "groups of points, as the server keeps them" : kind === "sync" ? "sites, as the sources sent them" : `${KINDS.find((k) => k.kind === kind)?.label} devices`}</span>
                  {selected.size ? (
                    <span className="row" style={{ display: "inline-flex", marginLeft: 12, gap: 4 }}>
                      <span className="muted">{selected.size} selected ·</span>
                      <select value={bulkTuning} onChange={(e) => setBulkTuning(e.target.value)}>
                        <option value="">Set tuning…</option>
                        {kindProfiles.map((t) => (
                          <option key={t.id} value={t.name}>
                            {t.name}
                          </option>
                        ))}
                      </select>
                      <button className="primary" disabled={!bulkTuning || !!progress} onClick={() => void applyBulk()}>
                        Apply
                      </button>
                      <span className="muted">·</span>
                      <button
                        className={pointsOf && only === pointsId ? "primary" : ""}
                        disabled={!only}
                        onClick={() => setPointsId(pointsId === only ? null : only)}
                        title={only ? "this device's points, below the list" : "select one device"}
                      >
                        Points
                      </button>
                      {!pushed ? (
                        <button disabled={!!progress} onClick={() => void runPing()} title="does each selected device answer? reads nothing but its identity">
                          Ping selected
                        </button>
                      ) : null}
                      {kind !== "modbus" && !pushed ? (
                        <button disabled={!!progress} onClick={() => void runBulk("learn")} title="read each selected device's object list, one at a time">
                          Learn selected
                        </button>
                      ) : null}
                      <button disabled={!!progress} onClick={() => void runBulk("remove")} title="delete the selected devices and their learned points">
                        Remove selected
                      </button>
                      {progress ? (
                        <span className="muted">
                          {progress.what === "learn" ? "learning" : progress.what === "ping" ? "pinging" : "removing"} {progress.done}/{progress.total}
                          {progress.fails.length ? ` (${progress.fails.length} failed)` : ""}
                        </span>
                      ) : null}
                    </span>
                  ) : null}
                </span>
                <input placeholder="filter by name, address, group" value={filter} onChange={(e) => setFilter(e.target.value)} />
              </div>
              {rows.length === 0 ? (
                <Empty>
                  {kind === "haystack" ? (
                    f ? (
                      "Nothing matches."
                    ) : (
                      "No points listed from a Haystack source yet. Add a source under Sources and press Learn; its points appear here, grouped as the server keeps them."
                    )
                  ) : kind === "mqtt" ? (
                    f ? (
                      "Nothing matches."
                    ) : (
                      "Nothing heard from an MQTT source yet. Add a source under Sources; its devices appear here, grouped as their messages name them, when the listener hears them."
                    )
                  ) : kind === "sync" ? (
                    f ? (
                      "Nothing matches."
                    ) : (
                      "No points from a sync source yet. Add a source under Sources and give its token to the sender; its sites appear here."
                    )
                  ) : conns.length === 0 ? (
                    <>
                      No devices yet. Add one on the left, or drop a device list into the agent (
                      <a href="/api/connections/template.csv">CSV template</a>, or an export from your BAS).
                    </>
                  ) : (
                    "Nothing matches."
                  )}
                </Empty>
              ) : (
                <table className="checks thin">
                  <thead>
                    <tr>
                      <th style={{ width: 24 }}>
                        <input
                          type="checkbox"
                          checked={allShown}
                          onChange={(e) => setSelected(e.target.checked ? new Set(rows.map((c) => c.id)) : new Set())}
                        />
                      </th>
                      <th>{kind === "mqtt" || kind === "haystack" ? "group" : kind === "sync" ? "site" : "device"}</th>
                      <th>status</th>
                      <th>address</th>
                      {kind === "distech-rest" ? <th>credential</th> : null}
                      <th>{pushed ? "folder" : "group"}</th>
                      <th>{pushed ? "source" : "node"}</th>
                      <th>{kind === "mqtt" ? "expected every" : kind === "sync" ? "how often" : "tuning"}</th>
                      <th>points</th>
                      <th>last</th>
                      <th data-tip="the last 7 days. Delivery: of the samples that were due, the share that arrived. Data: of those that arrived, the share with no finding against them. Data quality lists the findings.">delivery · data</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((c) => (
                      <tr
                        key={c.id}
                        className={(selected.has(c.id) ? "sel " : "") + (c.enabled ? "" : "off")}
                        onDoubleClick={() => setOpenId(c.id)}
                        title="double-click to open"
                      >
                        <td onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            checked={selected.has(c.id)}
                            onChange={(e) => {
                              const n = new Set(selected);
                              if (e.target.checked) n.add(c.id);
                              else n.delete(c.id);
                              setSelected(n);
                            }}
                          />
                        </td>
                        <td>
                          {c.label}
                          {c.equipment_id ? <span className="pill ok">placed</span> : null}
                        </td>
                        <td>
                          <StatusPill c={c} busy={pinging.has(c.id)} />
                        </td>
                        <td className="mono">
                          {c.address}
                          {c.route_unknown ? <span className="pill advisory">router?</span> : null}
                          {c.kind !== "bacnet" && c.device_instance != null ? (
                            <span className="muted"> #{c.device_instance}</span>
                          ) : null}
                        </td>
                        {kind === "distech-rest" ? (
                          <td>{c.credential ?? <span className="pill advisory">none</span>}</td>
                        ) : null}
                        <td className="muted">{c.group ?? ""}</td>
                        <td className="muted">{c.node}</td>
                        <td>{c.tuning}</td>
                        <td>
                          {c.bound_points}/{c.learned_points}
                        </td>
                        <td className="muted">{ago(c.last_sample_at)}</td>
                        <td>{health.get(c.id) ? <HealthMark h={health.get(c.id)!} short /> : null}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ) : null}
          {pointsOf ? rowSplit.grip : null}
          {pointsOf ? <PointsPanel c={pointsOf} onClose={() => setPointsId(null)} onDone={load} /> : null}
        </div>
      </div>
      {open ? (
        <DevicePopup c={open} profiles={kindProfiles} onClose={() => setOpenId(null)} onDone={load} />
      ) : null}
    </div>
  );
}
