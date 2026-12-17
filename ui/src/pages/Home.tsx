import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ASK_AGENT, CHANGED, api, diagnosticsApi, type DiagWarning, type HomeAttention, type HomeBuilding, type HomeResult } from "../api";
import { can, useMe } from "../auth";
import { Loading } from "../States";
import { BuildingCode } from "../BuildingCode";

// Home (0.17.5): where every building stands. Plenum does two things, builds
// the model and brings in point data, so the page is laid out in those two.
// Every figure is one another page already shows; the explaining is in the
// Help button.

// The same switch as Spatial's tree, and the same remembered choice: hidden
// buildings stay out of the table until it is on (0.17.6).
const SHOW_HIDDEN_KEY = "plenum.tree.showHidden";

const PUBLISHED: Record<HomeBuilding["published"], [string, string]> = {
  never: ["nothing to publish", "pill"],
  unpublished: ["needs publishing", "pill advisory"],
  changed: ["changes to publish", "pill advisory"],
  current: ["up to date", "pill ok"],
};

function ago(iso: string | null) {
  if (!iso) return null;
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 120) return "just now";
  if (s < 7200) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

function Count({ n, to }: { n: number; to: string }) {
  return n ? <Link to={to}>{n.toLocaleString()}</Link> : <span className="muted">—</span>;
}

function Stat({ n, label }: { n: number; label: string }) {
  return (
    <div className="stat">
      <b>{n.toLocaleString()}</b>
      <span>{label}</span>
    </div>
  );
}

function Ask() {
  const [text, setText] = useState("");
  const ask = (e: React.FormEvent) => {
    e.preventDefault();
    const t = text.trim();
    if (!t) return;
    window.dispatchEvent(new CustomEvent(ASK_AGENT, { detail: t }));
    setText("");
  };
  return (
    <form className="home-ask" onSubmit={ask}>
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Ask the agent: where are we, what is left, or what to build next"
        aria-label="ask the agent"
      />
      <button className="primary" disabled={!text.trim()}>
        Ask
      </button>
    </form>
  );
}

