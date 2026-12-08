import { useCallback, useEffect, useRef, useState } from "react";
import { diagnosticsApi, type DiagBlock, type DiagChart, type DiagLine, type DiagView, type Diagnostics as Report } from "../api";
import Alerts from "../Alerts";
import { can, useMe } from "../auth";
import { Empty, Loading } from "../States";

// Diagnostics (0.24.0, docs/diagnostics.md): how the install is keeping up.
// The server words every figure; this page lays them out and draws the
// charts. It asks when it is opened, when the view is switched and on
// Refresh, never on a timer: every ask counts as activity, and a timer
// would keep a forgotten tab signed in for good.

const VIEW_KEY = "plenum.diagnostics.view";
export const DIAGNOSTICS_CHANGED = "plenum-diagnostics-changed";

function value(v: number, unit: string): string {
  if (unit === "%") return `${v.toFixed(v < 10 ? 1 : 0)}%`;
  if (unit === "bytes") {
    const steps = ["B", "KB", "MB", "GB", "TB"];
    let n = v;
    let i = 0;
    while (n >= 1024 && i < steps.length - 1) {
      n /= 1024;
      i += 1;
    }
    return `${n.toFixed(i < 2 ? 0 : 1)} ${steps[i]}`;
  }
  if (unit === "seconds") {
    if (v < 1) return `${Math.round(v * 1000)} ms`;
    if (v < 120) return `${v.toFixed(v < 10 ? 1 : 0)} s`;
    if (v < 5400) return `${Math.round(v / 60)} min`;
    if (v < 129600) return `${(v / 3600).toFixed(1)} h`;
    return `${(v / 86400).toFixed(1)} d`;
  }
  return Math.round(v).toLocaleString();
}

