import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { askApi, type AskCell, type AskEvent, type AskStatus } from "../api";
import { can, useMe } from "../auth";
import { renderMarkdown } from "../markdown";
import { Loading } from "../States";

// Ask (0.46.0, docs/ask.md): questions answered from the data foundation by
// an agent that can only list the store's tables and run read-only queries.
// Each answer shows what the agent ran: the rows as a table, a chart when
// they are numbers over time or by name, and the query itself.

type Result = {
  query: string;
  ok: boolean;
  columns: string[];
  types: string[];
  rows: AskCell[][];
  truncated: boolean;
  rowsRead: number;
  ms: number;
  problems: string[];
};
type Turn = { question: string; texts: string[]; results: Result[]; looked: boolean; error?: string; busy: boolean };

export default function Ask() {
  const me = useMe();
  const [status, setStatus] = useState<AskStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [conv, setConv] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const bottom = useRef<HTMLDivElement>(null);
  const busy = turns.some((t) => t.busy);

  useEffect(() => {
    askApi
      .status()
      .then(setStatus)
      .catch((e) => setErr(String(e.message)));
  }, []);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [turns]);

  const ready = Boolean(status?.model.configured && status?.store.configured);

  function update(i: number, f: (t: Turn) => Turn) {
    setTurns((ts) => ts.map((t, k) => (k === i ? f(t) : t)));
  }

  async function ask(question: string) {
    const q = question.trim();
    if (!q || busy || !ready) return;
    setInput("");
    const i = turns.length;
    setTurns((ts) => [...ts, { question: q, texts: [], results: [], looked: false, busy: true }]);
    try {
      await askApi.chat(conv, q, (e: AskEvent) => {
        if (e.type === "conversation") setConv(e.id);
        else if (e.type === "text") update(i, (t) => ({ ...t, texts: [...t.texts, e.text] }));
        else if (e.type === "tool_result" && e.name === "list_store_tables") update(i, (t) => ({ ...t, looked: true }));
        else if (e.type === "tool_result" && e.name === "query_store" && e.query !== undefined) {
          const r: Result = {
            query: e.query,
            ok: e.ok,
            columns: e.columns ?? [],
            types: e.types ?? [],
            rows: e.rows ?? [],
            truncated: Boolean(e.truncated),
            rowsRead: e.rows_read ?? 0,
            ms: e.elapsed_ms ?? 0,
            problems: e.problems ?? [],
          };
          update(i, (t) => ({ ...t, results: [...t.results, r] }));
        } else if (e.type === "error") update(i, (t) => ({ ...t, error: e.text }));
      });
    } catch (e) {
      update(i, (t) => ({ ...t, error: (e as Error).message }));
    } finally {
      update(i, (t) => ({ ...t, busy: false }));
    }
  }

  if (err) return <div className="err">{err}</div>;
  if (!status) return <Loading />;
  return (
    <div className="ask page-fill">
      <div className="diag-head">
        <h1>Ask</h1>
        <span className="muted">Questions answered from the data foundation. It only reads.</span>
        <span className="spacer" />
        {turns.length ? (
          <button
            className="small"
            disabled={busy}
            onClick={() => {
              setTurns([]);
              setConv(null);
            }}
          >
            New conversation
          </button>
        ) : null}
      </div>
      {!status.store.configured ? (
        <div className="note">
          No data foundation is set up, so there is nothing to ask about yet.{" "}
          {can(me, "admin") ? (
            <>
              Set one up in <Link to="/settings">Settings</Link>, under Data foundation, and publish a building.
            </>
          ) : (
            <>Ask an admin to set one up (Settings, Data foundation).</>
          )}
        </div>
      ) : null}
      {!status.model.configured ? (
        <div className="note">
          No model is connected, so Ask cannot answer yet. It needs a model and its API key, from any provider Plenum supports.{" "}
          {can(me, "admin") ? (
            <>
              Connect one in <Link to="/settings">Settings</Link>, under Model connection.
            </>
          ) : (
            <>Ask an admin to connect one (Settings, Model connection).</>
          )}
        </div>
      ) : null}
      <div className="ask-log">
        {turns.length === 0 ? (
          <div className="ask-empty">
            <p>
              Ask about the buildings in plain words. An agent reads the store's tables, writes a query, runs it and answers. You see
              what it ran under each answer. It cannot change anything.
            </p>
            <div className="ask-samples">
              {status.samples.map((s) => (
                <button key={s} disabled={!ready} onClick={() => void ask(s)}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {turns.map((t, i) => (
          <div key={i} className="ask-turn">
            <div className="msg user">{t.question}</div>
            {t.looked && !t.texts.length && t.busy ? <div className="muted small">Read the store's tables.</div> : null}
            {t.texts.length ? <div className="ask-answer">{t.texts.flatMap((x) => renderMarkdown(x))}</div> : null}
            {t.results.map((r, k) => (
              <ResultView key={k} r={r} n={k + 1} />
            ))}
            {t.error ? <div className="err">{t.error}</div> : null}
            {t.busy ? <div className="muted small">working…</div> : null}
          </div>
        ))}
        <div ref={bottom} />
      </div>
      <form
        className="ask-input"
        onSubmit={(e) => {
          e.preventDefault();
          void ask(input);
        }}
      >
        <input
          aria-label="Your question"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={busy ? "working…" : "Ask about the buildings, their equipment and their points"}
          disabled={busy || !ready}
        />
        <button className="primary" disabled={busy || !ready || !input.trim()}>
          Ask
        </button>
      </form>
    </div>
  );
}

// --- one query's result ---------------------------------------------------------

function cell(v: AskCell): string {
  if (v === null) return "";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

function csv(r: Result): string {
  const q = (s: string) => (/[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
  return [r.columns.map(q).join(","), ...r.rows.map((row) => row.map((v) => q(cell(v))).join(","))].join("\r\n") + "\r\n";
}

function download(r: Result, n: number) {
  const url = URL.createObjectURL(new Blob([csv(r)], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `ask-result-${n}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

function ResultView({ r, n }: { r: Result; n: number }) {
  const [showQuery, setShowQuery] = useState(false);
  const [view, setView] = useState<"chart" | "table">("chart");
  const chart = r.ok ? chartOf(r) : null;
  return (
    <section className="panel ask-result" aria-label={`Query ${n}`}>
      <div className="ask-result-head">
        <b>Query {n}</b>
        {r.ok ? (
          <span className="muted">
            {r.rows.length.toLocaleString()} {r.rows.length === 1 ? "row" : "rows"}
            {r.truncated ? " (the first ones only: there were more)" : ""} · {r.ms.toLocaleString()} ms
          </span>
        ) : (
          <span className="pill bad">not run</span>
        )}
        <span className="spacer" />
        {chart ? (
          <button className="small" onClick={() => setView(view === "chart" ? "table" : "chart")}>
            {view === "chart" ? "Show table" : "Show chart"}
          </button>
        ) : null}
        {r.ok && r.rows.length ? (
          <button className="small" onClick={() => download(r, n)}>
            Download CSV
          </button>
        ) : null}
        <button className="small" aria-expanded={showQuery} onClick={() => setShowQuery(!showQuery)}>
          {showQuery ? "Hide query" : "Show query"}
        </button>
      </div>
      {showQuery ? <pre className="ask-sql">{r.query}</pre> : null}
      {!r.ok ? <div className="err">{r.problems.join(" ")}</div> : null}
      {r.ok && !r.rows.length ? <div className="muted small">No rows.</div> : null}
      {chart && view === "chart" ? <Chart c={chart} /> : null}
      {r.ok && r.rows.length && !(chart && view === "chart") ? (
        <div className="ask-table">
          <table className="thin">
            <thead>
              <tr>
                {r.columns.map((c, k) => (
                  <th key={k}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {r.rows.map((row, k) => (
                <tr key={k}>
                  {row.map((v, j) => (
                    <td key={j} className={typeof v === "number" ? "num" : undefined}>
                      {cell(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}

// --- a chart, when the rows are numbers over time or by name ---------------------

type ChartData = {
  kind: "time" | "label";
  x: string;
  labels: string[];
  times: number[];
  series: { name: string; values: (number | null)[] }[];
};

const TIME_TEXT = /^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?(Z|[+-]\d{2}:?\d{2})?$/;
const MAX_SERIES = 4;
const MIN = 60_000;
const TIME_STEPS = [1, 5, 10, 15, 30, 60, 120, 180, 360, 720, 1440, 2880, 10080, 43200].map((m) => m * MIN);
const MAX_BARS = 40;

function chartOf(r: Result): ChartData | null {
  if (r.columns.length < 2 || r.rows.length < 2) return null;
  const first = r.rows.map((row) => row[0]);
  const numeric = r.columns
    .map((_, k) => k)
    .filter((k) => k > 0 && r.rows.every((row) => row[k] === null || typeof row[k] === "number") && r.rows.some((row) => typeof row[k] === "number"));
  if (!numeric.length || numeric.length !== r.columns.length - 1) return null;
  const series = numeric.slice(0, MAX_SERIES).map((k) => ({
    name: r.columns[k],
    values: r.rows.map((row) => (typeof row[k] === "number" ? (row[k] as number) : null)),
  }));
  const isTime = /date/i.test(r.types[0] ?? "") || first.every((v) => typeof v === "string" && TIME_TEXT.test(v));
  if (isTime) {
    const times = first.map((v) => Date.parse(/[Zz]|[+-]\d{2}:?\d{2}$/.test(String(v)) || String(v).length <= 10 ? String(v) : `${v}Z`));
    if (times.some((t) => Number.isNaN(t))) return null;
    const order = times.map((_, k) => k).sort((a, b) => times[a] - times[b]);
    return {
      kind: "time",
      x: r.columns[0],
      labels: [],
      times: order.map((k) => times[k]),
      series: series.map((s) => ({ ...s, values: order.map((k) => s.values[k]) })),
    };
  }
  if (r.rows.length > MAX_BARS) return null;
  if (!first.every((v) => typeof v === "string" && v.length <= 60)) return null;
  return { kind: "label", x: r.columns[0], labels: first as string[], times: [], series };
}

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(640);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth || 640));
    ro.observe(el);
    setW(el.clientWidth || 640);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

function nice(lo: number, hi: number): number[] {
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const raw = (hi - lo) / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.floor(lo / step) * step; v <= hi + step / 2; v += step) out.push(Number(v.toPrecision(12)));
  return out;
}

const fmt = (v: number) => (Math.abs(v) >= 10000 ? v.toLocaleString(undefined, { maximumFractionDigits: 0 }) : Number(v.toPrecision(4)).toLocaleString());

function timeLabel(t: number, span: number): string {
  const d = new Date(t);
  const opts: Intl.DateTimeFormatOptions =
    span > 2 * 86400_000 ? { month: "short", day: "numeric", timeZone: "UTC" } : { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "UTC" };
  return d.toLocaleString(undefined, opts);
}

function Legend({ c }: { c: ChartData }) {
  return (
    <div className="tr-legend ask-legend">
      {c.series.map((s, k) => (
        <span key={s.name} className="tr-key">
          <svg className="tr-swatch" width="14" height="10" aria-hidden="true">
            <rect x="1" y="1" width="12" height="8" rx="2" style={{ fill: `var(--series-${k + 1})` }} />
          </svg>
          <span>{s.name}</span>
        </span>
      ))}
      {c.kind === "time" ? <span className="tr-unit">times in UTC</span> : null}
    </div>
  );
}

function Chart({ c }: { c: ChartData }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  return (
    <div className="ask-chart" ref={ref}>
      <Legend c={c} />
      {c.kind === "time" ? <LineChart c={c} width={width} /> : <BarChart c={c} width={width} />}
    </div>
  );
}

function LineChart({ c, width }: { c: ChartData; width: number }) {
  const H = 240;
  const L = 58;
  const R = 16;
  const T = 10;
  const B = 26;
  const all = c.series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  const ticks = nice(Math.min(...all), Math.max(...all));
  const lo = ticks[0];
  const hi = ticks[ticks.length - 1];
  const t0 = c.times[0];
  const t1 = c.times[c.times.length - 1];
  const span = Math.max(t1 - t0, 1);
  const x = (t: number) => L + ((t - t0) / span) * (width - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
  // ticks on whole hours or days (UTC), as many as fit
  const nx = Math.max(2, Math.min(8, Math.floor((width - L - R) / 90)));
  const step = TIME_STEPS.find((st) => span / st <= nx) ?? span / nx;
  const xTicks: number[] = [];
  for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) xTicks.push(t);
  return (
    <svg className="ask-plot" width={width} height={H} role="img" aria-label={`${c.series.map((s) => s.name).join(", ")} over ${c.x}`}>
      {ticks.map((v) => (
        <g key={v}>
          <line className="tr-grid" x1={L} x2={width - R} y1={y(v)} y2={y(v)} />
          <text className="q-tick" x={L - 6} y={y(v) + 4} textAnchor="end">
            {fmt(v)}
          </text>
        </g>
      ))}
      {xTicks.map((t, k) => (
        <text key={k} className="q-tick" x={x(t)} y={H - 8} textAnchor={x(t) < L + 20 ? "start" : x(t) > width - R - 20 ? "end" : "middle"}>
          {timeLabel(t, span)}
        </text>
      ))}
      <line className="q-axis" x1={L} x2={width - R} y1={H - B} y2={H - B} />
      {c.series.map((s, k) => {
        let d = "";
        let pen = false;
        s.values.forEach((v, i) => {
          if (v === null) {
            pen = false;
            return;
          }
          d += `${pen ? "L" : "M"}${x(c.times[i]).toFixed(1)},${y(v).toFixed(1)}`;
          pen = true;
        });
        return <path key={s.name} d={d} className="tr-line" style={{ stroke: `var(--series-${k + 1})` }} />;
      })}
    </svg>
  );
}

function BarChart({ c, width }: { c: ChartData; width: number }) {
  const band = c.series.length > 1 ? 10 * c.series.length + 8 : 22;
  const T = 4;
  const B = 24;
  const H = T + B + band * c.labels.length;
  const L = Math.min(220, Math.max(80, 8 + 7 * Math.max(...c.labels.map((l) => l.length))));
  const R = 56;
  const all = c.series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  const ticks = nice(Math.min(0, ...all), Math.max(0, ...all));
  const lo = ticks[0];
  const hi = ticks[ticks.length - 1];
  const x = (v: number) => L + ((v - lo) / (hi - lo || 1)) * (width - L - R);
  const bar = (band - 6) / c.series.length;
  return (
    <svg className="ask-plot" width={width} height={H} role="img" aria-label={`${c.series.map((s) => s.name).join(", ")} by ${c.x}`}>
      {ticks.map((v) => (
        <g key={v}>
          <line className="tr-grid" x1={x(v)} x2={x(v)} y1={T} y2={H - B} />
          <text className="q-tick" x={x(v)} y={H - 8} textAnchor="middle">
            {fmt(v)}
          </text>
        </g>
      ))}
      {c.labels.map((label, i) => (
        <g key={i}>
          <text className="q-tick ask-bar-label" x={L - 6} y={T + band * i + band / 2 + 4} textAnchor="end">
            {label.length > 30 ? label.slice(0, 29) + "…" : label}
            <title>{label}</title>
          </text>
          {c.series.map((s, k) => {
            const v = s.values[i];
            if (v === null) return null;
            const x0 = x(Math.max(lo, Math.min(0, v)));
            const x1 = x(Math.max(0, v));
            const top = T + band * i + 3 + bar * k;
            return (
              <g key={s.name}>
                <rect x={x0} y={top} width={Math.max(1, x1 - x0)} height={Math.max(2, bar - 1)} rx={2} style={{ fill: `var(--series-${k + 1})` }}>
                  <title>{`${label} · ${s.name}: ${v}`}</title>
                </rect>
                {c.series.length === 1 ? (
                  <text className="q-tick" x={x1 + 4} y={top + bar / 2 + 3}>
                    {fmt(v)}
                  </text>
                ) : null}
              </g>
            );
          })}
        </g>
      ))}
      <line className="q-axis" x1={x(0)} x2={x(0)} y1={T} y2={H - B} />
    </svg>
  );
}
