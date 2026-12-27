import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { trendsLink } from "../trendsLink";
import { SplitPanes } from "../Split";
import { BuildingScope } from "../BuildingScope";
import { Empty, Loading } from "../States";
import { useMe, can } from "../auth";
import {
  ASK_AGENT,
  api,
  qualityApi,
  utc,
  type Health,
  type QualityAuto,
  type QualityAutoIn,
  type QualityAutoKind,
  type QualityBatch,
  type QualityCheck,
  type QualityCheckNames,
  type QualityLearn,
  type QualityLevel,
  type QualityCheckSet,
  type QualityLook,
  type QualityMore,
  type QualityCorrection,
  type QualityCriticalSet,
  type QualityCriticals,
  type QualityDevice,
  type QualityFilledMany,
  type QualityFinding,
  type QualityFindings,
  type QualityBuilding,
  type QualityBuildings,
  type QualityGroup,
  type QualityKind,
  type QualityOutcome,
  type QualityPreview,
  type QualityRule,
  type QualityRuleGroup,
  type QualityRuleIn,
  type QualityRuleSet,
  type QualityRules,
  type QualitySeries,
} from "../api";

// Data quality (0.20.0, docs/data-quality.md): what Plenum's checks found in
// a building's samples, and the samples themselves on a graph. 0.32.2: the
// page is laid out the way a person cleans data. Three tabs: Clean (a list
// of what was found in plain words; for the one chosen, what was measured,
// the ways to clean it, and what the data looks like after, then one
// Commit), Rules (what counts as a problem, set here and no longer only by
// asking), and History (every fix, with its undo). 0.33.0: the Rules tab also
// says which points are critical and what Plenum cleans without asking; what
// it cleaned is in the same list, marked, and is undone the same way. 0.35.0:
// three more ways to clean (a typical day, a similar point, a file), and a rule
// can be written as a formula on the Rules tab and tried before it is saved.

const SCOPE_KEY = "plenum.quality.building";
type Tab = "clean" | "rules" | "history";
const TABS: [Tab, string][] = [
  ["clean", "Clean"],
  ["rules", "Rules"],
  ["history", "History"],
];
// utility first: a meter's data is what an owner is billed and judged on
const AREAS: ["utility" | "mechanical", string][] = [
  ["utility", "Utility"],
  ["mechanical", "Mechanical"],
];
const KINDS: [string, string][] = [
  ["", "Every kind of problem"],
  ["missing", "Missing data"],
  ["flatline", "Stuck value"],
  ["range", "Out of range"],
  ["spike", "Spike"],
  ["counter", "Counter fault"],
  ["custom", "Custom check"],
];
const KIND_WORDS: Record<string, string> = Object.fromEntries(KINDS.filter(([k]) => k));
// which findings are listed; the first is what still wants a person
const VIEWS: [string, string, string][] = [
  ["", "Needs attention", "nobody has said what happens to it yet, or it is waiting on a repair and still going on"],
  ["cleaned", "Cleaned", "filled or left blank: its samples in the store were changed, and each can be undone"],
  ["auto", "Cleaned by Plenum", "what Plenum cleaned on its own, by the rule on the Rules tab; each can be undone"],
  ["all", "All", "everything found, whatever was decided"],
];
const BY_RULE = "Plenum, by rule"; // who decided, when Plenum cleaned it itself
const CriticalPill = () => (
  <span className="pill q-critical" data-tip="a critical point (Rules tab): listed first, and never cleaned by Plenum on its own">
    Critical
  </span>
);
const OUTCOME_WORDS: Record<string, string> = {
  source: "Needs repair",
  fill: "Cleaned",
  exclude: "Left blank",
  dismiss: "Reading is real",
  mixed: "Decided in part",
};
const SPANS: [string, string][] = [
  ["7", "Last 7 days"],
  ["30", "Last 30 days"],
  ["all", "Everything found"],
];

// The ways to clean, by the names a person would use. `blank` is not a fill:
// it is the exclusion, offered beside them because it is the same choice.
type Way = "line" | "hold" | "spread" | "typical" | "similar" | "file" | "manual" | "blank";
const WAYS: Record<Way, [string, string]> = {
  typical: ["Typical day", "Fills the stretch with what this point usually reads at that time on that day of the week, from the last four weeks, moved to meet the good readings either side."],
  similar: ["From a similar point", "Works the stretch out from another point of the same equipment that normally moves with this one."],
  file: ["From a file", "Writes values you have from somewhere else: a file with a time and a value on each line."],
  line: ["Straight line", "Draws a straight line from the last good reading to the next good one."],
  hold: ["Hold last value", "Repeats the last good reading until good data returns."],
  spread: ["Spread the total", "For a running total: the amount used across the stretch is exact, and is spread evenly over it."],
  manual: ["Enter a value", "Writes the one value you type across the whole stretch."],
  blank: ["Leave blank", "Invents nothing. The stretch is marked as bad and left empty."],
};

const ORDER: Way[] = ["line", "hold", "spread", "typical", "similar", "file", "manual"]; // the commonest first; Leave blank comes last
const ASKED: Way[] = ["manual", "similar", "file"]; // ways that need something from the person first: always there to pick

// A file of readings, a time and a value on each line, as [time (UTC), value].
// A time that says no zone is this computer's. Throws what is wrong, in words.
function readFile(text: string): [string, number][] {
  const out: [string, number][] = [];
  text.split(/\r?\n/).forEach((line, i) => {
    if (!line.trim()) return;
    const [t, v] = line.split(/[,;\t]/).map((x) => x.trim().replace(/^"|"$/g, ""));
    const n = Number(v);
    if (v === undefined || v === "" || !Number.isFinite(n)) {
      if (!out.length) return; // a heading
      throw new Error(`Line ${i + 1}: "${(v ?? line).slice(0, 30)}" is not a number.`);
    }
    const at = new Date(/\d \d/.test(t) ? t.replace(" ", "T") : t);
    if (Number.isNaN(at.getTime())) throw new Error(`Line ${i + 1}: "${t.slice(0, 30)}" is not a time. Write times like 2026-03-01 14:00.`);
    out.push([at.toISOString(), n]);
  });
  if (!out.length) throw new Error("The file has no readings: it needs a time and a value on each line, with a comma between.");
  return out;
}

const when = (t: string) =>
  utc(t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const cap = (w: string) => (w ? w[0].toUpperCase() + w.slice(1) : w);
const num = (v: number) => (Math.abs(v) >= 1000 ? v.toFixed(0) : v.toPrecision(4).replace(/\.?0+$/, ""));

function OutcomePill({ outcome }: { outcome: string | null }) {
  if (!outcome) return null;
  return <span className={"pill q-outcome " + outcome}>{OUTCOME_WORDS[outcome] ?? ""}</span>;
}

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
  if (g.ended_at === g.started_at) return when(g.started_at);
  // the same day is said once: "Dec 13, 4:16 AM to 4:57 AM"
  const a = utc(g.started_at),
    b = utc(g.ended_at);
  const end = a.toDateString() === b.toDateString() ? b.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }) : when(g.ended_at);
  return `${when(g.started_at)} to ${end}`;
}

