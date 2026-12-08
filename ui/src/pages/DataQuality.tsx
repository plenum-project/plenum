import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { trendsLink } from "../trendsLink";
import { SplitPanes } from "../Split";
import { BuildingScope } from "../BuildingScope";
import { Empty, Loading } from "../States";
import { useMe, can } from "../auth";
import {
  api,
  qualityApi,
  utc,
  type Health,
  type QualityCorrection,
  type QualityDevice,
  type QualityFinding,
  type QualityFindings,
  type QualityGroup,
  type QualityOutcome,
  type QualityPreview,
  type QualitySeries,
} from "../api";

// Data quality (0.20.0, docs/data-quality.md): what Plenum's checks found in
// a building's samples, by device, and the samples themselves on a graph.
// 0.20.3: a person says what happens to a finding (fix at the source,
// exclude, not a problem). 0.20.5: a finding that is over can be filled by a
// way seen on the graph first, or excluded; both change samples in the
// store, keep what was measured, and can be undone (History).

const SCOPE_KEY = "plenum.quality.building";
// utility first: a meter's data is what an owner is billed and judged on
const AREAS: ["utility" | "mechanical", string][] = [
  ["utility", "Utility"],
  ["mechanical", "Mechanical"],
];
const KINDS: [string, string][] = [
  ["", "Every check"],
  ["missing", "Missing"],
  ["flatline", "Flatline"],
  ["range", "Out of range"],
  ["spike", "Spike"],
  ["counter", "Counter fault"],
  ["custom", "Custom check"],
];
// which findings are listed; the first is what still wants a person
const SHOWN: [string, string][] = [
  ["", "To decide or being fixed"],
  ["open", "To decide"],
  ["source", "Fix at the source"],
  ["fill", "Filled"],
  ["exclude", "Excluded"],
  ["dismiss", "Not a problem"],
  ["all", "Every outcome"],
];
const OUTCOMES: [QualityOutcome, string, string][] = [
  ["source", "Fix at the source", "the sensor, the controller or the network is at fault. The finding stays listed while it goes on and closes when the data comes back good. Nothing in the store changes"],
  ["exclude", "Exclude", "the data is wrong and is not to be estimated. Its samples in the store lose their value and are marked excluded; what was measured is kept, and it can be undone"],
  ["dismiss", "Not a problem", "the reading is real. The finding leaves the list and no longer counts against the device's health"],
];
const outcomeWords = (o: string | null) =>
  o === "mixed" ? "Decided in part" : o === "fill" ? "Filled" : o === "exclude" ? "Excluded" : (OUTCOMES.find((x) => x[0] === o)?.[1] ?? "");

function OutcomePill({ outcome }: { outcome: string | null }) {
  if (!outcome) return null;
  return <span className={"pill q-outcome " + outcome}>{outcomeWords(outcome)}</span>;
}

