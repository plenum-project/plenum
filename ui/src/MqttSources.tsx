import { useCallback, useEffect, useState } from "react";
import { can, useMe } from "./auth";
import { credentialsApi, mqttApi, type MqttLayout, type MqttPreset, type MqttSource, type MqttSourceBody } from "./api";
import { Empty, Loading } from "./States";
import { BoundPoints } from "./SyncSources";

// MQTT sources (0.31.0; docs/data-integration.md, MQTT sources). A broker
// Plenum listens to: devices publish to it when they choose, and Plenum's
// listener (a part of Plenum itself since 0.31.1) subscribes, reads each message by the
// source's layout and lists the values it sees. Plenum never publishes.
// Here an admin says where the broker is and how its messages are read;
// everyone sees whether the listener is connected and what it has heard.
// The values are bound on Data integration, where the source opens as a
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
const PILL: Record<MqttSource["status"], [string, string, string]> = {
  connected: ["ok", "connected", "the listener is connected to the broker and subscribed to the topics"],
  "not connected": ["blocking", "not connected", "the listener cannot connect to the broker; it keeps trying"],
  "no listener": ["blocking", "no listener", "Plenum has not listened for two minutes. It starts listening by itself when it starts: restart Plenum on its host"],
  off: ["status", "off", "switched off: Plenum is not connected to its broker"],
};

type Form = {
  code: string; // "" when editing
  label: string;
  host: string;
  port: string;
  tls: boolean;
  ca_file: string;
  credential: string;
  client_id: string;
  topics: string;
  preset: string; // a preset's name, or "custom"
  layout: MqttLayout;
  discover: boolean;
  enabled: boolean;
};

const blank = (presets: Record<string, MqttPreset>): Form => {
  const first = Object.keys(presets)[0] ?? "json";
  return {
    code: "",
    label: "",
    host: "",
    port: "",
    tls: true,
    ca_file: "",
    credential: "",
    client_id: "",
    topics: (presets[first]?.topics ?? ["#"]).join("\n"),
    preset: first,
    layout: presets[first]?.layout ?? { kind: "json" },
    discover: true,
    enabled: true,
  };
};
const same = (a: MqttLayout, b: MqttLayout) =>
  a.kind === b.kind &&
  (a.kind === "value" ||
    ((a.device_part ?? null) === (b.device_part ?? null) &&
      (a.values_at ?? "") === (b.values_at ?? "") &&
      (a.time_at ?? "") === (b.time_at ?? "") &&
      (a.name_at ?? "") === (b.name_at ?? "") &&
      (a.group_at ?? "") === (b.group_at ?? "")));
const editOf = (s: MqttSource, presets: Record<string, MqttPreset>): Form => ({
  code: "",
  label: s.label,
  host: s.host,
  port: String(s.port),
  tls: s.tls,
  ca_file: s.ca_file ?? "",
  credential: s.credential ?? "",
  client_id: s.client_id,
  topics: s.topics.join("\n"),
  preset: Object.keys(presets).find((k) => same(presets[k].layout, s.layout)) ?? "custom",
  layout: s.layout,
  discover: s.discover,
  enabled: s.enabled,
});