function when(t: number, view: DiagView, long = false): string {
  const d = new Date(t);
  if (view === "long") return `week of ${d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: long ? "numeric" : undefined, timeZone: "UTC" })}`;
  return d.toLocaleString(undefined, long ? { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" } : { weekday: "short", hour: "numeric", minute: "2-digit" });
}

// A round number at or above v for the top of a chart: 1, 2 or 5 times a
// power of ten, in the unit the figure is read in (bytes go by 1024).
function roundTop(v: number, unit: string): number {
  if (!(v > 0)) return 1;
  let scale = 1;
  if (unit === "bytes") while (v / scale >= 1024) scale *= 1024;
  else if (unit === "seconds" && v >= 120) scale = v < 5400 ? 60 : v < 129600 ? 3600 : 86400;
  const n = v / scale;
  const pow = 10 ** Math.floor(Math.log10(n));
  const step = [1, 2, 5, 10].find((m) => m * pow >= n) ?? 10;
  return step * pow * scale;
}

const W = 460;
const H = 104;
const PAD = { l: 8, r: 8, t: 14, b: 18 };

// One figure over time: a line, its warning line, and the value under the
// pointer. One series a chart, so its title names it and there is no legend.
function Chart({ chart, view }: { chart: DiagChart; view: DiagView }) {
  const [at, setAt] = useState<number | null>(null);
  const box = useRef<SVGSVGElement | null>(null);
  const pts = chart.points.map(([t, v]) => [Date.parse(t), v] as [number, number]);
  // a line needs a few figures: until then say so, not an empty frame (0.24.1)
  if (pts.length < 3) {
    const since =
      pts.length === 0
        ? null
        : view === "long"
          ? new Date(pts[0][0]).toLocaleDateString([], { month: "short", day: "numeric" })
          : new Date(pts[0][0]).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const text =
      since === null
        ? "Nothing kept yet"
        : view === "long"
          ? `Collecting since the week of ${since}. One value a week: a line after three.`
          : `Collecting since ${since}. A line appears after about fifteen minutes.`;
    return (
      <div className="diag-chart diag-none" role="img" aria-label={`${chart.label}: ${text}`}>
        {text}
      </div>
    );
  }
  const t0 = pts[0][0];
  const t1 = pts.length > 1 ? pts[pts.length - 1][0] : t0 + 1;
  const most = Math.max(...pts.map((p) => p[1]), chart.line ?? 0);
  const top = chart.top ?? roundTop(most * 1.05, chart.unit);
  const x = (t: number) => PAD.l + ((t - t0) / (t1 - t0)) * (W - PAD.l - PAD.r);
  const y = (v: number) => H - PAD.b - (Math.min(v, top) / top) * (H - PAD.t - PAD.b);
  // a stretch with nothing kept is a gap, not a line drawn across it
  const gaps = pts.slice(1).map((p, i) => p[0] - pts[i][0]);
  const usual = gaps.length ? [...gaps].sort((a, b) => a - b)[Math.floor(gaps.length / 2)] : 0;
  const runs: [number, number][][] = [];
  pts.forEach((p, i) => {
    if (i === 0 || (usual > 0 && p[0] - pts[i - 1][0] > usual * 3.5)) runs.push([]);
    runs[runs.length - 1].push(p);
  });
  const path = (run: [number, number][]) => run.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(" ");
  const base = H - PAD.b;
  const hover = at === null ? null : pts[at];
  const move = (e: React.PointerEvent) => {
    const r = box.current?.getBoundingClientRect();
    if (!r || !r.width) return;
    const t = t0 + (((e.clientX - r.left) / r.width) * W - PAD.l) / (W - PAD.l - PAD.r) * (t1 - t0);
    let best = 0;
    pts.forEach((p, i) => {
      if (Math.abs(p[0] - t) < Math.abs(pts[best][0] - t)) best = i;
    });
    setAt(best);
  };
  const over = chart.line !== null && chart.line <= top;
  return (
    <div className="diag-chart">
      <svg
        ref={box}
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${chart.label} over time, latest ${value(pts[pts.length - 1][1], chart.unit)}`}
        onPointerMove={move}
        onPointerLeave={() => setAt(null)}
      >
        <line className="diag-axis" x1={PAD.l} x2={W - PAD.r} y1={base} y2={base} />
        <line className="diag-grid" x1={PAD.l} x2={W - PAD.r} y1={y(top)} y2={y(top)} />
        {runs.map((run, i) =>
          run.length > 1 ? (
            <g key={i}>
              <path className="diag-area" d={`${path(run)} L${x(run[run.length - 1][0]).toFixed(1)},${base} L${x(run[0][0]).toFixed(1)},${base} Z`} />
              <path className="diag-line" d={path(run)} />
            </g>
          ) : (
            <circle key={i} className="diag-dot" cx={x(run[0][0])} cy={y(run[0][1])} r={3} />
          ),
        )}
        {over ? (
          <>
            <line className="diag-warnline" x1={PAD.l} x2={W - PAD.r} y1={y(chart.line as number)} y2={y(chart.line as number)} />
            <text className="diag-warntext" x={W - PAD.r} y={y(chart.line as number) - 3} textAnchor="end">
              warns at {value(chart.line as number, chart.unit)}
            </text>
          </>
        ) : null}
        <text className="diag-tick" x={PAD.l} y={10}>
          {value(top, chart.unit)}
        </text>
        <text className="diag-tick" x={PAD.l} y={H - 4}>
          {when(t0, view)}
        </text>
        <text className="diag-tick" x={W - PAD.r} y={H - 4} textAnchor="end">
          {when(t1, view)}
        </text>
        {hover ? (
          <>
            <line className="diag-cursor" x1={x(hover[0])} x2={x(hover[0])} y1={PAD.t} y2={base} />
            <circle className="diag-dot" cx={x(hover[0])} cy={y(hover[1])} r={4} />
          </>
        ) : null}
      </svg>
      <div className="diag-read" aria-live="off">
        {hover ? (
          <>
            <b>{value(hover[1], chart.unit)}</b> {when(hover[0], view, true)}
          </>
        ) : (
          <span className="muted">{chart.label}</span>
        )}
      </div>
    </div>
  );
}

function Block({ b, view }: { b: DiagBlock; view: DiagView }) {
  if (b.table)
    return b.table.rows.length ? (
      <table className="checks diag-table">
        <thead>
          <tr>
            {b.table.columns.map((c, i) => (
              <th key={c} className={i ? "num" : undefined}>
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {b.table.rows.map((row) => (
            <tr key={row[0]}>
              {row.map((cell, i) => (
                <td key={i} className={i ? "num" : "mono"}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    ) : (
      <Empty>No route has been timed yet. Times are kept while Plenum is used.</Empty>
    );
  return (
    <div className="diag-block">
      <div className="diag-figures">
        {b.title ? <h4>{b.title}</h4> : null}
        <dl>
          {b.rows.map((r) => (
            <div key={r.label} className={r.warn ? "diag-warn" : undefined}>
              <dt>{r.label}</dt>
              <dd>
                {r.warn ? <span className="pill advisory">warning</span> : null} {r.text}
              </dd>
            </div>
          ))}
        </dl>
        {b.note ? <p className="muted small">{b.note}</p> : null}
      </div>
      {b.chart ? <Chart chart={b.chart} view={view} /> : null}
    </div>
  );
}

function Lines({ lines, onSaved }: { lines: DiagLine[]; onSaved: () => void }) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const save = (key: string, v: number | null) =>
    diagnosticsApi
      .setLine(key, v)
      .then((r) => {
        if (!r.ok) return setMsg({ ok: false, text: r.problems.join("; ") });
        setDraft((d) => ({ ...d, [key]: "" }));
        setMsg({ ok: true, text: "Saved." });
        onSaved();
      })
      .catch((e) => setMsg({ ok: false, text: e.message }));
  return (
    <section className="panel diag-section" id="lines">
      <h2>Warning lines</h2>
      <p className="muted small">
        What is past its line is a warning, here and on Home, for as long as it is. A warning goes away by itself; there is nothing to acknowledge. A job's line is the time between its own runs and is not set here.
      </p>
      <table className="checks diag-lines">
        <tbody>
          {lines.map((l) => {
            const typed = draft[l.key] ?? "";
            return (
              <tr key={l.key}>
                <td>{l.label}</td>
                <td className="num">
                  <input
                    type="number"
                    aria-label={l.label}
                    value={typed === "" ? l.value : typed}
                    onChange={(e) => setDraft((d) => ({ ...d, [l.key]: e.target.value }))}
                  />{" "}
                  {l.unit}
                </td>
                <td>
                  <button className="small" disabled={typed === "" || Number.isNaN(Number(typed))} onClick={() => void save(l.key, Number(typed))}>
                    Save
                  </button>{" "}
                  {l.value !== l.default ? (
                    <button className="small" onClick={() => void save(l.key, null)} title={`Plenum's own: ${l.default} ${l.unit}`}>
                      Reset to {l.default}
                    </button>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {msg ? <div className={msg.ok ? "muted small" : "err"}>{msg.text}</div> : null}
    </section>
  );
}

export default function Diagnostics() {
  const me = useMe();
  const admin = can(me, "admin");
  const [view, setViewState] = useState<DiagView>(() => (localStorage.getItem(VIEW_KEY) === "long" ? "long" : "recent"));
  const [r, setR] = useState<Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(
    (v: DiagView) => {
      if (!admin) return;
      setBusy(true);
      diagnosticsApi
        .read(v)
        .then((got) => {
          setErr(null);
          setR(got);
          window.dispatchEvent(new Event(DIAGNOSTICS_CHANGED)); // the mark in the menu
        })
        .catch((e) => setErr(e.message))
        .finally(() => setBusy(false));
    },
    [admin],
  );
  useEffect(() => load(view), [load, view]);
  const setView = (v: DiagView) => {
    localStorage.setItem(VIEW_KEY, v);
    setViewState(v);
  };
  if (!admin) return <Empty>Diagnostics is for admins: it names this install's hosts, versions and disks.</Empty>;
  if (err && !r) return <div className="err">{err}</div>;
  if (!r) return <Loading />;
  const points: DiagChart = { label: "Points in the model", unit: "count", points: r.size, line: null, top: null };
  return (
    <div className="diag">
      <div className="diag-head">
        <h1>Diagnostics</h1>
        <div className="seg" role="group" aria-label="view">
          <button className={view === "recent" ? "active" : undefined} aria-pressed={view === "recent"} onClick={() => setView("recent")}>
            Recent
          </button>
          <button className={view === "long" ? "active" : undefined} aria-pressed={view === "long"} onClick={() => setView("long")}>
            Long term
          </button>
        </div>
        <button className="small" disabled={busy} onClick={() => load(view)}>
          Refresh
        </button>
        <span className="muted small">
          {view === "recent" ? "The last 24 hours, a value every five minutes." : "A value a week, since Plenum began keeping them."} As of {new Date(r.at).toLocaleTimeString()}.
        </span>
      </div>
      {err ? <div className="err">{err}</div> : null}
      {r.collected_at === null ? (
        <div className="diag-notice" role="status">
          No figures have been taken in the last five minutes. Plenum takes them once a minute while its web service runs; just after a start or an upgrade the first are a minute away.
        </div>
      ) : null}
      {r.warnings.length ? (
        <div className="diag-warnings" role="status">
          <b>
            {r.warnings.length} {r.warnings.length === 1 ? "warning" : "warnings"}
          </b>
          <ul>
            {r.warnings.map((w) => (
              <li key={w.id}>{w.text.charAt(0).toUpperCase() + w.text.slice(1)}</li>
            ))}
          </ul>
        </div>
      ) : (
        <div className="diag-fine" role="status">
          No warnings: nothing is past its line.
        </div>
      )}
      {view === "long" ? (
        <section className="panel diag-section diag-size">
          <div className="diag-block">
            <div className="diag-figures">
              <h4>Points in the model, over the same weeks</h4>
              <p className="muted small">
                Read each chart below against this one. Work that grows in step with the points is healthy; work that grows faster is the early warning.
              </p>
            </div>
            <Chart chart={points} view={view} />
          </div>
        </section>
      ) : null}
      {r.sections.map((s) => (
        <section key={s.id} className="panel diag-section" id={s.id}>
          <h2>{s.title}</h2>
          {s.note ? <p className="muted small">{s.note}</p> : null}
          {s.groups.map((g, i) => (
            <div key={g.title ?? i} className="diag-group">
              {g.title ? (
                <h3>
                  {g.title} {g.warn ? <span className="pill advisory">warning</span> : null}
                </h3>
              ) : null}
              {g.note ? <p className="muted small">{g.note}</p> : null}
              {g.blocks.map((b, j) => (
                <Block key={b.title ?? j} b={b} view={view} />
              ))}
            </div>
          ))}
        </section>
      ))}
      <Lines lines={r.lines} onSaved={() => load(view)} />
      <Alerts />
    </div>
  );
}