// What happens to one finding, or to several decided together (a line of
// many points, an outage). Always a person's: Plenum suggests nothing.
function Decide({
  ids,
  kind,
  outcome,
  by,
  at,
  note,
  going = false,
  method,
  onDone,
}: {
  ids: string[];
  kind: string;
  outcome: string | null;
  going?: boolean; // still going on: it has no end to exclude to yet
  method?: string | null;
  by?: string | null;
  at?: string | null;
  note?: string | null;
  onDone: () => void;
}) {
  const [why, setWhy] = useState("");
  const [again, setAgain] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    setWhy("");
    setAgain(false);
    setMsg(null);
    setErr(null);
  }, [ids.join(",")]);
  const stored = outcome === "fill" || outcome === "exclude"; // it changed samples in the store
  async function say(o: QualityOutcome | "open") {
    if (o === "exclude" && !window.confirm("Exclude this range? Its samples in the store lose their value and are marked excluded. What was measured is kept, and it can be undone.")) return;
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await qualityApi.decide(ids, o, why || undefined, o === "dismiss" && again);
      if (r.problems.length) setErr(r.problems[0]);
      else {
        setMsg([...r.rules.map((x) => x + ", from the next run."), r.note].filter(Boolean).join(" ") || null);
        onDone();
      }
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const many = ids.length > 1 ? ` all ${ids.length}` : "";
  return (
    <div className="q-decide">
      {outcome && outcome !== "mixed" ? (
        <div className="row">
          <OutcomePill outcome={outcome} />
          <span className="muted">
            {method ? `${method} · ` : ""}
            {by ? `by ${by}` : ""}
            {at ? ` · ${when(at)}` : ""}
            {note ? ` · ${note}` : ""}
          </span>
          <button
            className="small"
            disabled={busy}
            onClick={() => void say("open")}
            data-tip={stored ? "put the measured samples back in the store, and the finding back with those nobody has decided" : "put it back with the findings nobody has decided"}
          >
            {stored ? "Undo" : "Take back"}
          </button>
        </div>
      ) : (
        <>
          <div className="row">
            <span className="muted">Decide{many}:</span>
            {OUTCOMES.map(([o, label, tip]) => (
              <button
                key={o}
                className="small"
                disabled={busy || (o === "exclude" && (kind === "missing" || going))}
                data-tip={
                  o !== "exclude" ? tip : kind === "missing" ? "a missing finding has no samples to exclude" : going ? "still going on: it can be excluded when the data comes back good" : tip
                }
                onClick={() => void say(o)}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="row">
            <input className="small q-why" placeholder="Why (optional)" value={why} onChange={(e) => setWhy(e.target.value)} aria-label="why" />
            <label className="muted" data-tip="with Not a problem: turn this check off for the point, as a sensitivity rule (Settings), so it is not raised again">
              <input type="checkbox" checked={again} onChange={(e) => setAgain(e.target.checked)} /> Do not raise it again
            </label>
          </div>
        </>
      )}
      {msg ? <div className="muted q-note">{msg}</div> : null}
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

const SPANS: [string, string][] = [
  ["7", "Last 7 days"],
  ["30", "Last 30 days"],
  ["all", "Everything found"],
];

const when = (t: string) =>
  utc(t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

export function HealthMark({ h, short = false }: { h: Health; short?: boolean }) {
  const none = h.delivery === null;
  const tip = none
    ? "no samples were due from this device in the last 7 days"
    : `the last ${h.days} days: ${h.received.toLocaleString()} of ${h.expected.toLocaleString()} samples due arrived` +
      (h.data === null ? "" : `; ${h.flagged.toLocaleString()} of them are inside a finding`);
  return (
    <span className="health" data-tip={tip}>
      <span className={"health-dot " + h.colour} aria-label={h.colour} />
      {none ? (
        <span className="muted">nothing due</span>
      ) : (
        <span>
          {short ? "" : "Delivery "}
          {h.delivery}% · {short ? "" : "Data "}
          {h.data === null ? "–" : h.data + "%"}
        </span>
      )}
    </span>
  );
}

function span(g: { started_at: string; ended_at: string | null }) {
  if (!g.ended_at) return `since ${when(g.started_at)}`;
  return g.ended_at === g.started_at ? when(g.started_at) : `${when(g.started_at)} to ${when(g.ended_at)}`;
}

// The samples of one point around a finding. A plain SVG: a line, the bad
// ranges shaded, the lowest and highest value and the two ends of the range.
function Graph({ s, chosen, fill }: { s: QualitySeries; chosen: string; fill?: [string, number][] }) {
  const W = 720,
    H = 260,
    L = 56,
    R = 12,
    T = 12,
    B = 26;
  const t0 = utc(s.start).getTime(),
    t1 = utc(s.end).getTime();
  const pts = s.values.filter((v) => v[1] !== null) as [string, number, number | null, number | null][];
  if (!pts.length) return <Empty>No samples of this point in the store for this range.</Empty>;
  let lo = Infinity,
    hi = -Infinity;
  for (const [, v, a, b] of pts) {
    lo = Math.min(lo, a ?? v);
    hi = Math.max(hi, b ?? v);
  }
  // what a way to fill would put there is drawn too, so it must fit
  for (const [, v] of fill ?? []) {
    lo = Math.min(lo, v);
    hi = Math.max(hi, v);
  }
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const pad = (hi - lo) * 0.06;
  lo -= pad;
  hi += pad;
  const x = (t: number) => L + ((t - t0) / Math.max(t1 - t0, 1)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  // a gap in the samples is a gap in the line
  const gap = (s.bucket_s || 0) * 1000 * 2.5 || Infinity;
  let d = "";
  let last = -Infinity;
  for (const [ts, v] of pts) {
    const t = utc(ts).getTime();
    d += (t - last > gap ? "M" : "L") + x(t).toFixed(1) + " " + y(v).toFixed(1);
    last = t;
  }
  d = "M" + d.slice(1);
  const band = s.bucket_s
    ? pts.map(([ts, v, a, b]) => {
        const px = x(utc(ts).getTime());
        return <line key={ts} className="q-band" x1={px} x2={px} y1={y(a ?? v)} y2={y(b ?? v)} />;
      })
    : null;
  const num = (v: number) => (Math.abs(v) >= 1000 ? v.toFixed(0) : v.toPrecision(4).replace(/\.?0+$/, ""));
  return (
    <svg className="q-graph" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${s.point?.name ?? "point"} samples`}>
      {s.findings.map((f) => {
        const a = Math.max(utc(f.started_at).getTime(), t0);
        const b = Math.min(f.ended_at ? utc(f.ended_at).getTime() : t1, t1);
        if (b < t0 || a > t1) return null;
        return (
          <rect
            key={f.id}
            className={"q-bad " + f.kind + (f.id === chosen ? " chosen" : "")}
            x={x(a) - 1.5}
            width={Math.max(x(b) - x(a), 0) + 3}
            y={T}
            height={H - T - B}
          >
            <title>{f.words}</title>
          </rect>
        );
      })}
      {(s.corrected ?? []).map(([a, b, what]) => {
        const xa = x(Math.max(utc(a).getTime(), t0));
        const xb = x(Math.min(utc(b).getTime(), t1));
        return (
          <rect key={a} className={"q-fixed " + what} x={xa - 1.5} width={Math.max(xb - xa, 0) + 3} y={H - B - 5} height={5}>
            <title>{what === "estimated" ? "filled: these samples are estimated" : "excluded: these samples have no value"}</title>
          </rect>
        );
      })}
      <line className="q-axis" x1={L} x2={W - R} y1={H - B} y2={H - B} />
      <line className="q-axis" x1={L} x2={L} y1={T} y2={H - B} />
      {band}
      <path className="q-line" d={d} />
      {pts.length < 200 ? pts.map(([ts, v]) => <circle key={ts} className="q-dot" cx={x(utc(ts).getTime())} cy={y(v)} r={1.8} />) : null}
      {fill?.length ? (
        <>
          <path className="q-fill" d={fill.map(([ts, v], i) => (i ? "L" : "M") + x(utc(ts).getTime()).toFixed(1) + " " + y(v).toFixed(1)).join("")} />
          {fill.length < 200 ? fill.map(([ts, v]) => <circle key={ts} className="q-fill-dot" cx={x(utc(ts).getTime())} cy={y(v)} r={2.4} />) : null}
        </>
      ) : null}
      <text className="q-tick" x={L - 6} y={T + 10} textAnchor="end">
        {num(hi)}
      </text>
      <text className="q-tick" x={L - 6} y={H - B} textAnchor="end">
        {num(lo)}
      </text>
      <text className="q-tick" x={L} y={H - 8}>
        {when(s.start)}
      </text>
      <text className="q-tick" x={W - R} y={H - 8} textAnchor="end">
        {when(s.end)}
      </text>
    </svg>
  );
}

// The ways to fill one finding, each drawn over the graph before one is
// chosen. Plenum says which it would start with; the person chooses.
function Fill({ f, onDraw, onDone }: { f: QualityFinding; onDraw: (v: [string, number][] | undefined) => void; onDone: () => void }) {
  const [p, setP] = useState<QualityPreview | null>(null);
  const [method, setMethod] = useState("");
  const [value, setValue] = useState("");
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const manual = value.trim() === "" ? undefined : Number(value);
  async function look(pick: boolean) {
    setBusy(true);
    setErr(null);
    try {
      const r = await qualityApi.preview(f.id, manual !== undefined && Number.isFinite(manual) ? manual : undefined);
      if (r.problems.length) {
        setErr(r.problems[0]);
        setP(null);
      } else {
        setP(r);
        if (pick) setMethod(r.suggested ?? "");
      }
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  useEffect(() => {
    setP(null);
    setMethod("");
    setValue("");
    setWhy("");
    setErr(null);
    onDraw(undefined);
  }, [f.id]);
  const one = p?.methods.find((m) => m.method === method && m.usable);
  useEffect(() => onDraw(one?.values), [one]);
  async function commit() {
    if (!p || !one) return;
    const n = p.samples.toLocaleString();
    const what = p.added ? `Add ${n} estimated samples to the gap` : `Put ${n} estimated samples over the measured ones`;
    if (!window.confirm(`${what}, by ${one.words.toLowerCase()}? What was measured is kept, and it can be undone.`)) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await qualityApi.fill(f.id, one.method, one.method === "manual" ? manual : undefined, why || undefined);
      if (r.problems.length) setErr(r.problems[0]);
      else {
        onDraw(undefined);
        onDone();
      }
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const num = (v: number | null) => (v === null ? "" : Math.abs(v) >= 1000 ? v.toFixed(0) : v.toPrecision(4).replace(/\.?0+$/, ""));
  if (!p)
    return (
      <div className="q-decide">
        <div className="row">
          <button className="small" disabled={busy} onClick={() => void look(true)} data-tip="see what each way to fill would put in this range, on the graph, before anything is written">
            Fill…
          </button>
          {err ? <span className="err">{err}</span> : null}
        </div>
      </div>
    );
  return (
    <div className="q-fillbox">
      <div className="muted">Ways to fill. {p.note}</div>
      {p.methods.map((m) => (
        <label key={m.method} className={"q-method" + (m.usable || m.method === "manual" ? "" : " off")}>
          <input type="radio" name="q-method" checked={method === m.method} disabled={!m.usable && m.method !== "manual"} onChange={() => setMethod(m.method)} />
          <span>{m.words}</span>
          {m.method === "manual" ? (
            <input
              className="small q-value"
              type="number"
              step="any"
              placeholder="value"
              aria-label="manual value"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              onBlur={() => void look(false)}
              onKeyDown={(e) => e.key === "Enter" && void look(false)}
            />
          ) : null}
          <span className="muted">
            {m.usable ? (m.first === m.last ? num(m.first) : `${num(m.first)} to ${num(m.last)}`) + (p.unit ? " " + p.unit : "") : m.why_not}
            {m.suggested ? " · Plenum would start here" : ""}
          </span>
        </label>
      ))}
      {p.suggested ? null : <div className="muted">Plenum suggests none of them: for a long gap an honest gap is often better than an invented shape.</div>}
      <div className="row">
        <input className="small q-why" placeholder="Why (optional)" value={why} onChange={(e) => setWhy(e.target.value)} aria-label="why fill" />
        <button className="small primary" disabled={busy || !one} onClick={() => void commit()}>
          Fill {p.samples.toLocaleString()} sample{p.samples === 1 ? "" : "s"}
        </button>
        <button
          className="small"
          disabled={busy}
          onClick={() => {
            setP(null);
            onDraw(undefined);
          }}
        >
          Cancel
        </button>
      </div>
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

// Every fill and exclusion made in the building, the newest first, each
// with its undo.
function History({ building, operator, onDone }: { building: string; operator: boolean; onDone: () => void }) {
  const [rows, setRows] = useState<QualityCorrection[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    qualityApi
      .corrections(building)
      .then((r) => (r.problems.length ? setErr(r.problems[0]) : setRows(r.corrections)))
      .catch((e) => setErr((e as Error).message));
  }, [building]);
  useEffect(load, [load]);
  async function undo(c: QualityCorrection) {
    if (!window.confirm(`Undo this ${c.outcome === "fill" ? "fill" : "exclusion"}? The measured samples go back in the store.`)) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await qualityApi.undo(c.id);
      if (r.problems.length) setErr(r.problems[0]);
      load();
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  return (
    <div className="q-detail">
      <h2>History</h2>
      <div className="muted q-history-note">Every fill and exclusion made in this building's samples. Undoing one puts the measured samples back; the record stays.</div>
      {err ? <div className="err">{err}</div> : null}
      {!rows ? (
        <Loading />
      ) : !rows.length ? (
        <Empty>Nothing has been filled or excluded in this building.</Empty>
      ) : (
        rows.map((c) => (
          <div key={c.id} className={"q-fix" + (c.state === "undone" ? " undone" : "")}>
            <div className="q-text">
              <span className="q-who">{c.point}</span>
              <span className="q-what muted">
                {c.words} · {c.samples.toLocaleString()} sample{c.samples === 1 ? "" : "s"} {c.outcome === "exclude" ? "excluded" : c.added ? "added" : "replaced"} · {span({ started_at: c.first_ts, ended_at: c.last_ts })}
              </span>
              <span className="q-what muted">
                {c.made_by ? `by ${c.made_by}` : ""}
                {c.made_at ? ` · ${when(c.made_at)}` : ""}
                {c.state === "undone" ? ` · undone${c.undone_by ? " by " + c.undone_by : ""}${c.undone_at ? " · " + when(c.undone_at) : ""}` : ""}
                {c.state === "writing" || c.state === "failed" ? ` · did not finish${c.error ? ": " + c.error : ""}` : ""}
              </span>
            </div>
            {operator && c.state !== "undone" ? (
              <button className="small" disabled={busy} onClick={() => void undo(c)}>
                Undo
              </button>
            ) : null}
          </div>
        ))
      )}
    </div>
  );
}

function Detail({ f, operator, onDone }: { f: QualityFinding; operator: boolean; onDone: () => void }) {
  const [s, setS] = useState<QualitySeries | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [fill, setFill] = useState<[string, number][] | undefined>(undefined);
  useEffect(() => {
    setS(null);
    setErr(null);
    // the finding, with as much again either side (an hour at least) to see it against
    const a = utc(f.started_at).getTime();
    const b = f.ended_at ? utc(f.ended_at).getTime() : Date.now();
    const pad = Math.max(b - a, 3600_000);
    qualityApi
      .series(f.point_id, new Date(a - pad).toISOString(), new Date(Math.min(b + pad, Date.now())).toISOString())
      .then((r) => (r.problems.length ? setErr(r.problems[0]) : setS(r)))
      .catch((e) => setErr((e as Error).message));
  }, [f.id, f.point_id, f.started_at, f.ended_at, f.correction]);
  return (
    <div className="q-detail">
      <h2>
        {f.owner ? f.owner + " · " : ""}
        {f.point}
      </h2>
      <div className="row">
        <span className={"pill q-kind " + f.kind}>{KINDS.find((k) => k[0] === f.kind)?.[1]}</span>
        <span>{f.words}</span>
        <span className="muted">{span(f)}</span>
        {f.ended_at ? null : <span className="pill advisory">still going on</span>}
      </div>
      {operator ? (
        <>
          <Decide ids={[f.id]} kind={f.kind} outcome={f.outcome} by={f.decided_by} at={f.decided_at} note={f.note} going={!f.ended_at} method={f.method} onDone={onDone} />
          {!f.outcome && f.ended_at ? <Fill f={f} onDraw={setFill} onDone={onDone} /> : null}
        </>
      ) : f.outcome ? (
        <div className="row">
          <OutcomePill outcome={f.outcome} />
          <span className="muted">{f.method ? `${f.method} · ` : ""}{f.decided_by ? `by ${f.decided_by}` : ""}{f.note ? ` · ${f.note}` : ""}</span>
        </div>
      ) : null}
      {err ? <div className="err">{err}</div> : s ? <Graph s={s} chosen={f.id} fill={fill} /> : <Loading />}
      {s ? (
        <div className="muted q-note">
          {s.samples.toLocaleString()} samples{s.unit ? `, ${s.unit}` : ""}
          {s.bucket_s ? `; each value is ${Math.round(s.bucket_s / 60) || 1} min, drawn from its lowest to its highest` : ""}. The shaded range is the finding.{" "}
          <Link to={trendsLink(f.point_id, { start: f.started_at, end: f.ended_at })} data-tip="this point around the finding, with other points beside it if you tick them">
            Open in Trends
          </Link>
          {fill?.length ? " The dashed line is what this way to fill would put there." : ""}
          {s.corrected?.length ? " A bar along the bottom marks samples a person filled (estimated) or excluded." : ""}
          {s.rolls_over_at ? ` This counter rolls over at ${s.rolls_over_at.toLocaleString()}: a step back to zero there is not a fault.` : ""}
        </div>
      ) : null}
    </div>
  );
}

function CheckOlder({ building, onDone }: { building: string; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [dry, setDry] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (!open)
    return (
      <button className="small" onClick={() => setOpen(true)} data-tip="by itself Plenum looks at new samples, and 30 days back when it first met the building. Ask here for anything older.">
        Check an older range
      </button>
    );
  const ready = start && end && start < end;
  async function look() {
    setErr(null);
    try {
      const r = await qualityApi.check(building, start, end, false);
      if (r.problems.length) setErr(r.problems[0]);
      else setDry(`${r.points.toLocaleString()} points, ${start} to ${end}. A long range takes a while.`);
    } catch (e) {
      setErr((e as Error).message);
    }
  }
  async function run() {
    setErr(null);
    let from = start,
      found = 0;
    try {
      for (;;) {
        setBusy(`Checking from ${from.slice(0, 10)}…`);
        const r = await qualityApi.check(building, from, end, true);
        if (r.problems.length) {
          setErr(r.problems[0]);
          break;
        }
        found += r.found;
        if (!r.more || !r.checked_through) {
          setDry(`Done: ${found} new finding${found === 1 ? "" : "s"}. Choose "Everything found" to see them.`);
          onDone();
          break;
        }
        from = r.checked_through;
      }
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(null);
  }
  return (
    <div className="q-older">
      <div className="row">
        <label>
          From <input type="date" value={start} onChange={(e) => (setStart(e.target.value), setDry(null))} />
        </label>
        <label>
          to <input type="date" value={end} onChange={(e) => (setEnd(e.target.value), setDry(null))} />
        </label>
        {busy ? (
          <span className="muted">{busy}</span>
        ) : dry && !dry.startsWith("Done") ? (
          <button className="primary small" onClick={() => void run()}>
            Check this range
          </button>
        ) : (
          <button className="small" disabled={!ready} onClick={() => void look()}>
            Check
          </button>
        )}
        <button className="small" disabled={!!busy} onClick={() => (setOpen(false), setDry(null), setErr(null))}>
          Close
        </button>
      </div>
      {dry ? <div className="muted">{dry}</div> : null}
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

export default function DataQuality() {
  const me = useMe();
  const [scope, setScope] = useState(() => localStorage.getItem(SCOPE_KEY) ?? "");
  const [buildings, setBuildings] = useState<{ id: string; name: string; site: string }[]>([]);
  const [data, setData] = useState<QualityFindings | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [kind, setKind] = useState("");
  const [state, setState] = useState("");
  const [area, setArea] = useState("");
  const [shown, setShown] = useState("");
  const [outage, setOutage] = useState<string | null>(null); // an outage, opened to its devices
  const [days, setDays] = useState("7");
  const [open, setOpen] = useState<string | null>(null); // a group with several points, opened
  const [chosen, setChosen] = useState<QualityFinding | null>(null);
  const [history, setHistory] = useState(false);

  useEffect(() => localStorage.setItem(SCOPE_KEY, scope), [scope]);
  useEffect(() => {
    api
      .tree(undefined, 1, false)
      .then((r) => {
        const out: { id: string; name: string; site: string }[] = [];
        for (const site of r.roots) for (const b of site.children) if (b.kind === "location") out.push({ id: b.id, name: b.name, site: site.name });
        setBuildings(out);
      })
      .catch(() => {});
  }, []);
  const load = useCallback(() => {
    if (!scope) {
      setData(null);
      return;
    }
    const since = days === "all" ? "2000-01-01" : new Date(Date.now() - Number(days) * 86400_000).toISOString();
    qualityApi
      .findings(scope, { kind: kind || undefined, state: state || undefined, area: area || undefined, outcome: shown || undefined, since })
      .then((r) => {
        setData(r.problems.length ? null : r);
        setErr(r.problems[0] ?? null);
        // the chosen finding as it is now: decided, or gone from this list
        const all = r.devices.flatMap((d) => d.groups.flatMap((g) => g.findings));
        setChosen((c) => (c ? (all.find((f) => f.id === c.id) ?? null) : null));
      })
      .catch((e) => setErr((e as Error).message));
  }, [scope, kind, state, area, shown, days]);
  useEffect(() => {
    setData(null);
    load();
  }, [load]);

  const pick = (f: QualityFinding) => {
    setHistory(false);
    setChosen(f);
  };
  const key = (d: QualityDevice, g: QualityGroup) => `${d.id}|${g.area}|${g.kind}|${g.started_at}|${g.ended_at}`;
  const summary = useMemo(() => {
    if (!data) return null;
    if (!data.streaming && !data.checked_through) return "This building's point data is not streaming: start it on the Publish page, and its samples are checked from then on.";
    if (!data.checked_through) return "Not checked yet: the checks run after the next send of this building's samples.";
    return null;
  }, [data]);

  return (
    <div className="page-fill">
      <BuildingScope
        title="Data quality"
        value={scope}
        buildings={buildings}
        onChange={(id) => {
          setScope(id);
          setChosen(null);
          setOpen(null);
        }}
      >
        {data ? (
          <span className="q-count" data-tip="findings that match the filters below; 'now' are still going on">
            <b>{data.now.toLocaleString()}</b> now · <b>{data.total.toLocaleString()}</b> found · <b>{data.undecided.toLocaleString()}</b> to decide
            {data.checked_through ? <span className="muted"> · checked through {when(data.checked_through)}</span> : null}
          </span>
        ) : null}
        {scope ? (
          <button className={"small" + (history ? " primary" : "")} onClick={() => setHistory((h) => !h)} data-tip="every fill and exclusion made in this building's samples, each with its undo">
            History
          </button>
        ) : null}
      </BuildingScope>
      {err ? <div className="err">{err}</div> : null}
      {data?.last_error ? <div className="err">The last run of the checks failed: {data.last_error}</div> : null}
      {!scope ? (
        <div className="panel">
          <Empty>Choose a building. Data quality is worked one building at a time.</Empty>
        </div>
      ) : (
        <SplitPanes id="quality" className="tree-layout" sizes={[1, 1.3]}>
          <div className="panel q-list">
            <div className="row q-filters">
              <select className="small" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="check">
                {KINDS.map(([k, w]) => (
                  <option key={k} value={k}>
                    {w}
                  </option>
                ))}
              </select>
              <select className="small" value={area} onChange={(e) => setArea(e.target.value)} aria-label="area">
                <option value="">Utility and mechanical</option>
                <option value="utility">Utility</option>
                <option value="mechanical">Mechanical</option>
              </select>
              <select className="small" value={state} onChange={(e) => setState(e.target.value)} aria-label="state">
                <option value="">Going on and over</option>
                <option value="now">Going on now</option>
                <option value="over">Over</option>
              </select>
              <select className="small" value={shown} onChange={(e) => setShown(e.target.value)} aria-label="outcome">
                {SHOWN.map(([k, w]) => (
                  <option key={k} value={k}>
                    {w}
                  </option>
                ))}
              </select>
              <select className="small" value={days} onChange={(e) => setDays(e.target.value)} aria-label="when">
                {SPANS.map(([k, w]) => (
                  <option key={k} value={k}>
                    {w}
                  </option>
                ))}
              </select>
              {can(me, "operator") ? <CheckOlder building={scope} onDone={load} /> : null}
            </div>
            {!data ? (
              <Loading />
            ) : summary ? (
              <Empty>{summary}</Empty>
            ) : !data.devices.length && !data.outages.length ? (
              <Empty>
                {kind || state || area || shown
                  ? "Nothing found that matches."
                  : "Nothing to decide. Every sample that was due arrived and none failed a check, or what was found has been decided."}
              </Empty>
            ) : (
              <div className="q-devices">
                {data.truncated ? (
                  <div className="muted q-note">
                    {data.listed.toLocaleString()} of {data.total.toLocaleString()} are listed, those going on now first: narrow it with the filters.
                  </div>
                ) : null}
                {data.outages.map((o) => {
                  const k = `${o.node}|${o.started_at}`;
                  return (
                    <div className="q-device q-outage" key={k}>
                      <button className="q-row" aria-expanded={outage === k} onClick={() => setOutage(outage === k ? null : k)}>
                        <span className="pill q-kind missing">Outage</span>
                        <span className="q-text">
                          <span className="q-who">
                            {o.node} · {o.points.toLocaleString()} points
                          </span>
                          <span className="q-what muted">
                            <OutcomePill outcome={o.outcome} /> {o.words}
                          </span>
                        </span>
                        <span className="muted q-when">{span(o)}</span>
                      </button>
                      {outage === k ? <div className="muted q-note">{o.labels.join(", ")}</div> : null}
                      {outage === k && can(me, "operator") ? <Decide ids={o.ids} kind="missing" outcome={o.outcome} onDone={load} /> : null}
                    </div>
                  );
                })}
                {AREAS.filter(([a]) => data[a] > 0).map(([a, title]) => (
                  <div className="q-area" key={a}>
                    <div className="q-area-head">
                      <b>{title}</b>
                      <span className="muted">{data[a].toLocaleString()} found</span>
                    </div>
                {data.devices.filter((d) => d.groups.some((g) => g.area === a)).map((d) => (
                  <div className="q-device" key={d.id ?? "none"}>
                    <div className="q-device-head">
                      <b>{d.label}</b>
                      <HealthMark h={d.health} />
                    </div>
                    {d.groups.filter((g) => g.area === a).map((g) => {
                      const k = key(d, g);
                      const one = g.findings.length === 1 ? g.findings[0] : null;
                      return (
                        <div key={k}>
                          <button
                            className={"q-row" + (one && chosen?.id === one.id ? " sel" : "")}
                            aria-expanded={one ? undefined : open === k}
                            onClick={() => (one ? pick(one) : setOpen(open === k ? null : k))}
                          >
                            <span className={"pill q-kind " + g.kind}>{g.kind_words}</span>
                            <span className="q-text">
                              <span className="q-who">
                                {one ? `${one.owner ? one.owner + " · " : ""}${one.point}` : `${g.points} points`}
                              </span>
                              <span className="q-what muted">
                                <OutcomePill outcome={g.outcome} /> {g.words}
                              </span>
                            </span>
                            <span className="muted q-when">{span(g)}</span>
                          </button>
                          {!one && open === k && can(me, "operator") ? (
                            <Decide ids={g.findings.map((f) => f.id)} kind={g.kind} outcome={g.outcome} onDone={load} />
                          ) : null}
                          {!one && open === k
                            ? g.findings.map((f) => (
                                <button key={f.id} className={"q-row sub" + (chosen?.id === f.id ? " sel" : "")} onClick={() => pick(f)}>
                                  <span className="q-text">
                                    <span className="q-who">
                                      {f.owner ? f.owner + " · " : ""}
                                      {f.point}
                                    </span>
                                    <span className="q-what muted">{f.words}</span>
                                  </span>
                                </button>
                              ))
                            : null}
                        </div>
                      );
                    })}
                  </div>
                ))}
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="panel q-side">
            {history ? (
              <History building={scope} operator={can(me, "operator")} onDone={load} />
            ) : chosen ? (
              <Detail f={chosen} operator={can(me, "operator")} onDone={load} />
            ) : (
              <Empty>Choose a finding to see its samples.</Empty>
            )}
          </div>
        </SplitPanes>
      )}
    </div>
  );
}