function Row({ b }: { b: HomeBuilding }) {
  const [word, cls] = PUBLISHED[b.published];
  const last = ago(b.last_sample_at);
  // a synced point is judged by when its source last made contact, not by
  // its newest sample, which carries the source's own (possibly late) time
  const synced = ago(b.synced_at);
  return (
    <tr className={b.hidden ? "dim" : undefined}>
      <td>
        <b>{b.name}</b>
        {b.code ? <> <BuildingCode code={b.code} /></> : null}
        {b.site ? <div className="muted small">{b.site}</div> : null}
      </td>
      <td className="num grp">
        <Count n={b.spatial} to="/tree" />
      </td>
      <td className="num">
        <Count n={b.mechanical} to="/mechanical" />
      </td>
      <td className="num">
        <Count n={b.utilities} to="/utilities" />
      </td>
      <td className="num grp">
        {b.points ? (
          <Link to="/mechanical">
            {b.bound.toLocaleString()} of {b.points.toLocaleString()}
          </Link>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
      <td className="num">
        {b.devices ? (
          <Link to="/datasources">
            {b.devices.toLocaleString()}
            {b.devices_failing ? <span className="err-inline"> · {b.devices_failing} failing</span> : null}
          </Link>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
      <td>
        {b.devices ? (
          <span className={"pill " + (b.sampling ? "ok" : last ? "blocking" : "")}>
            {b.sampling ? `sampling · ${last}` : last ? `stopped · ${last}` : "not sampling"}
          </span>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
      <td>
        {b.synced ? (
          <Link to="/datasources">
            <span className={"pill " + (b.syncing ? "ok" : synced ? "blocking" : "")}>
              {b.syncing ? `synced · ${synced}` : synced ? `out of touch · ${synced}` : "not in touch yet"}
            </span>
            <div className="muted small">
              {b.synced.toLocaleString()} {b.synced === 1 ? "point" : "points"}
              {b.sync_sources > 1 ? ` · ${b.sync_sources} sources` : ""}
            </div>
          </Link>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
      <td className="grp">
        <Link to="/publish" className={cls}>
          {word}
        </Link>
      </td>
    </tr>
  );
}

function Attention({ title, items }: { title: string; items: HomeAttention[] }) {
  return (
    <div className="panel home-attn">
      <h2>{title}</h2>
      {items.length ? (
        <ul>
          {items.map((a) => (
            <li key={a.text}>
              <span className={"pill " + (a.blocking ? "blocking" : "advisory")}>{a.count.toLocaleString()}</span>
              <div>
                {a.page ? <Link to={a.page}>{a.text}</Link> : a.text}
                {a.detail ? <div className="muted small">{a.detail}</div> : null}
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <div className="muted">Nothing.</div>
      )}
    </div>
  );
}

function Start({ owner, operator }: { owner: string | null; operator: boolean }) {
  return (
    <div className="panel home-start">
      <h2>Start here</h2>
      <ol>
        <li className={owner ? "done" : undefined}>
          Name the owner in <Link to="/settings">Settings</Link>.
        </li>
        <li>
          Add a site and a building in <Link to="/tree">Spatial</Link>
          {operator ? ", or drop a file of buildings, floors or rooms into the agent" : ""}.
        </li>
        <li>
          Add devices in <Link to="/datasources">Data sources</Link>.
        </li>
        <li>
          Build the equipment and bind its points in <Link to="/mechanical">Mechanical</Link>.
        </li>
      </ol>
    </div>
  );
}

export default function Home() {
  const me = useMe();
  const operator = can(me, "operator");
  const [h, setH] = useState<HomeResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // an admin is told here when the install itself wants a look (Diagnostics, 0.24.0)
  const admin = can(me, "admin");
  const [warnings, setWarnings] = useState<DiagWarning[]>([]);
  useEffect(() => {
    if (!admin) return;
    diagnosticsApi
      .warnings()
      .then((r) => setWarnings(r.warnings))
      .catch(() => undefined);
  }, [admin]);
  const [showHidden, setShowHiddenState] = useState(() => localStorage.getItem(SHOW_HIDDEN_KEY) === "1");
  const setShowHidden = (v: boolean) => {
    localStorage.setItem(SHOW_HIDDEN_KEY, v ? "1" : "0");
    setShowHiddenState(v);
  };
  useEffect(() => {
    const load = () =>
      api
        .home()
        .then((r) => {
          setErr(null);
          setH(r);
        })
        .catch((e) => setErr(e.message));
    load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, []);
  if (err && !h) return <div className="err">{err}</div>;
  if (!h) return <Loading />;
  const t = h.totals;
  const hiddenCount = h.buildings.filter((b) => b.hidden).length;
  const shown = showHidden ? h.buildings : h.buildings.filter((b) => !b.hidden);
  const rooms = shown.reduce((n, b) => n + b.spatial, 0);
  const model = h.attention.filter((a) => a.about === "model");
  const points = h.attention.filter((a) => a.about === "point data");
  return (
    <div className="home">
      <h1>{h.owner ?? "Home"}</h1>
      <div className="home-stats">
        <Stat n={t.sites} label={t.sites === 1 ? "site" : "sites"} />
        <Stat n={shown.length} label={shown.length === 1 ? "building" : "buildings"} />
        <Stat n={rooms} label="floors and rooms" />
        <Stat n={t.points} label={t.points === 1 ? "point" : "points"} />
        <Stat n={t.devices} label={t.devices === 1 ? "device" : "devices"} />
        {t.sync_sources ? <Stat n={t.sync_sources} label={t.sync_sources === 1 ? "sync source" : "sync sources"} /> : null}
      </div>
      {warnings.length ? (
        <div className="home-warning" role="status">
          <b>
            {warnings.length} diagnostics {warnings.length === 1 ? "warning" : "warnings"}
          </b>
          <span>
            {warnings[0].text.charAt(0).toUpperCase() + warnings[0].text.slice(1)}
            {warnings.length > 1 ? `, and ${warnings.length - 1} more` : ""}.
          </span>
          <Link to="/diagnostics">Open Diagnostics</Link>
        </div>
      ) : null}
      {operator ? <Ask /> : null}
      {err ? <div className="err">{err}</div> : null}
      {h.buildings.length === 0 ? (
        <Start owner={h.owner} operator={operator} />
      ) : (
        <>
          {hiddenCount ? (
            <div className="row">
              <label
                className="switch"
                data-tip="hidden buildings stay in the model and are published; they are only kept out of view"
              >
                <input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} />
                Show hidden ({hiddenCount})
              </label>
            </div>
          ) : null}
        <div className="panel home-table">
          <table className="checks">
            <thead>
              <tr className="home-groups">
                <th />
                <th colSpan={3} className="grp">
                  Model
                </th>
                <th colSpan={4} className="grp">
                  Point data
                </th>
                <th className="grp" />
              </tr>
              <tr>
                <th>building</th>
                <th className="num grp">spatial</th>
                <th className="num">mechanical</th>
                <th className="num">utilities</th>
                <th className="num grp">points bound</th>
                <th className="num">devices</th>
                <th>sampling</th>
                <th>synced</th>
                <th className="grp">published</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((b) => (
                <Row key={b.id} b={b} />
              ))}
            </tbody>
          </table>
        </div>
        </>
      )}
      {operator && h.buildings.length ? (
        <>
          <h2 className="home-h">Needs attention</h2>
          <div className="home-cols">
            <Attention title="Model" items={model} />
            <Attention title="Point data" items={points} />
          </div>
        </>
      ) : null}
      <div className="home-system muted small">
        {h.nodes.length ? (
          h.nodes.map((n) => (
            <span key={n.code}>
              node {n.code}: {n.last_sample_at ? `last sample ${ago(n.last_sample_at)}` : "no samples yet"}
            </span>
          ))
        ) : (
          <span>no node yet</span>
        )}
        <span>analytics store: {h.store_configured ? "set up" : "not set up"}</span>
        <span>Plenum {h.version}</span>
      </div>
    </div>
  );
}