// The samples of one point around a finding. A plain SVG: a line, the bad
// ranges shaded, the lowest and highest value and the two ends of the range.
// The page draws it twice, one above the other on the same axes: as
// measured, and as it would be after cleaning (`after`: the measured
// samples inside the chosen finding are left out, and what the chosen way
// would write is drawn in their place).
function Graph({
  s,
  chosen,
  fill,
  after = false,
  label,
}: {
  s: QualitySeries;
  chosen: QualityFinding;
  fill?: [string, number][]; // what the chosen way would write: drawn when `after`
  after?: boolean;
  label: string;
}) {
  const W = 720,
    H = 190,
    L = 56,
    R = 12,
    T = 10,
    B = 24;
  const t0 = utc(s.start).getTime(),
    t1 = utc(s.end).getTime();
  const all = s.values.filter((v) => v[1] !== null) as [string, number, number | null, number | null][];
  if (!all.length && !fill?.length) return <Empty>No samples of this point in the store for this range.</Empty>;
  const ca = utc(chosen.started_at).getTime();
  const cb = chosen.ended_at ? utc(chosen.ended_at).getTime() : utc(s.end).getTime();
  const pts = after ? all.filter(([ts]) => utc(ts).getTime() < ca || utc(ts).getTime() > cb) : all;
  const drawn = after ? fill : undefined;
  // each graph is scaled to what it draws: with a reading of 900 taken out,
  // the graph after shows the room's own few degrees again
  let lo = Infinity,
    hi = -Infinity;
  for (const [, v, a, b] of pts) {
    lo = Math.min(lo, a ?? v);
    hi = Math.max(hi, b ?? v);
  }
  for (const [, v] of drawn ?? []) {
    lo = Math.min(lo, v);
    hi = Math.max(hi, v);
  }
  if (lo > hi) [lo, hi] = [0, 1];
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const pad = (hi - lo) * 0.06;
  lo -= pad;
  hi += pad;
  const x = (t: number) => L + ((t - t0) / Math.max(t1 - t0, 1)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  // a gap in the samples is a gap in the line. With every sample drawn, how
  // far apart they usually are is read from the samples themselves
  const steps = all.slice(1).map(([ts], i) => utc(ts).getTime() - utc(all[i][0]).getTime()).sort((a, b) => a - b);
  const usual = s.bucket_s ? s.bucket_s * 1000 : (steps[Math.floor(steps.length / 2)] ?? 0);
  const gap = usual * 2.5 || Infinity;
  let d = "";
  let last = -Infinity;
  for (const [ts, v] of pts) {
    const t = utc(ts).getTime();
    // after cleaning, the line never runs across the stretch that was cleaned
    const across = after && last < ca && t > cb;
    d += (t - last > gap || across ? "M" : "L") + x(t).toFixed(1) + " " + y(v).toFixed(1);
    last = t;
  }
  d = d ? "M" + d.slice(1) : "";
  const band = s.bucket_s
    ? pts.map(([ts, v, a, b]) => {
        const px = x(utc(ts).getTime());
        return <line key={ts} className="q-band" x1={px} x2={px} y1={y(a ?? v)} y2={y(b ?? v)} />;
      })
    : null;
  return (
    <svg className="q-graph" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
      {s.findings.map((f) => {
        const a = Math.max(utc(f.started_at).getTime(), t0);
        const b = Math.min(f.ended_at ? utc(f.ended_at).getTime() : t1, t1);
        if (b < t0 || a > t1) return null;
        const mine = f.id === chosen.id;
        if (after && !mine) return null;
        return (
          <rect
            key={f.id}
            className={after ? "q-cleaned" : "q-bad " + f.kind + (mine ? " chosen" : "")}
            x={x(a) - 1.5}
            width={Math.max(x(b) - x(a), 0) + 3}
            y={T}
            height={H - T - B}
          >
            <title>{after ? "the stretch being cleaned" : f.words}</title>
          </rect>
        );
      })}
      {after
        ? null
        : (s.corrected ?? []).map(([a, b, what]) => {
            const xa = x(Math.max(utc(a).getTime(), t0));
            const xb = x(Math.min(utc(b).getTime(), t1));
            return (
              <rect key={a} className={"q-fixed " + what} x={xa - 1.5} width={Math.max(xb - xa, 0) + 3} y={H - B - 5} height={5}>
                <title>{what === "estimated" ? "filled: these samples are estimated" : "left blank: these samples have no value"}</title>
              </rect>
            );
          })}
      <line className="q-axis" x1={L} x2={W - R} y1={H - B} y2={H - B} />
      <line className="q-axis" x1={L} x2={L} y1={T} y2={H - B} />
      {band}
      {d ? <path className="q-line" d={d} /> : null}
      {pts.length < 200 ? pts.map(([ts, v]) => <circle key={ts} className="q-dot" cx={x(utc(ts).getTime())} cy={y(v)} r={1.8} />) : null}
      {drawn?.length ? (
        <>
          <path className="q-fill" d={drawn.map(([ts, v], i) => (i ? "L" : "M") + x(utc(ts).getTime()).toFixed(1) + " " + y(v).toFixed(1)).join("")} />
          {drawn.length < 200 ? drawn.map(([ts, v]) => <circle key={ts} className="q-fill-dot" cx={x(utc(ts).getTime())} cy={y(v)} r={2.4} />) : null}
        </>
      ) : null}
      <text className="q-tick" x={L - 6} y={T + 10} textAnchor="end">
        {num(hi)}
      </text>
      <text className="q-tick" x={L - 6} y={H - B} textAnchor="end">
        {num(lo)}
      </text>
      <text className="q-tick" x={L} y={H - 7}>
        {when(s.start)}
      </text>
      <text className="q-tick" x={W - R} y={H - 7} textAnchor="end">
        {when(s.end)}
      </text>
    </svg>
  );
}

// Several findings decided together (a line of many points, an outage):
// there is no one graph to clean them on, so they get the two calls that
// need none, leaving them blank, and (0.34.1) every point filled the way
// Plenum suggests for it: counted first, then one button. 0.34.2: the
// button says what it does and a sentence under it says how.
function DecideMany({
  ids,
  kind,
  outcome,
  going,
  what,
  onDone,
  onFilled,
}: {
  ids: string[];
  kind: string;
  outcome: string | null;
  going: boolean;
  what: string; // "outage", "group": what the Undo takes back
  onDone: () => void;
  onFilled: (r: QualityFilledMany, what: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [seen, setSeen] = useState<QualityFilledMany | null>(null); // the count, before anything is written
  async function say(o: QualityOutcome | "open") {
    setBusy(true);
    setErr(null);
    try {
      const r = await qualityApi.decide(ids, o);
      if (r.problems.length) setErr(r.problems[0]);
      else onDone();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  // critical points are left out unless the person ticks to include them
  const [crit, setCrit] = useState(false);
  async function fill(commit: boolean, withCritical = crit) {
    setBusy(true);
    setErr(null);
    try {
      const r = await qualityApi.fillSuggested(ids, commit, withCritical);
      if (r.problems.length) setErr(r.problems[0]);
      if (!commit) setSeen(r.problems.length ? null : r);
      else {
        setSeen(null);
        if (r.committed) onFilled(r, what);
        onDone();
      }
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const gaps = kind === "missing";
  const blank = kind !== "missing" && !going;
  const ways = seen
    ? Object.entries(seen.by_method)
        .sort((a, b) => b[1] - a[1])
        .map(([w, n]) => `${n.toLocaleString()} by ${w.toLowerCase()}`)
        .join(", ")
    : "";
  return (
    <div className="q-many">
      {outcome && outcome !== "mixed" ? (
        <div className="row">
          <OutcomePill outcome={outcome} />
          <button className="small" disabled={busy} onClick={() => void say("open")} data-tip={outcome === "fill" ? `put the measured samples back for the whole ${what}, and it back with what needs attention` : undefined}>
            {outcome === "exclude" || outcome === "fill" ? (ids.length > 1 ? (what === "outage" ? "Undo the whole outage" : "Undo the whole group") : "Undo") : "Take back"}
          </button>
        </div>
      ) : (
        <>
          <div className="row">
            <span className="muted">All {ids.length.toLocaleString()} together:</span>
            {!going ? (
              <button className="small primary" disabled={busy} onClick={() => void fill(false)}>
                {gaps ? "Estimate the missing data" : "Clean them the way Plenum suggests"}
                {` for all ${ids.length.toLocaleString()} points`}
              </button>
            ) : null}
            <button className="small" disabled={busy} onClick={() => void say("source")} data-tip="the sensor, the controller or the network is at fault. They stay listed while it goes on and close when the data comes back good. Nothing in the store changes">
              Needs repair
            </button>
            <button className="small" disabled={busy} onClick={() => void say("dismiss")} data-tip="the readings are real. They leave the list and no longer count against the device's health">
              These readings are real
            </button>
            {blank ? (
              <button className="small" disabled={busy} onClick={() => void say("exclude")} data-tip="the data is wrong and is not to be estimated: the samples are marked as bad and left empty. What was measured is kept, and it can be undone">
                Leave blank
              </button>
            ) : null}
          </div>
          {!going && !seen ? (
            <div className="muted q-explain">
              {gaps
                ? "Estimate the missing data: Plenum works out the readings that did not arrive, point by point. A straight line between the readings either side for a sensor, the last value held for a setpoint, the total spread evenly for a meter."
                : "Clean them the way Plenum suggests: each point gets the fix Plenum would offer if you opened it alone."}{" "}
              You see how many points first and nothing is written until you confirm. Critical points are left for you. One Undo reverses all of it.
            </div>
          ) : null}
          {busy && !seen ? <div className="muted q-foot">Working on {ids.length.toLocaleString()} points…</div> : null}
          {seen ? (
            <div className="q-fillall">
              {seen.findings ? (
                <div>
                  <b>
                    {seen.points.toLocaleString()} point{seen.points === 1 ? "" : "s"}
                  </b>{" "}
                  would get estimated data ({ways}): {seen.samples.toLocaleString()} estimated sample{seen.samples === 1 ? "" : "s"} written, each marked as estimated. What was measured is kept.
                </div>
              ) : (
                <div>Plenum would estimate none of these.</div>
              )}
              {Object.keys(seen.left).length ? (
                <div className="muted">
                  Left for you:{" "}
                  {Object.entries(seen.left)
                    .sort((a, b) => b[1] - a[1])
                    .map(([why, n]) => `${n.toLocaleString()} ${LEFT_MANY[why] ?? `(${why})`}`)
                    .join(", ")}
                  .
                </div>
              ) : null}
              {seen.left["a critical point"] || crit ? (
                <label className="q-crit">
                  <input
                    type="checkbox"
                    checked={crit}
                    disabled={busy}
                    onChange={(e) => {
                      setCrit(e.target.checked);
                      void fill(false, e.target.checked);
                    }}
                  />{" "}
                  Include the critical points
                  <span className="muted">
                    {crit
                      ? ` (${seen.critical.toLocaleString()} of these are on a critical point)`
                      : ": meters and plant points Plenum never cleans on its own. Tick it when you have looked and a short estimate is fine for them too."}
                  </span>
                </label>
              ) : null}
              <div className="row">
                {seen.findings ? (
                  <button className="small primary" disabled={busy} onClick={() => void fill(true)}>
                    {busy ? "Writing…" : `${gaps ? "Estimate" : "Clean"} ${seen.points.toLocaleString()} point${seen.points === 1 ? "" : "s"}`}
                  </button>
                ) : null}
                <button className="small" disabled={busy} onClick={() => setSeen(null)}>
                  {seen.findings ? "Cancel" : "Close"}
                </button>
              </div>
            </div>
          ) : null}
        </>
      )}
      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

// why a finding was not filled with the rest, as it reads after a number
const LEFT_MANY: Record<string, string> = {
  "a critical point": "on a critical point",
  "Plenum has no suggestion for it": "with no fix Plenum is sure of",
  "still going on": "still going on",
  "already decided": "already decided",
  "not a number point": "not on a number point",
  "no longer there": "no longer there",
  "another correction holds the range": "already cleaned in part",
  "the store refused it": "that the store refused",
};

// One finding, the way a person cleans it: what was measured, the ways to
// clean it, what the data looks like after, and one button that does it.
function Clean({ found: asListed, operator, onDone, onRule }: { found: QualityFinding; operator: boolean; onDone: () => void; onRule: (f: QualityFinding) => void }) {
  const [s, setS] = useState<QualitySeries | null>(null);
  const [rev, setRev] = useState(0); // moves when something was done to it: read it again
  // the finding as it is now. The list may no longer hold it (once cleaned it
  // leaves "Needs attention"); the graph's own read of the point does
  const live = s?.findings.find((x) => x.id === asListed.id);
  const f: QualityFinding = live
    ? { ...asListed, ended_at: live.ended_at, outcome: live.outcome, outcome_words: live.outcome_words, decided_by: live.decided_by, decided_at: live.decided_at, note: live.note, correction: live.correction, method: live.method }
    : asListed;
  const [p, setP] = useState<QualityPreview | null>(null);
  const [way, setWay] = useState<Way | "">("");
  const [value, setValue] = useState("");
  const [why, setWhy] = useState("");
  const [again, setAgain] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  // what the newer ways were given: the other point, a file's readings
  const more = useRef<QualityMore>({});
  const [fileName, setFileName] = useState("");
  const [fileErr, setFileErr] = useState<string | null>(null);
  const over = !!f.ended_at;
  const stored = f.outcome === "fill" || f.outcome === "exclude"; // it changed samples in the store
  const cleanable = operator && !f.outcome && over;
  const manual = value.trim() === "" ? undefined : Number(value);

  useEffect(() => setS(null), [asListed.id]);
  useEffect(() => {
    setErr(null);
    // the finding, with as much again either side (an hour at least) to see it against
    const a = utc(asListed.started_at).getTime();
    const b = asListed.ended_at ? utc(asListed.ended_at).getTime() : Date.now();
    const pad = Math.max(b - a, 3600_000);
    qualityApi
      .series(asListed.point_id, new Date(a - pad).toISOString(), new Date(Math.min(b + pad, Date.now())).toISOString())
      .then((r) => (r.problems.length ? setErr(r.problems[0]) : setS(r)))
      .catch((e) => setErr((e as Error).message));
  }, [asListed.id, asListed.point_id, asListed.started_at, asListed.ended_at, rev]);

  // what each way would write, asked for as soon as the finding is opened:
  // the one Plenum would start with is already chosen
  const look = useCallback(
    async (pick: boolean, v?: number, given?: Partial<QualityMore>) => {
      more.current = { ...more.current, ...given, value: v !== undefined && Number.isFinite(v) ? v : undefined };
      try {
        const r = await qualityApi.preview(f.id, more.current);
        if (r.problems.length) {
          setP(null);
          setErr(r.problems[0]);
        } else {
          setP(r);
          if (pick) setWay(((r.suggested ?? r.hint) as Way | null) ?? "");
        }
      } catch (e) {
        setErr((e as Error).message);
      }
    },
    [f.id],
  );
  useEffect(() => {
    setP(null);
    setWay("");
    setValue("");
    setWhy("");
    setAgain(false);
    setMsg(null);
    more.current = {};
    setFileName("");
    setFileErr(null);
    if (cleanable) void look(true);
  }, [f.id, cleanable, look]);

  async function pickFile(file: File | undefined) {
    if (!file) return;
    setFileErr(null);
    try {
      const series = readFile(await file.text());
      setFileName(file.name);
      await look(false, manual, { series, source: file.name });
    } catch (e) {
      setFileName("");
      setFileErr((e as Error).message);
    }
  }

  const one = way && way !== "blank" ? p?.methods.find((m) => m.method === way && m.usable) : undefined;
  const fill = one?.values;
  const ready = way === "blank" || !!one;

  async function run(call: () => Promise<{ problems: string[]; note?: string; rules?: string[] }>) {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await call();
      if (r.problems.length) setErr(r.problems[0]);
      else {
        setMsg([...(r.rules ?? []).map((x) => x + ", from the next run."), r.note].filter(Boolean).join(" ") || null);
        setRev((v) => v + 1);
        onDone();
      }
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const commit = () =>
    run(() => (way === "blank" ? qualityApi.decide([f.id], "exclude", why || undefined) : qualityApi.fill(f.id, way, { ...more.current, other: p?.other ?? undefined, value: way === "manual" ? manual : undefined }, why || undefined)));
  const n = p ? p.samples.toLocaleString() + (p.samples === 1 ? " reading" : " readings") : "";
  const will = !ready
    ? "Pick a way to clean it above."
    : way === "blank"
      ? "The stretch will be marked as bad and left empty. What was measured is kept, and this can be undone."
      : `${WAYS[way as Way][0]} will ${p?.added ? "add" : "write"} ${n}, marked as estimated. What was measured is kept, and this can be undone.`;
  return (
    <div className="q-clean">
      <div className="q-head">
        <h2>
          {f.owner ? f.owner + " · " : ""}
          {f.point}
        </h2>
        <div className="q-says">
          <b>{KIND_WORDS[f.kind]}.</b> {cap(f.words)}, {span(f)}.{f.ended_at ? null : <span className="pill advisory">still going on</span>}
          {f.area === "utility" ? (
            <span className="pill q-utility" data-tip="this point is a meter's: its data is what an owner is billed and judged on">
              Utility
            </span>
          ) : null}
          {f.critical ? <CriticalPill /> : null}
        </div>
      </div>
      {err ? <div className="err">{err}</div> : null}

      <div className="q-step">
        <div className="q-step-head">
          <h3>{cleanable ? "1. Measured" : stored ? "As it is now" : "Measured"}</h3>
          <span className="muted">{stored ? "The bar along the bottom marks what was cleaned" : "The shaded stretch is what was found"}</span>
        </div>
        {s ? <Graph s={s} chosen={f} label={`${f.point} as measured`} /> : err ? null : <Loading />}
        {s ? (
          <div className="muted q-foot">
            {s.samples.toLocaleString()} samples{s.unit ? `, ${s.unit}` : ""}
            {s.bucket_s ? `; each value is ${Math.round(s.bucket_s / 60) || 1} min, drawn from its lowest to its highest` : ""}.{" "}
            {s.corrected?.length ? "A bar along the bottom marks samples already filled (estimated) or left blank. " : ""}
            {s.rolls_over_at ? `This counter rolls over at ${s.rolls_over_at.toLocaleString()}: a step back to zero there is not a fault. ` : ""}
            <Link to={trendsLink(f.point_id, { start: f.started_at, end: f.ended_at })} data-tip="this point around the finding, with other points beside it if you tick them">
              Open in Trends
            </Link>
            {operator ? (
              <>
                {" · "}
                <button className="q-link" onClick={() => onRule(f)} data-tip="change what counts as a problem for this point, on the Rules tab">
                  Change the rule for this point
                </button>
                {" · "}
                <button
                  className="q-link"
                  disabled={busy}
                  onClick={() => void run(() => qualityApi.setCritical({ point: f.point_id, critical: !f.critical, commit: true }))}
                  data-tip={f.critical ? "take this one point off the critical points: Plenum may then clean it on its own, if that is switched on" : "Plenum will never clean this point on its own, and what is found on it is listed first"}
                >
                  {f.critical ? "This point is not critical" : "Mark this point critical"}
                </button>
              </>
            ) : null}
          </div>
        ) : null}
      </div>

      {cleanable ? (
        <>
          <div className="q-step">
            <div className="q-step-head">
              <h3>2. Pick a way to clean it</h3>
            </div>
            {!p ? (
              err ? null : (
                <Loading />
              )
            ) : (
              <>
                <div className="q-ways">
                  {ORDER.map((k) => p.methods.find((m) => m.method === k)).map((m) => {
                    // a way that is only for running totals is not offered on a sensor
                    if (!m || (m.method === "spread" && !m.usable && (m.why_not ?? "").includes("not a running total"))) return null;
                    // a running total is filled by its total, never by a usual day or another point
                    if ((m.method === "typical" || m.method === "similar") && (m.why_not ?? "").includes("running total")) return null;
                    const on = m.usable || ASKED.includes(m.method);
                    return (
                      <button
                        key={m.method}
                        className={"q-way" + (way === m.method ? " on" : "")}
                        disabled={busy || !on}
                        aria-pressed={way === m.method}
                        data-tip={on ? WAYS[m.method][1] : (m.why_not ?? "")}
                        onClick={() => {
                          setWay(m.method);
                          // the first time, look at the equipment's other points for the closest
                          if (m.method === "similar" && !more.current.similar) void look(false, manual, { similar: true });
                        }}
                      >
                        <span>{WAYS[m.method][0]}</span>
                        {m.suggested ? <small>Plenum suggests</small> : m.hint ? <small>Try this first</small> : null}
                      </button>
                    );
                  })}
                  <button
                    className={"q-way" + (way === "blank" ? " on" : "")}
                    disabled={busy || f.kind === "missing"}
                    aria-pressed={way === "blank"}
                    data-tip={f.kind === "missing" ? "nothing arrived in this stretch, so there is nothing to mark as bad: it is already empty" : WAYS.blank[1]}
                    onClick={() => setWay("blank")}
                  >
                    <span>{WAYS.blank[0]}</span>
                  </button>
                  {way === "manual" ? (
                    <label className="q-manual">
                      Value
                      <input
                        type="number"
                        step="any"
                        aria-label="value to write"
                        value={value}
                        autoFocus
                        onChange={(e) => setValue(e.target.value)}
                        onBlur={() => void look(false, manual)}
                        onKeyDown={(e) => e.key === "Enter" && void look(false, manual)}
                      />
                      {p.unit ? <span className="muted">{p.unit}</span> : null}
                    </label>
                  ) : null}
                  {way === "similar" && p.others.length ? (
                    <label className="q-manual">
                      Point
                      <select aria-label="the point to work it out from" value={p.other ?? ""} onChange={(e) => void look(false, manual, { similar: true, other: e.target.value || undefined })}>
                        {p.other ? null : <option value="">Choose a point</option>}
                        {p.others.map((o) => (
                          <option key={o.point_id} value={o.point_id}>
                            {o.point} · moves with it {Math.round(o.match * 100)}%{o.usable ? "" : " (not close enough)"}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : null}
                  {way === "file" ? (
                    <label className="q-manual">
                      File
                      <input type="file" accept=".csv,.txt,text/csv,text/plain" aria-label="file of readings" onChange={(e) => void pickFile(e.target.files?.[0])} />
                    </label>
                  ) : null}
                </div>
                {way === "file" && fileErr ? <div className="err">{fileErr}</div> : null}
                <div className="muted q-foot">
                  {way
                    ? way === "manual" && !one
                      ? "Type the value, then press Enter to see it on the graph below."
                      : way === "file" && !fileName
                        ? `Choose a file with a time and a value on each line, with a comma between (a spreadsheet saved as CSV). A time that names no time zone is read as ${Intl.DateTimeFormat().resolvedOptions().timeZone} time.`
                        : (way === "similar" || way === "file") && !one
                          ? cap(p.methods.find((m) => m.method === way)?.why_not ?? "") + "."
                          : WAYS[way][1]
                    : p.suggested
                      ? ""
                      : "Plenum suggests none of them here: for a long stretch an honest gap is often better than an invented shape. Pick one to see what it would do."}
                </div>
              </>
            )}
          </div>

          <div className="q-step">
            <div className="q-step-head">
              <h3>3. After cleaning</h3>
              <span className="muted">{way === "blank" ? "The stretch is left empty" : "Green is what Plenum would write, marked as estimated"}</span>
            </div>
            {s ? ready ? <Graph s={s} chosen={f} fill={fill} after label={`${f.point} after cleaning`} /> : <Empty>Pick a way to clean it, and what it would do is drawn here before anything is written.</Empty> : null}
          </div>

          <div className="q-commit">
            <button className="primary" disabled={busy || !ready} onClick={() => void commit()}>
              Commit this fix
            </button>
            <span className="q-will">{will}</span>
            <input className="small q-why" placeholder="Why (optional)" value={why} onChange={(e) => setWhy(e.target.value)} aria-label="why" />
          </div>
        </>
      ) : null}

      {operator && !f.outcome && !over ? (
        <div className="q-step muted">This is still going on, so there is nothing to clean yet. It can be cleaned once good data returns. Until then, say below whether it needs a repair or the reading is real.</div>
      ) : null}

      {operator && !f.outcome ? (
        <div className="q-other">
          <span className="muted">Or it is not something to clean:</span>
          <button className="small" disabled={busy} onClick={() => void run(() => qualityApi.decide([f.id], "source", why || undefined))} data-tip="the sensor, the controller or the network is at fault. It stays listed while it goes on and closes when the data comes back good. Nothing in the store changes">
            Needs repair
          </button>
          <button className="small" disabled={busy} onClick={() => void run(() => qualityApi.decide([f.id], "dismiss", why || undefined, again))} data-tip="the reading is real. It leaves the list and no longer counts against the device's health">
            This reading is real
          </button>
          {f.kind === "custom" ? null : (
            <label className="muted" data-tip="with This reading is real: turn this check off for this point, as a rule on the Rules tab, so it is not found again">
              <input type="checkbox" checked={again} onChange={(e) => setAgain(e.target.checked)} /> and stop flagging it on this point
            </label>
          )}
        </div>
      ) : null}

      {f.outcome ? (
        <div className="q-commit done">
          <OutcomePill outcome={f.outcome} />
          <span className="q-will">
            {f.method ? `${f.method} · ` : ""}
            {f.decided_by === BY_RULE ? "by Plenum on its own, by your rule" : f.decided_by ? `by ${f.decided_by}` : ""}
            {f.decided_at ? ` · ${when(f.decided_at)}` : ""}
            {f.note ? ` · ${f.note}` : ""}
          </span>
          {operator ? (
            <button
              className="small"
              disabled={busy}
              onClick={() => void run(() => qualityApi.decide([f.id], "open"))}
              data-tip={stored ? "put the measured samples back in the store, and this back with what needs attention" : "put it back with what needs attention"}
            >
              {stored ? "Undo" : "Take back"}
            </button>
          ) : null}
        </div>
      ) : null}
      {msg ? <div className="muted q-foot">{msg}</div> : null}
    </div>
  );
}

// Every fill and exclusion made in the building, the newest first, each
// with its undo.
function History({ building, operator, onDone }: { building: string; operator: boolean; onDone: () => void }) {
  // a correction, or (0.34.1) several made together: one line either way
  type Line = { at: string; one?: QualityCorrection; many?: QualityBatch };
  const [rows, setRows] = useState<Line[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    qualityApi
      .corrections(building)
      .then((r) => {
        if (r.problems.length) return setErr(r.problems[0]);
        const lines: Line[] = [...r.corrections.map((c) => ({ at: c.made_at ?? "", one: c })), ...(r.batches ?? []).map((b) => ({ at: b.made_at ?? "", many: b }))];
        setRows(lines.sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0)));
      })
      .catch((e) => setErr((e as Error).message));
  }, [building]);
  useEffect(load, [load]);
  async function undo(c: QualityCorrection | QualityBatch) {
    setBusy(true);
    setErr(null);
    try {
      const r = "live" in c ? await qualityApi.undoBatch(c.id) : await qualityApi.undo(c.id);
      if (r.problems.length) setErr(r.problems[0]);
      load();
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  return (
    <div className="panel q-tab">
      <h2>History</h2>
      <div className="muted q-lead">Every time this building's data was cleaned: what was done, to which point, and by whom. Undo puts the measured samples back; the record stays.</div>
      {err ? <div className="err">{err}</div> : null}
      {!rows ? (
        <Loading />
      ) : !rows.length ? (
        <Empty>Nothing has been cleaned in this building yet.</Empty>
      ) : (
        <table className="checks q-table">
          <thead>
            <tr>
              <th>When</th>
              <th>Point</th>
              <th>What was done</th>
              <th>By</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map(({ one: c, many: b }) =>
              b ? (
                <tr key={b.id} className={b.live ? "" : "undone"}>
                  <td>{b.made_at ? when(b.made_at) : ""}</td>
                  <td>
                    {b.points.toLocaleString()} point{b.points === 1 ? "" : "s"} together
                  </td>
                  <td>
                    {cap(b.words.replace(/^[\d,]+ points? /, ""))}, {span({ started_at: b.first_ts, ended_at: b.last_ts })}
                    {!b.live ? (
                      <span className="muted"> · undone{b.undone_by ? " by " + b.undone_by : ""}{b.undone_at ? " · " + when(b.undone_at) : ""}</span>
                    ) : b.live < b.findings ? (
                      <span className="muted"> · {(b.findings - b.live).toLocaleString()} of them undone since</span>
                    ) : null}
                    {b.unfinished ? <span className="err"> · {b.unfinished.toLocaleString()} did not finish: undo it</span> : null}
                  </td>
                  <td className="muted">{b.made_by ?? ""}</td>
                  <td className="q-act">
                    {operator && b.live ? (
                      <button className="small" disabled={busy} onClick={() => void undo(b)} data-tip="put every one of these points back as it was measured">
                        Undo all
                      </button>
                    ) : null}
                  </td>
                </tr>
              ) : c ? (
  <tr key={c.id} className={c.state === "undone" ? "undone" : ""}>
                  <td>{c.made_at ? when(c.made_at) : ""}</td>
                  <td>{c.point}</td>
                  <td>
                    {c.outcome === "exclude" ? "Left blank" : c.words}
                    {c.source ? ` (${c.source})` : ""}: {c.samples.toLocaleString()} sample{c.samples === 1 ? "" : "s"} {c.outcome === "exclude" ? "marked as bad" : c.added ? "added" : "replaced"},{" "}
                    {span({ started_at: c.first_ts, ended_at: c.last_ts })}
                    {c.state === "undone" ? <span className="muted"> · undone{c.undone_by ? " by " + c.undone_by : ""}{c.undone_at ? " · " + when(c.undone_at) : ""}</span> : null}
                    {c.state === "writing" || c.state === "failed" ? <span className="err"> · did not finish{c.error ? ": " + c.error : ""}</span> : null}
                  </td>
                  <td className="muted" data-tip={c.auto ? `the owner's rule allowed it: the point had ${Math.floor(c.auto.days)} days of steady data and the limit was ${c.auto.limit_minutes} min` : undefined}>
                    {c.made_by ?? ""}
                  </td>
                  <td className="q-act">
                    {operator && c.state !== "undone" ? (
                      <button className="small" disabled={busy} onClick={() => void undo(c)}>
                        Undo
                      </button>
                    ) : null}
                  </td>
                </tr>
              ) : null,
            )}
          </tbody>
        </table>
      )}
    </div>
  );
}

// --- Rules: what counts as a problem ---------------------------------------------

const RULE_KINDS: [Exclude<QualityKind, "custom">, string, string][] = [
  ["range", "a value out of range", "Out of range"],
  ["missing", "missing data", "Missing data"],
  ["flatline", "a stuck value", "Stuck value"],
  ["spike", "a sudden spike", "Spike"],
  ["counter", "a counter fault", "Counter fault"],
];
const LOOKS: Record<string, string> = Object.fromEntries(RULE_KINDS.map(([k, , w]) => [k, w]));
// "a finding below 40 °F" reads as "Below 40 °F" under the heading "Found when"
const found = (words: string) => cap(words.replace(/^a finding (at |after )?/, ""));

// what the form starts from: nothing, a rule being changed, a default being
// changed, or one point (from a finding on the Clean tab)
export type RuleStart = { check?: string; group?: string; group_words?: string; unit?: string | null; rule?: QualityRule };

function RuleForm({ start, groups, onDone, onCancel }: { start: RuleStart; groups: QualityRuleGroup[]; onDone: () => void; onCancel: () => void }) {
  const r = start.rule;
  const [check, setCheck] = useState(start.check ?? "range");
  const [group, setGroup] = useState(start.group ?? "");
  const [unit, setUnit] = useState(start.unit ?? "");
  const [off, setOff] = useState(r?.off ?? false);
  const str = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(v));
  const [low, setLow] = useState(str(r?.low));
  const [high, setHigh] = useState(str(r?.high));
  const [size, setSize] = useState(str(r?.size));
  const [hours, setHours] = useState(str(r?.hours));
  const [zeroOk, setZeroOk] = useState(r?.zero_ok ?? true);
  const [intervals, setIntervals] = useState(str(r?.intervals));
  const [dry, setDry] = useState<QualityRuleSet | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const onePoint = group.startsWith("point:");
  const fixed = !!start.group; // the points were chosen before the form opened: a rule, a default, a finding's point
  const g = groups.find((x) => x.group === group);
  const units = onePoint ? [] : (g?.units ?? []);
  const n = (v: string) => (v.trim() === "" || !Number.isFinite(Number(v)) ? undefined : Number(v));
  const body = useMemo(
    (): Omit<QualityRuleIn, "commit"> => ({
      check,
      group,
      unit: onePoint ? undefined : unit || undefined,
      off,
      ...(off
        ? {}
        : check === "range"
          ? { low: n(low), high: n(high) }
          : check === "spike"
            ? { size: n(size) }
            : check === "flatline"
              ? { hours: n(hours), zero_ok: zeroOk }
              : check === "missing"
                ? { intervals: n(intervals) }
                : {}),
    }),
    [check, group, unit, onePoint, off, low, high, size, hours, zeroOk, intervals],
  );
  // enough is filled in to ask what it would cover
  const said =
    !!group &&
    (off ||
      check === "counter" ||
      (check === "range" && (body.low !== undefined || body.high !== undefined)) ||
      (check === "spike" && body.size !== undefined) ||
      (check === "flatline" && body.hours !== undefined) ||
      (check === "missing" && body.intervals !== undefined));
  // a dry run as the form is filled in: how many points, and what it replaces
  useEffect(() => {
    setDry(null);
    setErr(null);
    if (!said) return;
    const t = window.setTimeout(() => {
      qualityApi
        .setRule({ ...body, commit: false })
        .then((res) => (res.problems.length ? setErr(cap(res.problems[0])) : setDry(res)))
        .catch((e) => setErr((e as Error).message));
    }, 350);
    return () => window.clearTimeout(t);
  }, [body, said]);
  async function save() {
    setBusy(true);
    setErr(null);
    try {
      const res = await qualityApi.setRule({ ...body, commit: true });
      if (res.problems.length) setErr(cap(res.problems[0]));
      else onDone();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const u = unit ? " " + unit : units.length === 1 ? " " + units[0] : "";
  return (
    <div className="q-ruleform">
      <b>{r ? "Change this rule" : "New rule"}</b>
      <div className="q-sentence">
        <label htmlFor="q-r-check">Flag</label>
        <select id="q-r-check" value={check} onChange={(e) => setCheck(e.target.value)} disabled={!!r}>
          {RULE_KINDS.map(([k, w]) => (
            <option key={k} value={k}>
              {w}
            </option>
          ))}
        </select>
        <label htmlFor="q-r-group">on</label>
        {fixed ? (
          <b id="q-r-group">
            {start.group_words ?? r?.group_words ?? "these points"}
            {!r && !onePoint && start.unit ? ` in ${start.unit}` : ""}
          </b>
        ) : (
          <select id="q-r-group" value={group} onChange={(e) => (setGroup(e.target.value), setUnit(""))}>
            <option value="">choose the points…</option>
            {groups.map((x) => (
              <option key={x.group} value={x.group}>
                every {x.words} ({x.points.toLocaleString()})
              </option>
            ))}
          </select>
        )}
        {!fixed && units.length > 1 ? (
          <>
            <label htmlFor="q-r-unit">in</label>
            <select id="q-r-unit" value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="">any unit</option>
              {units.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </>
        ) : null}
        {off ? null : check === "range" ? (
          <>
            <label htmlFor="q-r-low">when it reads below</label>
            <input id="q-r-low" type="number" step="any" value={low} onChange={(e) => setLow(e.target.value)} />
            <label htmlFor="q-r-high">or above</label>
            <input id="q-r-high" type="number" step="any" value={high} onChange={(e) => setHigh(e.target.value)} />
            <span>{u}</span>
          </>
        ) : check === "spike" ? (
          <>
            <label htmlFor="q-r-size">when it jumps by more than</label>
            <input id="q-r-size" type="number" step="any" value={size} onChange={(e) => setSize(e.target.value)} />
            <span>{u} and comes straight back</span>
          </>
        ) : check === "flatline" ? (
          <>
            <label htmlFor="q-r-hours">when it has not changed for</label>
            <input id="q-r-hours" type="number" step="any" value={hours} onChange={(e) => setHours(e.target.value)} />
            <span>hours</span>
          </>
        ) : check === "missing" ? (
          <>
            <label htmlFor="q-r-int">when</label>
            <input id="q-r-int" type="number" step="1" min="2" value={intervals} onChange={(e) => setIntervals(e.target.value)} />
            <span>readings in a row do not arrive</span>
          </>
        ) : (
          <span>when a running total runs backwards or leaps</span>
        )}
      </div>
      {!off && check === "flatline" ? (
        <label className="muted">
          <input type="checkbox" checked={zeroOk} onChange={(e) => setZeroOk(e.target.checked)} /> A flat zero is fine: the equipment is off
        </label>
      ) : null}
      {!off && check === "range" ? <div className="muted">Leave one side empty to keep what Plenum already uses for it.</div> : null}
      {!off && check === "counter" ? <div className="muted">Use this for a group of points that count up when Plenum has not taken them for running totals. For one point, tick Totalized on the point instead: readers see that too.</div> : null}
      <label className="muted">
        <input type="checkbox" checked={off} onChange={(e) => setOff(e.target.checked)} /> Do not look for this on these points at all
      </label>
      <div className="q-covers">
        {err ? (
          <span className="err">{err}</span>
        ) : dry?.rule ? (
          <>
            This covers <b>{dry.rule.points.toLocaleString()}</b> point{dry.rule.points === 1 ? "" : "s"} with data in the store, in every building.
            {dry.before ? ` It replaces the rule these points have now (${found(dry.before).toLowerCase()}).` : ""} It is used from the next check, on new data; what was found before stays as it was.
          </>
        ) : (
          <span className="muted">{group ? "Fill in the rest of the sentence." : "Choose which points the rule is for."}</span>
        )}
      </div>
      <div className="row">
        <button className="primary" disabled={busy || !dry?.rule} onClick={() => void save()}>
          Save rule
        </button>
        <button disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}


// --- Rules: critical points, and what Plenum cleans without asking (0.33.0) ------

// 0.35.0: a rule written as a formula (a custom check), for what the sentence
// form cannot say. It is checked as it is typed, and can be tried on the
// building's last 31 days before it is saved.
const PIECES: [string, string][] = [
  ["value", "this reading"],
  ["previous", "the reading before it"],
  ["change", "this reading less the one before"],
  ["average(60)", "this point's average over the last 60 minutes: change the number for another span"],
  ["hour", "the time of day, 0 up to 24: half past seven is 7.5"],
  ["weekday", "the day of the week: monday, tuesday … sunday"],
  ["and", "both must be true"],
  ["or", "either may be true"],
  ["on", "for a point that is on or off"],
];
const LOOK_DAYS = 31;

function FormulaForm({ start, groups, building, onDone, onCancel }: { start: QualityCheck | null; groups: QualityRuleGroup[]; building: string; onDone: () => void; onCancel: () => void }) {
  const [name, setName] = useState(start?.name ?? "");
  const [group, setGroup] = useState(start?.group ?? "");
  const [unit, setUnit] = useState(start?.unit ?? "");
  const [condition, setCondition] = useState(start?.condition ?? "");
  const [minutes, setMinutes] = useState(start?.minutes ? String(start.minutes) : "");
  const [zone, setZone] = useState(start?.time_zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone);
  const [names, setNames] = useState<QualityCheckNames | null>(null);
  const [dry, setDry] = useState<QualityCheckSet | null>(null);
  const [seen, setSeen] = useState<QualityLook | null>(null);
  const [words, setWords] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  const onePoint = group.startsWith("point:");
  const g = groups.find((x) => x.group === group);
  const units = onePoint ? [] : (g?.units ?? []);
  const clock = /\b(hour|weekday)\b/i.test(condition); // it names the time: say where the time is read
  const mins = minutes.trim() === "" || !Number.isFinite(Number(minutes)) ? undefined : Number(minutes);
  const body = useMemo(
    () => ({ name: name.trim() || "New rule", group, condition, minutes: mins, unit: onePoint ? undefined : unit || undefined, time_zone: clock ? zone : undefined }),
    [name, group, condition, mins, unit, onePoint, clock, zone],
  );
  const said = !!group && condition.trim() !== "";

  // what the condition can name in [ ] for these points
  useEffect(() => {
    setNames(null);
    if (!group) return;
    qualityApi
      .checkNames(group, onePoint ? undefined : unit || undefined)
      .then(setNames)
      .catch(() => {});
  }, [group, unit, onePoint]);
  // checked as it is typed: what is wrong with it in words, or how many points it would check
  useEffect(() => {
    setDry(null);
    setSeen(null);
    setErr(null);
    if (!said) return;
    const t = window.setTimeout(() => {
      qualityApi
        .setCheck({ ...body, commit: false })
        .then((res) => (res.problems.length ? setErr(cap(res.problems[0].replace(/^the condition: /, ""))) : setDry(res)))
        .catch((e) => setErr((e as Error).message));
    }, 400);
    return () => window.clearTimeout(t);
  }, [body, said]);

  function put(text: string) {
    const el = box.current;
    const at = el ? el.selectionStart : condition.length;
    const end = el ? el.selectionEnd : condition.length;
    const before = condition.slice(0, at);
    const gap = before && !/[\s(]$/.test(before) ? " " : "";
    setCondition(before + gap + text + " " + condition.slice(end).replace(/^\s+/, ""));
    window.setTimeout(() => {
      el?.focus();
      const to = (before + gap + text + " ").length;
      el?.setSelectionRange(to, to);
    }, 0);
  }
  async function tryIt() {
    setBusy(true);
    setErr(null);
    try {
      const res = await qualityApi.lookCheck({ building, group, condition, minutes: mins, unit: body.unit, time_zone: body.time_zone, days: LOOK_DAYS });
      if (res.problems.length) setErr(cap(res.problems[0].replace(/^the condition: /, "")));
      else setSeen(res);
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  async function save() {
    setBusy(true);
    setErr(null);
    try {
      const res = await qualityApi.setCheck({ ...body, name: name.trim(), commit: true });
      if (res.problems.length) setErr(cap(res.problems[0]));
      else onDone();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const ask = () => {
    const t = words.trim();
    if (!t) return;
    const on = g ? ` for every ${g.words}` : "";
    window.dispatchEvent(new CustomEvent(ASK_AGENT, { detail: `Write a custom data quality check${on}: ${t}. Try it on the last ${LOOK_DAYS} days first and show me what it would have flagged before you save it.` }));
    setWords("");
  };
  const points = new Set(seen?.found.map((x) => x.point_id)).size;
  return (
    <div className="q-ruleform">
      <b>{start ? `Change "${start.name}"` : "New rule, written as a formula"}</b>
      <div className="muted">A formula says when a reading is bad. Use it when the sentence under Add a rule cannot say it: two points at once, a time of day, an average.</div>
      <div className="q-sentence">
        <label htmlFor="q-f-name">Call it</label>
        <input id="q-f-name" className="q-f-name" value={name} maxLength={80} disabled={!!start} placeholder="Zone runs hot" onChange={(e) => setName(e.target.value)} />
        <label htmlFor="q-f-group">and check</label>
        <select id="q-f-group" value={group} onChange={(e) => (setGroup(e.target.value), setUnit(""))}>
          <option value="">choose the points…</option>
          {start && !groups.some((x) => x.group === start.group) ? <option value={start.group}>{start.group_words}</option> : null}
          {groups.map((x) => (
            <option key={x.group} value={x.group}>
              every {x.words} ({x.points.toLocaleString()})
            </option>
          ))}
        </select>
        {units.length > 1 ? (
          <>
            <label htmlFor="q-f-unit">in</label>
            <select id="q-f-unit" value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="">any unit</option>
              {units.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </>
        ) : null}
      </div>
      <label htmlFor="q-f-cond">Flag a reading when</label>
      <textarea id="q-f-cond" ref={box} className="q-f-cond" rows={2} spellCheck={false} value={condition} placeholder="value > 85 and [Supply Fan Run Status] = off" onChange={(e) => setCondition(e.target.value)} />
      <div className="q-pieces">
        {PIECES.map(([w, tip]) => (
          <button key={w} className="small" data-tip={tip} onClick={() => put(w)}>
            {w}
          </button>
        ))}
        {names?.names.length ? (
          <select aria-label="insert a point" value="" onChange={(e) => e.target.value && put(`[${e.target.value}]`)} data-tip="another point of the same equipment, read at the same moment">
            <option value="">Insert a point…</option>
            {names.names.map((x) => (
              <option key={x.kind + x.name} value={x.name}>
                {x.name} ({x.points.toLocaleString()} of {names.points.toLocaleString()} have one)
              </option>
            ))}
          </select>
        ) : null}
      </div>
      <div className="q-sentence q-f-more">
        <label htmlFor="q-f-min">for at least</label>
        <input id="q-f-min" type="number" min="0" step="any" value={minutes} placeholder="0" onChange={(e) => setMinutes(e.target.value)} />
        <span>minutes in a row</span>
        {clock ? (
          <>
            <label htmlFor="q-f-zone" data-tip="hour and weekday are read in this time zone">
              with hours in
            </label>
            <input id="q-f-zone" className="q-f-name" value={zone} onChange={(e) => setZone(e.target.value)} />
          </>
        ) : null}
      </div>
      <div className="q-covers">
        {err ? (
          <span className="err">{err}</span>
        ) : dry?.check ? (
          <>
            This reads as <code>{dry.check.words}</code>. It would check <b>{dry.check.checked.toLocaleString()}</b>
            {dry.check.checked < dry.check.points ? ` of ${dry.check.points.toLocaleString()}` : ""} point{dry.check.points === 1 ? "" : "s"}, in every building.
            {dry.check.checked < dry.check.points ? " The rest have no point the formula names in [ ] on their equipment, or more than one." : ""}
            {dry.before ? ` It replaces what "${dry.check.name}" looks for now.` : ""}
          </>
        ) : (
          <span className="muted">{group ? "Type the formula, or press the words above to build it." : "Choose which points the rule is for."}</span>
        )}
      </div>
      {seen ? (
        <div className="q-tried">
          <b>
            {seen.total
              ? `In the last ${LOOK_DAYS} days this would have flagged ${seen.total.toLocaleString()} time${seen.total === 1 ? "" : "s"} on ${points.toLocaleString()}${seen.truncated ? " or more" : ""} of this building's ${seen.checked.toLocaleString()} point${seen.checked === 1 ? "" : "s"}.`
              : `In the last ${LOOK_DAYS} days this would have flagged nothing on this building's ${seen.checked.toLocaleString()} point${seen.checked === 1 ? "" : "s"}.`}
          </b>
          {seen.found.slice(0, 8).map((x, i) => (
            <div key={i}>
              <Link to={trendsLink(x.point_id, { start: x.started_at, end: x.ended_at })} data-tip="see it on the graph">
                {x.owner ? x.owner + " · " : ""}
                {x.point}
              </Link>
              <span className="muted">
                {" "}
                {span(x)}, read {x.low === null ? "" : num(x.low)}
                {x.high !== null && x.high !== x.low ? ` to ${num(x.high)}` : ""}
                {x.unit ? ` ${x.unit}` : ""}
              </span>
            </div>
          ))}
          {seen.total > 8 ? <div className="muted">and {(seen.total - 8).toLocaleString()} more</div> : null}
        </div>
      ) : null}
      <div className="row">
        <button disabled={busy || !dry?.check || !building} onClick={() => void tryIt()} data-tip={building ? "run it over this building's last 31 days: nothing is saved and nothing is flagged" : "choose a building at the top of the page first"}>
          Try it on the last 31 days
        </button>
        <button className="primary" disabled={busy || !dry?.check || !name.trim()} onClick={() => void save()}>
          Save rule
        </button>
        <button disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
      {start ? null : (
        <div className="q-sentence q-f-more">
          <label htmlFor="q-f-words" className="muted">
            Or say it in words:
          </label>
          <input id="q-f-words" className="q-f-words" value={words} placeholder="flag a discharge temperature above 85 while the fan is off" onChange={(e) => setWords(e.target.value)} onKeyDown={(e) => e.key === "Enter" && ask()} />
          <button className="small" disabled={!words.trim()} onClick={ask} data-tip="hands it to the assistant beside the page, if one is set up, which writes the formula and tries it">
            Ask the assistant
          </button>
        </div>
      )}
    </div>
  );
}

function CriticalPanel({ operator, rev }: { operator: boolean; rev: number }) {
  const [got, setGot] = useState<QualityCriticals | null>(null);
  const [adding, setAdding] = useState(false);
  const [group, setGroup] = useState("");
  const [on, setOn] = useState("");
  const [dry, setDry] = useState<QualityCriticalSet | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    qualityApi
      .critical()
      .then(setGot)
      .catch((e) => setErr((e as Error).message));
  }, []);
  useEffect(load, [load, rev]);
  // the line as it would be, with how many points it covers, before it is saved
  useEffect(() => {
    setDry(null);
    setErr(null);
    if (!adding || (!group && !on)) return;
    let live = true;
    qualityApi
      .setCritical({ group: group || undefined, on: on || undefined })
      .then((r) => live && (r.problems.length ? setErr(cap(r.problems[0])) : setDry(r)))
      .catch((e) => live && setErr((e as Error).message));
    return () => {
      live = false;
    };
  }, [adding, group, on]);
  async function act(body: Parameters<typeof qualityApi.setCritical>[0]) {
    setBusy(true);
    setErr(null);
    try {
      const r = await qualityApi.setCritical({ ...body, commit: true });
      if (r.problems.length) setErr(cap(r.problems[0]));
      else {
        setAdding(false);
        setGroup("");
        setOn("");
      }
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  return (
    <div className="panel q-tab">
      <div className="q-tab-head">
        <div>
          <h2>Critical points</h2>
          <div className="muted q-lead">
            Points you cannot afford to have wrong, such as meters and the main plant and air handler readings. What is found on them is listed first, and Plenum never cleans them on its own.
            {got ? ` ${got.points.toLocaleString()} point${got.points === 1 ? " is" : "s are"} critical now.` : ""}
          </div>
        </div>
        {operator && !adding ? (
          <button className="primary" onClick={() => setAdding(true)}>
            Add critical points
          </button>
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}
      {adding && got ? (
        <div className="q-ruleform">
          <div className="q-sentence">
            <label htmlFor="q-c-group">Treat as critical</label>
            <select id="q-c-group" value={group} onChange={(e) => setGroup(e.target.value)}>
              <option value="">every point</option>
              {got.groups.map((x) => (
                <option key={x.group} value={x.group}>
                  every {x.words} ({x.points.toLocaleString()})
                </option>
              ))}
            </select>
            <label htmlFor="q-c-on">on</label>
            <select id="q-c-on" value={on} onChange={(e) => setOn(e.target.value)}>
              <option value="">anything</option>
              {got.on.map((x) => (
                <option key={x.on} value={x.on}>
                  any {x.words} ({x.points.toLocaleString()})
                </option>
              ))}
            </select>
          </div>
          <div className="q-covers">
            {dry?.line ? (
              <>
                This covers <b>{dry.line.points.toLocaleString()}</b> point{dry.line.points === 1 ? "" : "s"} with data in the store, in every building.
              </>
            ) : (
              <span className="muted">Choose a kind of point, what it is on, or both.</span>
            )}
          </div>
          <div className="row">
            <button className="primary" disabled={busy || !dry?.line} onClick={() => void act({ group: group || undefined, on: on || undefined })}>
              Save
            </button>
            <button disabled={busy} onClick={() => setAdding(false)}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {!got ? (
        <Loading />
      ) : (
        <table className="checks q-table">
          <thead>
            <tr>
              <th>Points</th>
              <th>On</th>
              <th data-tip="points with data in the store that the line covers now">Covers</th>
              <th>Set by</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {got.lines.map((x) => (
              <tr key={x.id}>
                <td>
                  {x.group_words}
                  {x.point_id && !x.critical ? <span className="muted"> · not critical</span> : null}
                  {x.problem ? (
                    <span className="pill advisory" data-tip={x.problem}>
                      {" "}
                      not in use
                    </span>
                  ) : null}
                </td>
                <td>{x.point_id ? <span className="muted">this one point</span> : x.on ? `Any ${x.on_words}` : "Anything"}</td>
                <td>{x.points.toLocaleString()}</td>
                <td className="muted">
                  {x.origin === "plenum" ? "Plenum" : (x.set_by ?? "")}
                  {x.origin !== "plenum" && x.set_at ? ` · ${utc(x.set_at).toLocaleDateString()}` : ""}
                </td>
                <td className="q-act">
                  {operator ? (
                    <button className="small" disabled={busy} onClick={() => void act({ group: x.group ?? undefined, on: x.on ?? undefined, point: x.point_id ?? undefined, remove: true })}>
                      Remove
                    </button>
                  ) : null}
                </td>
              </tr>
            ))}
            {got.lines.length ? null : (
              <tr>
                <td colSpan={5} className="muted">
                  No point is critical.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
    </div>
  );
}

const AUTO_KINDS: [QualityAutoKind, string, string][] = [
  ["missing", "Short gaps", "missing data is filled in"],
  ["spike", "Spikes", "the jump is taken out"],
  ["counter", "Counter faults", "a meter total that leapt is spread evenly"],
  ["range", "Out-of-range readings", "replaced by a straight line; this can hide a sensor that is failing"],
];
const AUTO_NUMBERS = ["established_days", "long_days", "short_minutes", "long_minutes", "per_day"] as const;
// why a finding was left for a person, as the page says it

function AutoPanel({ operator, onDone }: { operator: boolean; onDone: () => void }) {
  const [got, setGot] = useState<QualityAuto | null>(null);
  const [edit, setEdit] = useState<QualityAutoIn>({});
  const [dry, setDry] = useState<QualityAuto | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    qualityApi
      .auto()
      .then(setGot)
      .catch((e) => setErr((e as Error).message));
  }, []);
  useEffect(load, [load]);
  const changed = Object.keys(edit).length > 0;
  const key = JSON.stringify(edit);
  // what the next check would clean with the switches as they are on screen
  useEffect(() => {
    setDry(null);
    setErr(null);
    if (!changed) return;
    let live = true;
    const t = window.setTimeout(() => {
      qualityApi
        .setAuto(JSON.parse(key) as QualityAutoIn)
        .then((r) => live && (r.problems.length ? setErr(cap(r.problems[0])) : setDry(r)))
        .catch((e) => live && setErr((e as Error).message));
    }, 350);
    return () => {
      live = false;
      window.clearTimeout(t);
    };
  }, [key, changed]);
  if (!got) return <div className="panel q-tab">{err ? <div className="err">{err}</div> : <Loading />}</div>;
  const now = { ...got.auto, ...edit };
  const set = (patch: QualityAutoIn) => {
    const next: Record<string, unknown> = { ...edit, ...patch };
    // what is back to how it is saved is not a change
    for (const k of Object.keys(next)) if (next[k] === (got.auto as Record<string, unknown>)[k]) delete next[k];
    setEdit(next as QualityAutoIn);
  };
  const num = (k: (typeof AUTO_NUMBERS)[number], id: string) => (
    <input
      id={id}
      type="number"
      min="1"
      step="1"
      disabled={!operator}
      value={Number.isFinite(now[k]) ? now[k] : ""}
      onChange={(e) => set({ [k]: e.target.value === "" ? NaN : Math.round(Number(e.target.value)) })}
    />
  );
  async function save() {
    setBusy(true);
    setErr(null);
    try {
      const r = await qualityApi.setAuto({ ...edit, commit: true });
      if (r.problems.length) setErr(cap(r.problems[0]));
      else {
        setEdit({});
        setGot(r);
        onDone();
      }
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const shown = dry ?? got;
  const would = shown.would;
  const anyKind = AUTO_KINDS.some(([k]) => now[k]);
  return (
    <div className="panel q-tab">
      <div className="q-tab-head">
        <div>
          <h2>What Plenum cleans without asking</h2>
          <div className="muted q-lead">
            Plenum can apply its own suggested fix to small, ordinary problems, so they never reach your list. It only does so on points that are not critical, that it can classify, and that have a steady history. Every fix is recorded, marked "Cleaned by Plenum", and can be undone.
          </div>
        </div>
        <label className={"q-switch" + (now.on ? " on" : "")}>
          <input type="checkbox" checked={now.on} disabled={!operator} onChange={(e) => set({ on: e.target.checked })} /> {now.on ? "On" : "Off"}
        </label>
      </div>
      <div className={"q-auto" + (now.on ? "" : " off")}>
        <div className="q-auto-kinds">
          {AUTO_KINDS.map(([k, name, what]) => (
            <label key={k}>
              <input type="checkbox" checked={now[k]} disabled={!operator} onChange={(e) => set({ [k]: e.target.checked })} />
              <span>
                <b>{name}</b>
                <span className="muted"> · {what}</span>
              </span>
            </label>
          ))}
          <div className="muted">A stuck value is never cleaned: a sensor that is stuck needs repair.</div>
        </div>
        <div className="q-sentence q-auto-limits">
          <label htmlFor="q-a-est">Leave a point alone until it has</label>
          {num("established_days", "q-a-est")}
          <span>days of steady data. Then clean problems up to</span>
          {num("short_minutes", "q-a-short")}
          <span>minutes long. After</span>
          {num("long_days", "q-a-long")}
          <span>days, up to</span>
          {num("long_minutes", "q-a-longm")}
          <span>minutes. Stop after</span>
          {num("per_day", "q-a-day")}
          <span>fixes on one point in a day.</span>
        </div>
        <div className="muted q-lead">A point starts over when its unit, adjustment or binding changes. Two hours is the most Plenum will ever fill on its own.</div>
      </div>
      <div className="q-covers">
        {err ? (
          <span className="err">{err}</span>
        ) : changed && !dry ? (
          <span className="muted">Counting what this would clean…</span>
        ) : !now.on ? (
          <>Plenum cleans nothing on its own. {got.cleaned_7d ? `What it cleaned before stays until it is undone (${got.cleaned_7d} in the last 7 days).` : ""}</>
        ) : !anyKind ? (
          <>Tick at least one kind of problem for Plenum to clean.</>
        ) : would ? (
          <>
            {changed ? would.words.replace(/^The next check/, "With these settings, the next check") : would.words}
            {!changed && got.cleaned_7d ? ` Plenum cleaned ${got.cleaned_7d.toLocaleString()} in the last 7 days.` : ""}
          </>
        ) : (
          <span className="muted">{shown.note}</span>
        )}
      </div>
      {operator && changed ? (
        <div className="row">
          <button className="primary" disabled={busy || !dry} onClick={() => void save()}>
            Save
          </button>
          <button disabled={busy} onClick={() => setEdit({})}>
            Cancel
          </button>
        </div>
      ) : null}
      {got.auto.set_by ? (
        <div className="muted q-lead">
          Last changed by {got.auto.set_by}
          {got.auto.set_at ? ` · ${utc(got.auto.set_at).toLocaleDateString()}` : ""}.
        </div>
      ) : null}
    </div>
  );
}

// A rule that learns (0.37.0): nobody says what is wrong. Plenum takes what
// is usual from each point's own history and flags what is far from it.
const LEARNS: [QualityLearn, string, string][] = [
  ["unusual", "readings far from what the point has read lately", "An hour far outside what this point read at the same time of day in the two weeks before. A sensor reading 95 in a room that sits between 68 and 74. A room that warms up every morning is usual in the morning."],
  ["pattern", "readings that are wrong for the time of the week", "An hour far from what this point reads at that time of the week, taken from the four weeks before. A fan that runs at night, or a room that never warms up on a Monday."],
  ["shift", "a point that moved to a new level and stayed", "Two days running that are both higher, or both lower, than the two weeks before. A sensor that drifted, or a setpoint somebody changed."],
];
const LEVELS: [QualityLevel, string][] = [
  ["low", "only when it is far off"],
  ["normal", "normally"],
  ["high", "easily"],
];

function LearnForm({ start, groups, building, onDone, onCancel }: { start: QualityCheck | null; groups: QualityRuleGroup[]; building: string; onDone: () => void; onCancel: () => void }) {
  const [name, setName] = useState(start?.name ?? "");
  const [group, setGroup] = useState(start?.group ?? "");
  const [unit, setUnit] = useState(start?.unit ?? "");
  const [method, setMethod] = useState<QualityLearn>(start?.method ?? "unusual");
  const [level, setLevel] = useState<QualityLevel>(start?.level ?? "normal");
  const [hours, setHours] = useState(start ? String(start.minutes / 60) : "2");
  const [least, setLeast] = useState(start?.least ? String(start.least) : "");
  const [dry, setDry] = useState<QualityCheckSet | null>(null);
  const [seen, setSeen] = useState<QualityLook | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const onePoint = group.startsWith("point:");
  const kinds = groups.filter((x) => x.target === "class"); // it reads each point's history: a kind of point, not every number
  const units = onePoint ? [] : (kinds.find((x) => x.group === group)?.units ?? []);
  const h = Number(hours);
  const mins = method === "shift" ? undefined : Number.isFinite(h) && hours.trim() !== "" ? Math.round(h) * 60 : 120;
  const far = least.trim() !== "" && Number.isFinite(Number(least)) && Number(least) > 0 ? Number(least) : undefined;
  const body = useMemo(
    () => ({ name: name.trim() || "New rule", group, method, level, minutes: mins, least: far, unit: onePoint ? undefined : unit || undefined }),
    [name, group, method, level, mins, far, unit, onePoint],
  );
  useEffect(() => {
    setDry(null);
    setSeen(null);
    setErr(null);
    if (!group) return;
    const t = window.setTimeout(() => {
      qualityApi
        .setCheck({ ...body, commit: false })
        .then((res) => (res.problems.length ? setErr(cap(res.problems[0])) : setDry(res)))
        .catch((e) => setErr((e as Error).message));
    }, 300);
    return () => window.clearTimeout(t);
  }, [body, group]);
  async function tryIt() {
    setBusy(true);
    setErr(null);
    try {
      const res = await qualityApi.lookCheck({ building, group, method, level, minutes: mins, least: far, unit: body.unit, days: LOOK_DAYS });
      if (res.problems.length) setErr(cap(res.problems[0]));
      else setSeen(res);
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  async function save() {
    setBusy(true);
    setErr(null);
    try {
      const res = await qualityApi.setCheck({ ...body, name: name.trim(), commit: true });
      if (res.problems.length) setErr(cap(res.problems[0]));
      else onDone();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  const points = new Set(seen?.found.map((x) => x.point_id)).size;
  return (
    <div className="q-ruleform">
      <b>{start ? `Change "${start.name}"` : "New rule that learns what is usual"}</b>
      <div className="muted">You do not say what is wrong. Plenum takes what is usual from each point's own history, and flags what is far from it. A point is left alone until it has enough history, and nothing is cleaned by this rule: it only adds to the list.</div>
      <div className="q-sentence">
        <label htmlFor="q-l-name">Call it</label>
        <input id="q-l-name" className="q-f-name" value={name} maxLength={80} disabled={!!start} placeholder="Odd room temperatures" onChange={(e) => setName(e.target.value)} />
        <label htmlFor="q-l-group">and check</label>
        <select id="q-l-group" value={group} onChange={(e) => (setGroup(e.target.value), setUnit(""))}>
          <option value="">choose the points…</option>
          {start && !kinds.some((x) => x.group === start.group) ? <option value={start.group}>{start.group_words}</option> : null}
          {kinds.map((x) => (
            <option key={x.group} value={x.group}>
              every {x.words} ({x.points.toLocaleString()})
            </option>
          ))}
        </select>
        {units.length > 1 ? (
          <>
            <label htmlFor="q-l-unit">in</label>
            <select id="q-l-unit" value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="">any unit</option>
              {units.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </>
        ) : null}
      </div>
      <div className="q-sentence">
        <label htmlFor="q-l-method">Flag</label>
        <select id="q-l-method" value={method} onChange={(e) => setMethod(e.target.value as QualityLearn)}>
          {LEARNS.map(([m, w]) => (
            <option key={m} value={m}>
              {w}
            </option>
          ))}
        </select>
        <label htmlFor="q-l-level" data-tip="how far from usual a reading must be. Try it below, and pick the one that flags what you would want to look at">
          and flag
        </label>
        <select id="q-l-level" value={level} onChange={(e) => setLevel(e.target.value as QualityLevel)}>
          {LEVELS.map(([l, w]) => (
            <option key={l} value={l}>
              {w}
            </option>
          ))}
        </select>
        {method === "shift" ? null : (
          <>
            <label htmlFor="q-l-hours">when it lasts at least</label>
            <input id="q-l-hours" type="number" min="1" max="168" step="1" value={hours} onChange={(e) => setHours(e.target.value)} />
            <span>hours</span>
          </>
        )}
      </div>
      <div className="q-sentence q-f-more">
        <label htmlFor="q-l-least" data-tip="in the point's own unit: 2 for two degrees, counted from the nearest edge of the usual range. Plenum already ignores very small moves; use this when you know how big a difference matters to you">
          and only when it is outside the usual range by at least
        </label>
        <input id="q-l-least" type="number" min="0" step="any" value={least} placeholder="any" onChange={(e) => setLeast(e.target.value)} />
        <span className="muted">in the point's own unit (leave empty to let Plenum decide)</span>
      </div>
      <div className="muted">{LEARNS.find(([m]) => m === method)?.[2]}</div>
      <div className="q-covers">
        {err ? (
          <span className="err">{err}</span>
        ) : dry?.check ? (
          <>
            It would watch <b>{dry.check.checked.toLocaleString()}</b> point{dry.check.checked === 1 ? "" : "s"}, in every building.
            {dry.before ? ` It replaces what "${dry.check.name}" looks for now.` : ""}
          </>
        ) : (
          <span className="muted">Choose which points the rule is for.</span>
        )}
      </div>
      {seen ? (
        <div className="q-tried">
          <b>
            {seen.total
              ? `In the last ${LOOK_DAYS} days this would have flagged ${seen.total.toLocaleString()} time${seen.total === 1 ? "" : "s"} on ${points.toLocaleString()}${seen.truncated ? " or more" : ""} of this building's ${seen.checked.toLocaleString()} point${seen.checked === 1 ? "" : "s"}.`
              : `In the last ${LOOK_DAYS} days this would have flagged nothing on this building's ${seen.checked.toLocaleString()} point${seen.checked === 1 ? "" : "s"}. A point with little history is not flagged yet.`}
          </b>
          {seen.found.slice(0, 8).map((x, i) => (
            <div key={i}>
              <Link to={trendsLink(x.point_id, { start: x.started_at, end: x.ended_at })} data-tip="see it on the graph">
                {x.owner ? x.owner + " · " : ""}
                {x.point}
              </Link>
              <span className="muted">
                {" "}
                {span(x)}, read {x.low === null ? "" : num(x.low)}
                {x.high !== null && x.high !== x.low ? ` to ${num(x.high)}` : ""}
                {x.unit ? ` ${x.unit}` : ""}
                {x.usual_low !== null && x.usual_high !== null ? ` where ${num(x.usual_low)} to ${num(x.usual_high)} is usual` : ""}
              </span>
            </div>
          ))}
          {seen.total > 8 ? <div className="muted">and {(seen.total - 8).toLocaleString()} more</div> : null}
        </div>
      ) : null}
      <div className="row">
        <button disabled={busy || !dry?.check || !building} onClick={() => void tryIt()} data-tip={building ? "run it over this building's last 31 days: nothing is saved and nothing is flagged" : "choose a building at the top of the page first"}>
          Try it on the last 31 days
        </button>
        <button className="primary" disabled={busy || !dry?.check || !name.trim()} onClick={() => void save()}>
          Save rule
        </button>
        <button disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}
function Rules({ operator, start, building, onStarted, onAuto }: { operator: boolean; start: RuleStart | null; building: string; onStarted: () => void; onAuto: () => void }) {
  const [got, setGot] = useState<QualityRules | null>(null);
  const [checks, setChecks] = useState<QualityCheck[] | null>(null);
  const [groups, setGroups] = useState<QualityRuleGroup[]>([]);
  const [form, setForm] = useState<RuleStart | null>(null);
  const [formula, setFormula] = useState<QualityCheck | "new" | null>(null);
  const [learn, setLearn] = useState<QualityCheck | "new" | null>(null);
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    qualityApi
      .rules()
      .then(setGot)
      .catch((e) => setErr((e as Error).message));
    qualityApi
      .checks()
      .then((r) => setChecks(r.checks))
      .catch((e) => setErr((e as Error).message));
    qualityApi
      .ruleGroups()
      .then((r) => setGroups(r.groups))
      .catch(() => {});
  }, []);
  useEffect(load, [load]);
  // arriving from a finding on the Clean tab: the form opens for its point
  useEffect(() => {
    if (start) {
      setForm(start);
      onStarted();
    }
  }, [start, onStarted]);
  async function act(call: () => Promise<{ problems: string[] }>) {
    setBusy(true);
    setErr(null);
    try {
      const r = await call();
      if (r.problems.length) setErr(cap(r.problems[0]));
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  }
  return (
    <div className="q-rules">
    <div className="panel q-tab">
      <div className="q-tab-head">
        <div>
          <h2>What counts as a problem</h2>
          <div className="muted q-lead">
            Plenum comes with rules for each kind of point. Add your own, or change one for a kind of point or for a single point; the most specific rule wins. Rules are for every building.
          </div>
        </div>
        {operator && !form && !formula && !learn ? (
          <div className="row">
            <button className="primary" onClick={() => setForm({})}>
              Add a rule
            </button>
            <button onClick={() => setFormula("new")} data-tip="for what Add a rule cannot say: two points at once, a time of day, an average">
              Write a formula
            </button>
            <button onClick={() => setLearn("new")} data-tip="for what nobody can put a number on: Plenum takes what is usual from each point's own history and flags what is far from it">
              Learn what is usual
            </button>
          </div>
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}
      {learn ? (
        <LearnForm
          key={learn === "new" ? "new" : learn.id}
          start={learn === "new" ? null : learn}
          groups={groups}
          building={building}
          onCancel={() => setLearn(null)}
          onDone={() => {
            setLearn(null);
            load();
          }}
        />
      ) : null}
      {formula ? (
        <FormulaForm
          key={formula === "new" ? "new" : formula.id}
          start={formula === "new" ? null : formula}
          groups={groups}
          building={building}
          onCancel={() => setFormula(null)}
          onDone={() => {
            setFormula(null);
            load();
          }}
        />
      ) : null}
      {form ? (
        <RuleForm
          key={(form.rule?.id ?? "") + (form.group ?? "") + (form.check ?? "")}
          start={form}
          groups={groups}
          onCancel={() => setForm(null)}
          onDone={() => {
            setForm(null);
            load();
          }}
        />
      ) : null}
      {!got || !checks ? (
        <Loading />
      ) : (
        <table className="checks q-table">
          <thead>
            <tr>
              <th>Looks for</th>
              <th>On</th>
              <th>Found when</th>
              <th data-tip="points with data in the store that the rule covers now">Covers</th>
              <th>Set by</th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr className="q-sub">
              <td colSpan={6}>Your rules</td>
            </tr>
            {got.rules.map((r) => (
              <tr key={r.id}>
                <td>{LOOKS[r.check]}</td>
                <td>{cap(r.group_words)}</td>
                <td>
                  {r.problem ? (
                    <span className="pill advisory" data-tip={r.problem}>
                      not in use
                    </span>
                  ) : r.off ? (
                    "Not looked for"
                  ) : (
                    found(r.words)
                  )}
                </td>
                <td>{r.points.toLocaleString()}</td>
                <td className="muted">
                  {r.set_by ?? ""}
                  {r.set_at ? ` · ${utc(r.set_at).toLocaleDateString()}` : ""}
                </td>
                <td className="q-act">
                  {operator ? (
                    <>
                      <button className="small" disabled={busy} onClick={() => setForm({ check: r.check, group: r.group, unit: r.unit, rule: r })}>
                        Change
                      </button>
                      <button className="small" disabled={busy} onClick={() => void act(() => qualityApi.setRule({ check: r.check, group: r.group, unit: r.unit ?? undefined, remove: true, commit: true }))} data-tip="these points go back to the next rule that covers them, or to the one Plenum comes with">
                        Remove
                      </button>
                    </>
                  ) : null}
                </td>
              </tr>
            ))}
            {checks.map((c) => (
              <tr key={c.id}>
                <td data-tip={c.method ? "a rule that learns what is usual for each point, and flags what is far from it" : "a check of your own: a condition that is true of bad data, for a group of points"}>{c.name}</td>
                <td>{cap(c.group_words)}</td>
                <td>
                  {c.problem ? (
                    <span className="pill advisory" data-tip={c.problem}>
                      not in use
                    </span>
                  ) : (
                    <>
                      {c.method ? cap(c.words) : <code>{c.words}</code>}
                      {c.off ? <span className="pill advisory"> off</span> : null}
                    </>
                  )}
                </td>
                <td data-tip="points the check runs on, of those in its group. A point is left out when its equipment has no point the condition names in [ ], or more than one">
                  {c.checked.toLocaleString()}
                  {c.checked < c.points ? <span className="muted"> of {c.points.toLocaleString()}</span> : null}
                </td>
                <td className="muted">{c.set_by ?? ""}</td>
                <td className="q-act">
                  {operator ? (
                    <>
                      <button className="small" disabled={busy} onClick={() => (setForm(null), c.method ? (setFormula(null), setLearn(c)) : (setLearn(null), setFormula(c)))}>
                        Change
                      </button>
                      <button className="small" disabled={busy} onClick={() => void act(() => qualityApi.removeCheck(c.name))} data-tip="what it found stays listed; it finds nothing more">
                        Remove
                      </button>
                    </>
                  ) : null}
                </td>
              </tr>
            ))}
            {got.rules.length || checks.length ? null : (
              <tr>
                <td colSpan={6} className="muted">
                  None yet. The rules Plenum comes with decide for every point.
                </td>
              </tr>
            )}
            <tr className="q-sub">
              <td colSpan={6}>
                <button className="small" onClick={() => setAll(!all)} aria-expanded={all}>
                  {all ? "Hide the rules Plenum comes with" : `Show the ${got.defaults.length} rules Plenum comes with`}
                </button>
              </td>
            </tr>
            {all
              ? got.defaults.map((d, i) => (
                  <tr key={i}>
                    <td>{LOOKS[d.check]}</td>
                    <td>
                      {d.group_words}
                      {d.unit ? <span className="muted"> in {d.unit}</span> : null}
                    </td>
                    <td>{found(d.words)}</td>
                    <td />
                    <td className="muted">Plenum</td>
                    <td className="q-act">
                      {operator ? (
                        <button className="small" disabled={busy} onClick={() => setForm({ check: d.check, group: d.group, group_words: d.group_words, unit: d.unit })} data-tip="make a rule of your own for these points; Plenum's stays underneath, and comes back if yours is removed">
                          Change
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))
              : null}
          </tbody>
        </table>
      )}
      <div className="muted q-lead">
        A rule that needs more than one number, such as "flow reads zero while the fan runs" or "too warm during working hours", is written as a formula: press Write a formula, or ask the assistant for it in words. For what nobody can put a number on, such as "this room is not reading what it usually does", press Learn what is usual.
      </div>
    </div>
    <CriticalPanel operator={operator} rev={0} />
    <AutoPanel operator={operator} onDone={onAuto} />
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

// 0.38.1: with no building chosen, every building with how much is waiting in
// it, the worst first, so nobody has to open each one to learn where to look.
function Buildings({ all, onChoose }: { all: QualityBuildings | null; onChoose: (id: string) => void }) {
  const [quiet, setQuiet] = useState(false);
  if (!all) return <Loading />;
  if (!all.buildings.length) return <Empty>No building's point data is streaming yet. Start it on the Publish page, and its samples are checked from then on.</Empty>;
  const some = all.buildings.filter((b) => b.waiting);
  const none = all.buildings.filter((b) => !b.waiting);
  const row = (b: QualityBuilding) => (
    <button key={b.id} className="q-row q-bldg" onClick={() => onChoose(b.id)} data-tip="open this building's list">
      <span className="q-bldg-n">{b.waiting ? b.waiting.toLocaleString() : "0"}</span>
      <span className="q-text">
        <span className="q-who">
          {b.site ? `${b.site} › ${b.name}` : b.name}
          {b.critical ? <span className="pill q-critical">{b.critical.toLocaleString()} critical</span> : null}
        </span>
        <span className="q-what">
          {b.last_error
            ? "The last run of the checks failed here."
            : !b.checked_through
              ? b.streaming
                ? "Not checked yet: the checks run after the next send of this building's samples."
                : "Not checked: this building's point data is not streaming."
              : b.waiting
                ? ["waiting", b.now ? `${b.now.toLocaleString()} still going on` : "", b.outages ? `${b.outages.toLocaleString()} outage${b.outages === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ")
                : "Nothing waiting."}
          {b.checked_through && !b.streaming ? " Not streaming now." : ""}
        </span>
      </span>
    </button>
  );
  return (
    <div className="q-bldgs">
      <div className="muted q-note">
        {some.length ? (
          <>
            <b>{all.waiting.toLocaleString()}</b> waiting in <b>{some.length.toLocaleString()}</b> of {all.buildings.length.toLocaleString()} building{all.buildings.length === 1 ? "" : "s"}, from the last 7 days
            {all.critical ? (
              <>
                {" "}
                · <b>{all.critical.toLocaleString()}</b> on critical points
              </>
            ) : null}
            . Click a building to see its list and clean it.
          </>
        ) : (
          "Nothing is waiting in any building: every sample that was due in the last 7 days arrived and none failed a check, or what was found has been dealt with."
        )}
      </div>
      {some.map(row)}
      {none.length ? (
        some.length ? (
          <>
            <button className="q-chip" aria-expanded={quiet} onClick={() => setQuiet(!quiet)}>
              {quiet ? "Hide" : "Show"} the {none.length.toLocaleString()} building{none.length === 1 ? "" : "s"} with nothing waiting
            </button>
            {quiet ? none.map(row) : null}
          </>
        ) : (
          none.map(row)
        )
      ) : null}
    </div>
  );
}

export default function DataQuality() {
  const me = useMe();
  const operator = can(me, "operator");
  const [params, setParams] = useSearchParams();
  const tab: Tab = params.get("tab") === "rules" ? "rules" : params.get("tab") === "history" ? "history" : "clean";
  const setTab = (t: Tab) =>
    setParams(
      (p) => {
        if (t === "clean") p.delete("tab");
        else p.set("tab", t);
        return p;
      },
      { replace: true },
    );
  const [scope, setScope] = useState(() => localStorage.getItem(SCOPE_KEY) ?? "");
  const [buildings, setBuildings] = useState<{ id: string; name: string; site: string }[]>([]);
  const [data, setData] = useState<QualityFindings | null>(null);
  const [all, setAll] = useState<QualityBuildings | null>(null); // every building's count
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [shown, setShown] = useState("");
  const [more, setMore] = useState(false);
  const [kind, setKind] = useState("");
  const [state, setState] = useState("");
  const [area, setArea] = useState("");
  const [days, setDays] = useState("7");
  const [outage, setOutage] = useState<string | null>(null); // an outage, opened to its devices
  const [open, setOpen] = useState<string | null>(null); // a group with several points, opened
  const [chosen, setChosen] = useState<QualityFinding | null>(null);
  const [ruleStart, setRuleStart] = useState<RuleStart | null>(null);
  // what was just filled together: it leaves the list, so its Undo stays here
  const [filled, setFilled] = useState<{ r: QualityFilledMany; what: string } | null>(null);
  const [undoing, setUndoing] = useState(false);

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
    // the counts beside each building: again whenever the list is, so they follow what was just cleaned
    qualityApi
      .buildings()
      .then(setAll)
      .catch((e) => (scope ? undefined : setErr((e as Error).message)));
    if (!scope) {
      setData(null);
      setErr(null);
      return;
    }
    const since = days === "all" ? "2000-01-01" : new Date(Date.now() - Number(days) * 86400_000).toISOString();
    qualityApi
      .findings(scope, { kind: kind || undefined, state: state || undefined, area: area || undefined, outcome: shown || undefined, since })
      .then((r) => {
        setData(r.problems.length ? null : r);
        setErr(r.problems[0] ?? null);
        // the chosen finding as it is now: cleaned, decided, or gone from this list
        const all = r.devices.flatMap((d) => d.groups.flatMap((g) => g.findings));
        setChosen((c) => (c ? (all.find((f) => f.id === c.id) ?? c) : null));
      })
      .catch((e) => setErr((e as Error).message));
  }, [scope, kind, state, area, shown, days]);
  useEffect(() => {
    setData(null);
    load();
  }, [load]);
  const key = (d: QualityDevice, g: QualityGroup) => `${d.id}|${g.area}|${g.kind}|${g.started_at}|${g.ended_at}`;
  const summary = useMemo(() => {
    if (!data) return null;
    if (!data.streaming && !data.checked_through) return "This building's point data is not streaming: start it on the Publish page, and its samples are checked from then on.";
    if (!data.checked_through) return "Not checked yet: the checks run after the next send of this building's samples.";
    return null;
  }, [data]);
  // the search box narrows what is listed, by equipment, point or device
  const needle = q.trim().toLowerCase();
  const has = (...words: (string | null | undefined)[]) => !needle || words.some((w) => (w ?? "").toLowerCase().includes(needle));
  const devices = useMemo(() => {
    if (!data) return [];
    return data.devices
      .map((d) => ({
        ...d,
        groups: d.groups
          .map((g) => ({ ...g, findings: has(d.label) ? g.findings : g.findings.filter((f) => has(f.owner, f.point, `${f.owner} ${f.point}`)) }))
          .filter((g) => g.findings.length),
      }))
      .filter((d) => d.groups.length);
  }, [data, needle]);
  const outages = (data?.outages ?? []).filter((o) => has(o.node, ...o.labels));
  const filtered = !!(kind || state || area || days !== "7");
  const counts = useMemo(() => Object.fromEntries((all?.buildings ?? []).map((b) => [b.id, b.waiting])), [all]);

  return (
    <div className="page-fill">
      <BuildingScope
        title="Data quality"
        value={scope}
        buildings={buildings}
        counts={counts}
        onChange={(id) => {
          setScope(id);
          setChosen(null);
          setOpen(null);
        }}
      >
        {tab === "clean" && !scope && all ? (
          <span className="q-count" data-tip="what is waiting for a person in every building together, from the last 7 days">
            <b>{all.waiting.toLocaleString()}</b> waiting in <b>{all.with_some.toLocaleString()}</b> building{all.with_some === 1 ? "" : "s"}
          </span>
        ) : null}
        {tab === "clean" && data ? (
          <span className="q-count" data-tip="what is listed below; 'still going on' have not ended yet">
            <b>{data.total.toLocaleString()}</b> listed · <b>{data.now.toLocaleString()}</b> still going on
            {data.checked_through ? <span className="muted"> · checked through {when(data.checked_through)}</span> : null}
          </span>
        ) : null}
        <div className="seg q-tabs" role="tablist" aria-label="Data quality">
          {TABS.map(([t, w]) => (
            <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
              {w}
            </button>
          ))}
        </div>
      </BuildingScope>
      {tab !== "rules" && err ? <div className="err">{err}</div> : null}
      {tab === "clean" && data?.last_error ? <div className="err">The last run of the checks failed: {data.last_error}</div> : null}
      {tab === "rules" ? (
        <Rules operator={operator} start={ruleStart} building={scope} onStarted={() => setRuleStart(null)} onAuto={load} />
      ) : !scope && tab === "history" ? (
        <div className="panel">
          <Empty>Choose a building. History is kept one building at a time.</Empty>
        </div>
      ) : !scope ? (
        <div className="panel q-list">
          <Buildings
            all={all}
            onChoose={(id) => {
              setScope(id);
              setChosen(null);
              setOpen(null);
            }}
          />
        </div>
      ) : tab === "history" ? (
        <History building={scope} operator={operator} onDone={load} />
      ) : (
        <SplitPanes id="quality" className="tree-layout" sizes={[1, 1.6]}>
          <div className="panel q-list">
            <div className="q-filters">
              <input type="search" className="q-find" placeholder="Find equipment or a point…" aria-label="find equipment or a point" value={q} onChange={(e) => setQ(e.target.value)} />
              <div className="row">
                {VIEWS.map(([k, w, tip]) => (
                  <button key={k} className={"q-chip" + (shown === k ? " on" : "")} aria-pressed={shown === k} data-tip={tip} onClick={() => setShown(k)}>
                    {w}
                  </button>
                ))}
                <button className={"q-chip" + (more || filtered ? " on" : "")} aria-expanded={more} onClick={() => setMore(!more)} data-tip="narrow the list by kind of problem, utility or mechanical, still going on or over, and how far back">
                  More filters{filtered ? " ·" : ""}
                </button>
              </div>
              {more ? (
                <div className="row">
                  <select className="small" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="kind of problem">
                    {KINDS.map(([k, w]) => (
                      <option key={k} value={k}>
                        {w}
                      </option>
                    ))}
                  </select>
                  <select className="small" value={area} onChange={(e) => setArea(e.target.value)} aria-label="utility or mechanical">
                    <option value="">Utility and mechanical</option>
                    <option value="utility">Utility</option>
                    <option value="mechanical">Mechanical</option>
                  </select>
                  <select className="small" value={state} onChange={(e) => setState(e.target.value)} aria-label="still going on or over">
                    <option value="">Going on and over</option>
                    <option value="now">Still going on</option>
                    <option value="over">Over</option>
                  </select>
                  <select className="small" value={days} onChange={(e) => setDays(e.target.value)} aria-label="how far back">
                    {SPANS.map(([k, w]) => (
                      <option key={k} value={k}>
                        {w}
                      </option>
                    ))}
                  </select>
                  {operator ? <CheckOlder building={scope} onDone={load} /> : null}
                </div>
              ) : null}
            </div>
            {filled ? (
              <div className="q-filled" role="status">
                <span>
                  Plenum wrote estimated data for {filled.r.points.toLocaleString()} point{filled.r.points === 1 ? "" : "s"} of the {filled.what}
                  {Object.keys(filled.r.left).length ? `; ${Object.values(filled.r.left).reduce((a, b) => a + b, 0).toLocaleString()} left for you` : ""}. It is in History.
                </span>
                <button
                  className="small"
                  disabled={undoing}
                  onClick={async () => {
                    setUndoing(true);
                    try {
                      const r = await qualityApi.undoBatch(filled.r.batch ?? "");
                      if (r.problems.length) setErr(r.problems[0]);
                      else setFilled(null);
                    } catch (e) {
                      setErr((e as Error).message);
                    }
                    setUndoing(false);
                    load();
                  }}
                >
                  {undoing ? "Undoing…" : filled.what === "outage" ? "Undo the whole outage" : "Undo the whole group"}
                </button>
                <button className="small" disabled={undoing} onClick={() => setFilled(null)} aria-label="dismiss">
                  ×
                </button>
              </div>
            ) : null}
            {!data ? (
              err ? null : (
                <Loading />
              )
            ) : summary ? (
              <Empty>{summary}</Empty>
            ) : !devices.length && !outages.length ? (
              <Empty>
                {needle || filtered || shown
                  ? "Nothing found that matches."
                  : "Nothing needs attention. Every sample that was due arrived and none failed a check, or what was found has been dealt with."}
              </Empty>
            ) : (
              <div className="q-devices">
                {data.truncated ? (
                  <div className="muted q-note">
                    {data.listed.toLocaleString()} of {data.total.toLocaleString()} are listed, those still going on first: narrow it with the search or More filters.
                  </div>
                ) : null}
                {outages.map((o) => {
                  const k = `${o.node}|${o.started_at}`;
                  return (
                    <div className="q-device q-outage" key={k}>
                      <button className="q-row" aria-expanded={outage === k} onClick={() => setOutage(outage === k ? null : k)}>
                        <span className="q-text">
                          <span className="q-who">
                            Outage · {o.node} · {o.points.toLocaleString()} points
                            {o.critical ? <span className="muted"> · {o.critical.toLocaleString()} critical</span> : null}
                          </span>
                          <span className="q-what">
                            {cap(o.words)}, {span(o)} <OutcomePill outcome={o.outcome} />
                          </span>
                        </span>
                      </button>
                      {outage === k ? <div className="muted q-note">{o.labels.join(", ")}</div> : null}
                      {outage === k && operator ? <DecideMany ids={o.ids} kind="missing" outcome={o.outcome} going={!o.ended_at} what="outage" onDone={load} onFilled={(r, what) => setFilled({ r, what })} /> : null}
                    </div>
                  );
                })}
                {AREAS.filter(([a]) => devices.some((d) => d.groups.some((g) => g.area === a))).map(([a, title]) => (
                  <div className="q-area" key={a}>
                    <div className="q-area-head">
                      <b>{title}</b>
                      <span className="muted">{data[a].toLocaleString()} found</span>
                    </div>
                    {devices
                      .filter((d) => d.groups.some((g) => g.area === a))
                      .map((d) => (
                        <div className="q-device" key={d.id ?? "none"}>
                          <div className="q-device-head">
                            <span className="muted">{d.label}</span>
                            <HealthMark h={d.health} short />
                          </div>
                          {d.groups
                            .filter((g) => g.area === a)
                            .map((g) => {
                              const k = key(d, g);
                              const one = g.findings.length === 1 ? g.findings[0] : null;
                              return (
                                <div key={k}>
                                  <button
                                    className={"q-row" + (one && chosen?.id === one.id ? " sel" : "")}
                                    aria-expanded={one ? undefined : open === k}
                                    onClick={() => (one ? setChosen(one) : setOpen(open === k ? null : k))}
                                  >
                                    <span className="q-text">
                                      <span className="q-who">
                                        {one ? `${one.owner ? one.owner + " · " : ""}${one.point}` : `${g.findings.length} points together`}
                                        {g.critical ? <CriticalPill /> : null}
                                      </span>
                                      <span className="q-what">
                                        {KIND_WORDS[g.kind] ?? g.kind_words}: {g.words}, {span(g)} <OutcomePill outcome={g.outcome} />
                                        {g.by_rule && g.outcome === "fill" ? <span className="q-byrule"> by Plenum</span> : null}
                                      </span>
                                    </span>
                                  </button>
                                  {!one && open === k && operator ? (
                                    <DecideMany ids={g.findings.map((f) => f.id)} kind={g.kind} outcome={g.outcome} going={!g.ended_at} what="group" onDone={load} onFilled={(r, what) => setFilled({ r, what })} />
                                  ) : null}
                                  {!one && open === k
                                    ? g.findings.map((f) => (
                                        <button key={f.id} className={"q-row sub" + (chosen?.id === f.id ? " sel" : "")} onClick={() => setChosen(f)}>
                                          <span className="q-text">
                                            <span className="q-who">
                                              {f.owner ? f.owner + " · " : ""}
                                              {f.point}
                                            </span>
                                            <span className="q-what">{cap(f.words)}</span>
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
            {chosen ? (
              <Clean
                found={chosen}
                operator={operator}
                onDone={load}
                onRule={(f) => {
                  setRuleStart({ check: f.kind === "custom" ? "range" : f.kind, group: `point:${f.point_id}`, group_words: `${f.owner ? f.owner + " · " : ""}${f.point}` });
                  setTab("rules");
                }}
              />
            ) : (
              <Empty>Choose something from the list to see it on a graph and clean it.</Empty>
            )}
          </div>
        </SplitPanes>
      )}
    </div>
  );
}
