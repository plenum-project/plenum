import { useCallback, useEffect, useState } from "react";
import { can, useMe } from "./auth";
import { brokerApi, mqttApi, type Broker, type BrokerLogin, type MqttPreset } from "./api";
import { Loading } from "./States";

// Plenum's own MQTT broker (0.32.0; docs/data-integration.md, Plenum's
// broker). For a site whose devices can publish over MQTT and that has no
// broker: a standard Mosquitto that Plenum starts, sets up and stops. Here
// an admin switches it on, gives each device a login with the topics it may
// publish to, and adds the MQTT source that listens to it; everyone sees
// whether it is running and who is connected. A login's password is shown
// once, when it is made.

function ago(ts: string | null): string {
  if (!ts) return "never";
  const s = (Date.now() - new Date(ts).getTime()) / 1000;
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}
const PILL: Record<Broker["status"], [string, string, string]> = {
  running: ["ok", "running", "Plenum is running the broker and devices can connect"],
  stopped: ["blocking", "stopped", "the broker should be running and is not; Plenum keeps trying"],
  "not running": ["blocking", "not running", "nothing of Plenum has looked after the broker for two minutes. Plenum runs it by itself when it starts: restart Plenum on its host"],
  off: ["status", "off", "switched off: devices cannot connect"],
};
const lines = (text: string) => text.split("\n").map((t) => t.trim()).filter(Boolean);

function Password({ made, onClose }: { made: { name: string; password: string; port: number; tls: boolean; topics: string[] }; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="modal-back">
      <div className="modal" style={{ maxWidth: 620 }}>
        <h3>The password of {made.name}</h3>
        <p>
          Enter these in the device now. <b>The password is shown this once and is not kept</b>: if it is lost, make a new one.
        </p>
        <table className="checks thin">
          <tbody>
            <tr>
              <td className="muted">Broker</td>
              <td>
                <span className="mono">{window.location.hostname}</span>, port <span className="mono">{made.port}</span>, {made.tls ? "encrypted (TLS)" : "not encrypted"}
              </td>
            </tr>
            <tr>
              <td className="muted">User name</td>
              <td className="mono">{made.name}</td>
            </tr>
            <tr>
              <td className="muted">Password</td>
              <td>
                <span className="row" style={{ gap: 6 }}>
                  <input readOnly className="mono" style={{ flex: 1 }} value={made.password} onFocus={(e) => e.target.select()} />
                  <button type="button" onClick={() => void navigator.clipboard?.writeText(made.password).then(() => setCopied(true))}>
                    {copied ? "Copied" : "Copy"}
                  </button>
                </span>
              </td>
            </tr>
            <tr>
              <td className="muted">Publish to</td>
              <td className="mono" style={{ wordBreak: "break-all" }}>
                {made.topics.join(", ")}
              </td>
            </tr>
          </tbody>
        </table>
        <div className="row" style={{ marginTop: 14 }}>
          <button className="primary" onClick={onClose}>
            Done
          </button>
        </div>
      </div>
    </div>
  );
}