function SourceForm({
  editing,
  start,
  presets,
  logins,
  onSaved,
  onClose,
}: {
  editing: MqttSource | null; // null: adding
  start: Form;
  presets: Record<string, MqttPreset>;
  logins: string[];
  onSaved: () => void;
  onClose: () => void;
}) {
  const [f, setF] = useState<Form>(start);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (p: Partial<Form>) => setF((x) => ({ ...x, ...p }));
  const lay = (p: Partial<MqttLayout>) => setF((x) => ({ ...x, preset: "custom", layout: { ...x.layout, ...p } }));
  const json = f.layout.kind === "json";

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    setBusy(true);
    const body: MqttSourceBody = {
      label: f.label.trim() || null,
      port: f.port.trim() ? Number(f.port) : editing ? undefined : null,
      tls: f.tls,
      ca_file: f.ca_file.trim(),
      credential: f.credential,
      topics: f.topics.split("\n").map((t) => t.trim()).filter(Boolean),
      layout: f.preset !== "custom" ? f.preset : f.layout,
    };
    if (f.client_id.trim()) body.client_id = f.client_id.trim();
    try {
      const r = editing
        ? await mqttApi.set(editing.code, { ...body, host: f.host.trim(), discover: f.discover, enabled: f.enabled }, true)
        : await mqttApi.add(f.code.trim().toLowerCase(), f.host.trim(), body, true);
      if (r.problems.length) return setErr(r.problems.join("; "));
      onSaved();
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const row = (label: string, tip: string, field: React.ReactNode) => (
    <div style={{ display: "grid", gridTemplateColumns: "110px minmax(0, 1fr)", gap: 10, alignItems: "start", marginTop: 8 }}>
      <span className="muted" data-tip={tip || undefined} style={{ paddingTop: 6 }}>
        {label}
      </span>
      <div style={{ minWidth: 0 }}>{field}</div>
    </div>
  );
  return (
    <div className="modal-back">
      <form className="modal" style={{ maxWidth: 720, width: "100%" }} onSubmit={(e) => void save(e)}>
        <h3>{editing ? `${editing.label}` : "Add an MQTT source"}</h3>
        {err ? <div className="err">{err}</div> : null}
        <div>
            {editing
              ? null
              : row(
                  "Short name",
                  "lowercase letters, digits and dashes. It starts the paths of the source's points and cannot be changed",
                  <input autoFocus placeholder="e.g. lorawan" value={f.code} onChange={(e) => set({ code: e.target.value })} />,
                )}
            {row("Name", "what people call it", <input value={f.label} onChange={(e) => set({ label: e.target.value })} style={{ width: "100%" }} />)}
            {row(
              "Broker",
              "the broker's name or address, and its port. Left empty, the port is 8883 with encryption and 1883 without",
              <span className="row" style={{ gap: 6 }}>
                <input placeholder="name or address" value={f.host} onChange={(e) => set({ host: e.target.value })} style={{ flex: 1, minWidth: 0 }} />
                <input placeholder={f.tls ? "8883" : "1883"} value={f.port} onChange={(e) => set({ port: e.target.value })} style={{ width: 80 }} />
              </span>,
            )}
            {row(
              "Encryption",
              "TLS. Without it the login and every message cross the network in the clear: only for a broker on a network you trust",
              <span className="row" style={{ gap: 10, flexWrap: "wrap" }}>
                <label>
                  <input type="checkbox" checked={f.tls} onChange={(e) => set({ tls: e.target.checked })} /> encrypted (TLS)
                </label>
                {f.tls ? (
                  <input
                    placeholder="certificate authority file, for a private certificate"
                    data-tip="a file on the Plenum host. Leave it empty for a broker whose certificate the host already trusts"
                    value={f.ca_file}
                    onChange={(e) => set({ ca_file: e.target.value })}
                    style={{ flex: 1, minWidth: 240 }}
                  />
                ) : (
                  <span className="pill blocking">not encrypted</span>
                )}
              </span>,
            )}
            {row(
              "Login",
              "a broker login from Credentials on the left. Give Plenum a login of its own that may only read",
              <select value={f.credential} onChange={(e) => set({ credential: e.target.value })}>
                <option value="">none (the broker asks for no login)</option>
                {[...new Set([...logins, ...(f.credential ? [f.credential] : [])])].map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>,
            )}
            {row(
              "Client name",
              "the name Plenum connects under. A broker keeps one connection a name: a name another system uses would disconnect that system. Left empty, Plenum makes one",
              <input placeholder="made by Plenum" value={f.client_id} onChange={(e) => set({ client_id: e.target.value })} style={{ width: "100%" }} />,
            )}
            {row(
              "Messages",
              "how the source's messages are read",
              <select
                value={f.preset}
                onChange={(e) => {
                  const p = presets[e.target.value];
                  if (p) set({ preset: e.target.value, layout: p.layout, topics: editing ? f.topics : p.topics.join("\n") });
                  else set({ preset: "custom" });
                }}
              >
                {Object.entries(presets).map(([k, p]) => (
                  <option key={k} value={k}>
                    {p.label}
                  </option>
                ))}
                <option value="custom">Custom</option>
              </select>,
            )}
            {presets[f.preset] ? (
              row("", "", <span className="muted small">{presets[f.preset].about}</span>)
            ) : null}
            {row(
              "Topics",
              "what Plenum subscribes to, one a line. + stands for one part of a topic, # for all that follows",
              <textarea rows={2} className="mono" value={f.topics} onChange={(e) => set({ topics: e.target.value })} style={{ width: "100%" }} />,
            )}
            {f.preset === "custom"
              ? row(
                  "Layout",
                  "where in a topic and a message things are. A path is names joined by dots, such as deviceInfo.deviceName",
                  <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                    <select value={f.layout.kind} onChange={(e) => lay({ kind: e.target.value as MqttLayout["kind"] })}>
                      <option value="json">JSON, values in the message</option>
                      <option value="value">one value per topic</option>
                    </select>
                    {json ? (
                      <>
                        <input
                          data-tip="which part of the topic names the device, counted from 1 (a/b/c: b is 2). Empty: the whole topic"
                          placeholder="device: topic part"
                          value={f.layout.device_part ?? ""}
                          onChange={(e) => lay({ device_part: e.target.value.trim() ? Number(e.target.value) : null })}
                          style={{ width: 130 }}
                        />
                        <input
                          data-tip="where the values are in the message. Empty: the top level"
                          placeholder="values at"
                          value={f.layout.values_at ?? ""}
                          onChange={(e) => lay({ values_at: e.target.value })}
                          style={{ width: 110 }}
                        />
                        <input
                          data-tip="where the message's own time is. Empty: a sample is stamped when its message arrives"
                          placeholder="time at"
                          value={f.layout.time_at ?? ""}
                          onChange={(e) => lay({ time_at: e.target.value || null })}
                          style={{ width: 100 }}
                        />
                        <input
                          data-tip="where a name for the device is, to show in place of the topic part"
                          placeholder="device name at"
                          value={f.layout.name_at ?? ""}
                          onChange={(e) => lay({ name_at: e.target.value || null })}
                          style={{ width: 170 }}
                        />
                        <input
                          data-tip="where the name of what the device belongs to is (an application, a site): the level above devices"
                          placeholder="group at"
                          value={f.layout.group_at ?? ""}
                          onChange={(e) => lay({ group_at: e.target.value || null })}
                          style={{ width: 190 }}
                        />
                      </>
                    ) : null}
                  </div>,
                )
              : null}
            {editing
              ? row(
                  "",
                  "",
                  <span className="row" style={{ gap: 14 }}>
                    <label data-tip="off: devices and values not seen before are no longer listed. Bound values keep their samples">
                      <input type="checkbox" checked={f.discover} onChange={(e) => set({ discover: e.target.checked })} /> list new devices and values
                    </label>
                    <label data-tip="off: Plenum disconnects from this broker">
                      <input type="checkbox" checked={f.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> on
                    </label>
                  </span>,
                )
              : null}
        </div>
        <div className="row" style={{ marginTop: 14, gap: 6 }}>
          <button
            className="primary"
            type="submit"
            disabled={busy || !f.host.trim() || (!editing && !/^[a-z0-9][a-z0-9-]*$/.test(f.code.trim().toLowerCase()))}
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

export function MqttSourcesTool({ onDone }: { onDone: () => void }) {
  const me = useMe();
  const admin = can(me, "admin");
  const [list, setList] = useState<MqttSource[] | null>(null);
  const [presets, setPresets] = useState<Record<string, MqttPreset>>({});
  const [logins, setLogins] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [form, setForm] = useState<{ editing: MqttSource | null; start: Form } | null>(null);
  const [pointsOf, setPointsOf] = useState<string | null>(null);

  const load = useCallback(() => {
    mqttApi
      .sources()
      .then((r) => {
        setList(r.sources);
        setPresets(r.presets);
      })
      .catch((e) => setErr((e as Error).message));
  }, []);
  useEffect(() => {
    load();
    const t = window.setInterval(load, 10000);
    return () => window.clearInterval(t);
  }, [load]);
  useEffect(() => {
    if (!form) return;
    credentialsApi
      .list("mqtt")
      .then((r) => setLogins(r.credentials.map((c) => c.name)))
      .catch(() => setLogins([]));
  }, [form]);

  return (
    <div style={{ overflow: "auto", minHeight: 0 }}>
      <div className="panel" style={{ padding: "12px 16px" }}>
        <h2 style={{ marginTop: 0 }}>MQTT sources</h2>
        <p className="muted" style={{ marginTop: 0 }}>
          Brokers Plenum listens to. Devices publish to a broker when they choose; Plenum subscribes, reads each message and
          keeps the samples of the values you bind. It never publishes.
        </p>
        {err ? <div className="err">{err}</div> : null}
        {list === null ? (
          <Loading />
        ) : list.length === 0 ? (
          <Empty>No MQTT source yet. {admin ? "Add the broker's login under Credentials first if it asks for one, then add the source below." : "An admin adds one."}</Empty>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="checks thin" style={{ marginTop: 8, width: "100%" }}>
              <thead>
                <tr>
                  <th>source</th>
                  <th data-tip="where the broker is, the login Plenum uses there, and the topics it subscribes to">broker</th>
                  <th data-tip="whether Plenum's listener is connected to the broker">status</th>
                  <th data-tip="messages heard on the source's topics since it was added, and those its layout could not read">messages</th>
                  <th data-tip="the values it has listed, in how many groups, and how many of them a person has bound">values</th>
                  <th data-tip="samples taken since it was added. Not taken: older than Plenum keeps, or ahead of Plenum's clock. Values nobody bound are not kept and are not counted here">
                    samples
                  </th>
                </tr>
              </thead>
              <tbody>
                {list.map((s) => (
                  <tr key={s.code} className={(pointsOf === s.code ? "sel " : "") + (s.enabled ? "" : "off")}>
                    <td>
                      {s.label} <span className="muted mono">{s.code}</span>
                      {admin ? (
                        <div style={{ marginTop: 2 }}>
                          <button className="small" onClick={() => setForm({ editing: s, start: editOf(s, presets) })}>
                            Edit…
                          </button>
                        </div>
                      ) : null}
                    </td>
                    <td>
                      <span className="mono" data-tip={`connects as ${s.client_id}`}>
                        {s.host}:{s.port}
                      </span>{" "}
                      {s.tls ? null : (
                        <span className="pill status" data-tip="the login and every message cross the network in the clear">
                          not encrypted
                        </span>
                      )}
                      <div className="small muted">
                        login {s.credential ?? "none"}
                      </div>
                      <div className="small muted mono" style={{ wordBreak: "break-all" }}>
                        {s.topics.join(", ")}
                      </div>
                    </td>
                    <td>
                      <span className={"pill " + PILL[s.status][0]} data-tip={PILL[s.status][2]}>
                        {PILL[s.status][1]}
                      </span>
                      {s.status === "not connected" && s.last_error ? <div className="small muted">{s.last_error}</div> : null}
                      {s.status === "connected" && s.since ? <div className="small muted">since {ago(s.since)}</div> : null}
                    </td>
                    <td>
                      {n(s.messages)}
                      <span className="muted small"> · last {ago(s.last_message_at)}</span>
                      {s.unreadable ? (
                        <div className="small" data-tip={s.last_unreadable ? `the last one: ${s.last_unreadable}` : undefined}>
                          <span className="pill status">{n(s.unreadable)} not readable</span>
                        </div>
                      ) : null}
                    </td>
                    <td>
                      {n(s.bound_points)} bound of {n(s.points)}
                      <span className="muted">
                        {" "}
                        · {n(s.groups)} {s.groups === 1 ? "group" : "groups"}
                      </span>{" "}
                      <button className="small" data-tip="its values that are in the model" onClick={() => setPointsOf(pointsOf === s.code ? null : s.code)}>
                        Points
                      </button>
                      {s.discover ? null : <div className="small muted">new values are not listed</div>}
                    </td>
                    <td>
                      {n(s.samples)} taken
                      {s.refused ? (
                        <span className="muted" data-tip={s.last_refusal ? `the last not taken: ${s.last_refusal}` : undefined}>
                          {" "}
                          · {n(s.refused)} not taken
                        </span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {admin && list !== null ? (
          <div className="row" style={{ marginTop: 12 }}>
            <button className="primary" onClick={() => setForm({ editing: null, start: blank(presets) })}>
              Add an MQTT source…
            </button>
          </div>
        ) : null}
        <p className="muted small" style={{ marginTop: 10 }}>
          Plenum listens by itself, with nothing to install or start. It lists each device and value the first time it hears
          it. On Data integration the source opens as a tree of its groups, devices and values: bind the values you want
          there. Only a bound value keeps its samples, stamped with the message's own time where it carries one.
        </p>
        {form ? (
          <SourceForm
            editing={form.editing}
            start={form.start}
            presets={presets}
            logins={logins}
            onClose={() => setForm(null)}
            onSaved={() => {
              setForm(null);
              load();
              onDone();
            }}
          />
        ) : null}
      </div>
      {list?.filter((s) => s.code === pointsOf).map((s) => <BoundPoints key={s.code} source={s} onClose={() => setPointsOf(null)} />)}
    </div>
  );
}