function LoginForm({ editing, onClose, onSaved }: { editing: BrokerLogin | null; onClose: () => void; onSaved: (password: { name: string; password: string; topics: string[] } | null) => void }) {
  const [name, setName] = useState(editing?.name ?? "");
  const [topics, setTopics] = useState(editing ? editing.topics.join("\n") : "");
  const [note, setNote] = useState(editing?.note ?? "");
  const [enabled, setEnabled] = useState(editing?.enabled ?? true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const clean = name.trim().toLowerCase();
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const r = editing
        ? await brokerApi.setLogin(editing.name, { topics: lines(topics), note, enabled })
        : await brokerApi.addLogin(clean, lines(topics).length ? lines(topics) : null, note);
      if (r.problems.length) return setErr(r.problems.join("; "));
      onSaved(r.password ? { name: r.name, password: r.password, topics: r.topics } : null);
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="modal-back">
      <form className="modal" style={{ maxWidth: 560, width: "100%" }} onSubmit={(e) => void save(e)}>
        <h3>{editing ? editing.name : "Add a device login"}</h3>
        {err ? <div className="err">{err}</div> : null}
        {editing ? null : (
          <label style={{ display: "block", marginTop: 8 }}>
            <span className="muted" data-tip="the user name the device logs in with: lowercase letters, digits, _ . -. One login for each device, gateway or system, so that one can be taken away without the others">
              Name
            </span>
            <input autoFocus placeholder="e.g. gateway-roof" value={name} onChange={(e) => setName(e.target.value)} style={{ width: "100%" }} />
          </label>
        )}
        <label style={{ display: "block", marginTop: 8 }}>
          <span className="muted" data-tip="the topics it may publish to, one a line. + stands for one level and # for everything below. It can publish nowhere else and can read nothing">
            May publish to
          </span>
          <textarea rows={3} className="mono" placeholder={`devices/${clean || "name"}/#`} value={topics} onChange={(e) => setTopics(e.target.value)} style={{ width: "100%" }} />
        </label>
        <label style={{ display: "block", marginTop: 8 }}>
          <span className="muted">Note</span>
          <input placeholder="what it is and where" value={note} onChange={(e) => setNote(e.target.value)} style={{ width: "100%" }} />
        </label>
        {editing ? (
          <label style={{ display: "block", marginTop: 8 }} data-tip="off: the broker turns it away and closes its connections">
            <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> on
          </label>
        ) : null}
        <div className="row" style={{ marginTop: 14, gap: 6 }}>
          <button className="primary" type="submit" disabled={busy || (!editing && !/^[a-z0-9][a-z0-9_.-]{0,62}$/.test(clean))}>
            {editing ? "Save" : "Add and show its password"}
          </button>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
}

function ListenForm({ presets, onClose, onSaved }: { presets: Record<string, MqttPreset>; onClose: () => void; onSaved: () => void }) {
  const [code, setCode] = useState("devices");
  const [label, setLabel] = useState("Plenum's broker");
  const [preset, setPreset] = useState("json");
  const [topics, setTopics] = useState("#");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const r = await brokerApi.listen(code.trim().toLowerCase(), label.trim(), lines(topics).length ? lines(topics) : null, preset);
      if (r.problems.length) return setErr(r.problems.join("; "));
      onSaved();
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="modal-back">
      <form className="modal" style={{ maxWidth: 560, width: "100%" }} onSubmit={(e) => void save(e)}>
        <h3>Listen to Plenum's broker</h3>
        <p className="muted" style={{ marginTop: 0 }}>
          Adds an MQTT source that reads what devices publish to Plenum's broker. The address and Plenum's own login are filled in. It can be changed afterwards under Sources.
        </p>
        {err ? <div className="err">{err}</div> : null}
        <label style={{ display: "block", marginTop: 8 }}>
          <span className="muted" data-tip="lowercase letters, digits and dashes. It starts the paths of the source's points and cannot be changed">
            Short name
          </span>
          <input value={code} onChange={(e) => setCode(e.target.value)} style={{ width: "100%" }} />
        </label>
        <label style={{ display: "block", marginTop: 8 }}>
          <span className="muted">Name</span>
          <input value={label} onChange={(e) => setLabel(e.target.value)} style={{ width: "100%" }} />
        </label>
        <label style={{ display: "block", marginTop: 8 }}>
          <span className="muted" data-tip="how the devices' messages are read">
            Messages
          </span>
          <select
            value={preset}
            onChange={(e) => {
              setPreset(e.target.value);
              // a preset's own topics are for a broker laid out its way; here everything is listened to unless said
              setTopics(e.target.value === "json" || e.target.value === "value" ? "#" : (presets[e.target.value]?.topics ?? ["#"]).join("\n"));
            }}
            style={{ width: "100%" }}
          >
            {Object.entries(presets).map(([k, p]) => (
              <option key={k} value={k}>
                {p.label}
              </option>
            ))}
          </select>
          <span className="small muted">{presets[preset]?.about}</span>
        </label>
        <label style={{ display: "block", marginTop: 8 }}>
          <span className="muted" data-tip="what to listen to, one a line. # is everything devices publish">
            Topics
          </span>
          <textarea rows={2} className="mono" value={topics} onChange={(e) => setTopics(e.target.value)} style={{ width: "100%" }} />
        </label>
        <div className="row" style={{ marginTop: 14, gap: 6 }}>
          <button className="primary" type="submit" disabled={busy || !/^[a-z0-9][a-z0-9-]*$/.test(code.trim().toLowerCase())}>
            Add
          </button>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
}

export function MqttBrokerTool({ onDone }: { onDone: () => void }) {
  const me = useMe();
  const admin = can(me, "admin");
  const [b, setB] = useState<Broker | null>(null);
  const [presets, setPresets] = useState<Record<string, MqttPreset>>({});
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<{ editing: BrokerLogin | null } | null>(null);
  const [listen, setListen] = useState(false);
  const [made, setMade] = useState<{ name: string; password: string; topics: string[] } | null>(null);
  const [where, setWhere] = useState<{ port: string; cert: string; key: string } | null>(null);

  const load = useCallback(() => {
    brokerApi
      .get()
      .then(setB)
      .catch((e) => setErr((e as Error).message));
  }, []);
  useEffect(() => {
    load();
    mqttApi
      .sources()
      .then((r) => setPresets(r.presets))
      .catch(() => undefined);
    const t = window.setInterval(load, 5000);
    return () => window.clearInterval(t);
  }, [load]);

  async function act(what: () => Promise<{ problems: string[]; password?: string | null; name?: string; topics?: string[] }>) {
    setBusy(true);
    setErr(null);
    try {
      const r = await what();
      if (r.problems.length) setErr(r.problems.join("; "));
      else if (r.password && r.name) setMade({ name: r.name, password: r.password, topics: r.topics ?? [] });
      load();
      return !r.problems.length;
    } catch (x) {
      setErr((x as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (b === null)
    return (
      <div className="panel" style={{ padding: "12px 16px" }}>
        {err ? <div className="err">{err}</div> : <Loading />}
      </div>
    );
  const pill = PILL[b.status];
  return (
    <div style={{ overflow: "auto", minHeight: 0 }}>
      <div className="panel" style={{ padding: "12px 16px" }}>
        <h2 style={{ marginTop: 0 }}>Plenum's broker</h2>
        <p className="muted" style={{ marginTop: 0 }}>
          For devices that can publish over MQTT at a site with no broker of its own. Plenum runs a standard Mosquitto, gives each device a login, and listens to it like any MQTT source. A site that already has
          a broker does not need this: add that broker under Sources.
        </p>
        {err ? <div className="err">{err}</div> : null}
        <div className="row" style={{ gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <span className={"pill " + pill[0]} data-tip={pill[2]}>
            {pill[1]}
          </span>
          {b.status === "running" ? (
            <span>
              Devices connect to <span className="mono">{window.location.hostname}</span>, port <span className="mono">{b.port}</span>
              {b.version ? <span className="muted"> · Mosquitto {b.version}</span> : null}
            </span>
          ) : null}
          {b.enabled && !b.tls ? (
            <span className="pill status" data-tip="logins and messages cross the network in the clear: for a network you trust. Change… sets a certificate">
              not encrypted
            </span>
          ) : null}
          {admin ? (
            <>
              <button className={b.enabled ? "small" : "primary"} disabled={busy} onClick={() => void act(() => brokerApi.set({ enabled: !b.enabled }))}>
                {b.enabled ? "Switch off" : "Switch on"}
              </button>
              <button className="small" disabled={busy} onClick={() => setWhere({ port: String(b.port), cert: b.cert_file ?? "", key: b.key_file ?? "" })}>
                Change…
              </button>
            </>
          ) : null}
        </div>
        {b.error ? <div className="err" style={{ marginTop: 8 }}>{b.error}</div> : null}
        {b.enabled ? (
          <p style={{ marginBottom: 0 }}>
            {b.source ? (
              <>
                The MQTT source <span className="mono">{b.source}</span> listens to it{b.status === "running" ? (b.reader_connected ? " and is connected." : ", and is not connected yet.") : "."}
              </>
            ) : (
              <>
                Nothing listens to it yet, so what devices publish is not read.{" "}
                {admin ? (
                  <button className="small" onClick={() => setListen(true)}>
                    Listen to it…
                  </button>
                ) : null}
              </>
            )}
          </p>
        ) : null}
      </div>

      <div className="panel" style={{ padding: "12px 16px", marginTop: 10 }}>
        <h2 style={{ marginTop: 0 }}>Device logins</h2>
        <p className="muted" style={{ marginTop: 0 }}>One for each device, gateway or system that publishes. A login may publish to its own topics and read nothing.</p>
        {b.logins.length === 0 ? (
          <p className="muted">No login yet.</p>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="checks thin" style={{ width: "100%" }}>
              <thead>
                <tr>
                  <th>login</th>
                  <th data-tip="the topics it may publish to">may publish to</th>
                  <th data-tip="whether it is connected to the broker now, as the broker's log says">connected</th>
                  <th data-tip="when it last connected or left">last seen</th>
                  {admin ? <th /> : null}
                </tr>
              </thead>
              <tbody>
                {b.logins.map((l) => (
                  <tr key={l.name} className={l.enabled ? "" : "off"}>
                    <td>
                      <span className="mono">{l.name}</span>
                      {l.note ? <div className="small muted">{l.note}</div> : null}
                    </td>
                    <td className="mono small" style={{ wordBreak: "break-all" }}>
                      {l.topics.join(", ")}
                    </td>
                    <td>
                      {!l.enabled ? (
                        <span className="pill status">off</span>
                      ) : l.connected ? (
                        <span className="pill ok" data-tip={l.address ? `from ${l.address}` + (l.clients > 1 ? `, ${l.clients} connections` : "") : undefined}>
                          connected
                        </span>
                      ) : (
                        <span className="muted">no</span>
                      )}
                    </td>
                    <td className="muted">{l.last_seen ? ago(l.last_seen) : "not yet"}</td>
                    {admin ? (
                      <td>
                        <span className="row" style={{ gap: 6 }}>
                          <button className="small" onClick={() => setForm({ editing: l })}>
                            Edit…
                          </button>
                          <button
                            className="small"
                            data-tip="a new password for this login. The one the device has stops working"
                            onClick={() => {
                              if (window.confirm(`Make a new password for ${l.name}? The device stops sending until it is given the new one.`)) void act(() => brokerApi.setLogin(l.name, { new_password: true }));
                            }}
                          >
                            New password…
                          </button>
                          <button
                            className="small"
                            onClick={() => {
                              if (window.confirm(`Remove the login ${l.name}? The broker turns the device away. What it sent stays.`)) void act(() => brokerApi.setLogin(l.name, { remove: true }));
                            }}
                          >
                            Remove…
                          </button>
                        </span>
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {admin ? (
          <div className="row" style={{ marginTop: 12 }}>
            <button className="primary" onClick={() => setForm({ editing: null })}>
              Add a device login…
            </button>
          </div>
        ) : null}
        <p className="muted small" style={{ marginTop: 10 }}>
          Mosquitto has to be installed on the Plenum host, once. Plenum starts it, writes its settings and stops it; nothing is edited by hand. The devices' values list themselves under Sources and are bound on Data
          integration.
        </p>
      </div>

      {where ? (
        <div className="modal-back">
          <form
            className="modal"
            style={{ maxWidth: 560, width: "100%" }}
            onSubmit={(e) => {
              e.preventDefault();
              void act(() => brokerApi.set({ port: Number(where.port), cert_file: where.cert.trim(), key_file: where.key.trim() })).then((ok) => ok && setWhere(null));
            }}
          >
            <h3>Where devices connect</h3>
            <label style={{ display: "block", marginTop: 8 }}>
              <span className="muted" data-tip="1883 is usual without encryption, 8883 with. A change starts the broker anew and devices reconnect">
                Port
              </span>
              <input value={where.port} onChange={(e) => setWhere({ ...where, port: e.target.value })} style={{ width: 100, display: "block" }} />
            </label>
            <label style={{ display: "block", marginTop: 8 }}>
              <span className="muted" data-tip="files on the Plenum host. With both, devices connect encrypted (TLS). Leave both empty for a plain connection on a network you trust">
                Certificate file and its key file
              </span>
              <input className="mono" placeholder="/etc/ssl/certs/plenum.crt" value={where.cert} onChange={(e) => setWhere({ ...where, cert: e.target.value })} style={{ width: "100%" }} />
              <input className="mono" placeholder="/etc/ssl/private/plenum.key" value={where.key} onChange={(e) => setWhere({ ...where, key: e.target.value })} style={{ width: "100%", marginTop: 4 }} />
            </label>
            <div className="row" style={{ marginTop: 14, gap: 6 }}>
              <button className="primary" type="submit" disabled={busy || !/^\d+$/.test(where.port)}>
                Save
              </button>
              <button type="button" onClick={() => setWhere(null)}>
                Cancel
              </button>
            </div>
          </form>
        </div>
      ) : null}
      {form ? (
        <LoginForm
          editing={form.editing}
          onClose={() => setForm(null)}
          onSaved={(p) => {
            setForm(null);
            if (p) setMade(p);
            load();
          }}
        />
      ) : null}
      {listen ? (
        <ListenForm
          presets={presets}
          onClose={() => setListen(false)}
          onSaved={() => {
            setListen(false);
            load();
            onDone();
          }}
        />
      ) : null}
      {made ? <Password made={{ ...made, port: b.port, tls: b.tls }} onClose={() => setMade(null)} /> : null}
    </div>
  );
}
