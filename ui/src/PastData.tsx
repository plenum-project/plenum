import { useCallback, useEffect, useMemo, useState } from "react";
import { syncApi, type PastAsk, type PastRequest, type PastStatus, type SyncSource } from "./api";
import { Loading } from "./States";

// Bring in past data (0.41.0; docs/data-integration.md). A sync source sends
// what is new; the years it holds from before Plenum are asked for here. A
// person picks a site and how far back. Plenum holds the request, the
// source's sender picks it up at its next call and sends a month at a time,
// newest first, and Plenum copies each month to the points as it comes in.
// Nobody runs anything at the source.

const n = (v: number) => v.toLocaleString();
const STATE: Record<PastRequest["state"], [string, string, string]> = {
  waiting: ["status", "waiting for the sender", "the source's sender picks this up at its next call"],
  sending: ["ok", "bringing in", "the sender sends a month at a time, newest first, and Plenum copies each month as it comes in"],
  done: ["ok", "done", "every month is in point data"],
  stopped: ["blocking", "stopped", "a month could not be sent or copied. Put the cause right, then Try again"],
  cancelled: ["status", "cancelled", "the months not yet sent were not sent. What was copied stays"],
};
const MONTH: Record<string, string> = {
  waiting: "waiting",
  sending: "being sent",
  sent: "sent, being copied",
  copied: "in",
  skipped: "nothing to send",
  failed: "failed",
};

function monthsBack(k: number): string {
  const d = new Date();
  d.setMonth(d.getMonth() - k, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}
function monthName(m: string): string {
  const [y, mo] = m.split("-").map(Number);
  return new Date(y, mo - 1, 1).toLocaleString([], { month: "short", year: "numeric" });
}

function Request({ r, admin, onChange }: { r: PastRequest; admin: boolean; onChange: (what: Promise<{ problems: string[] }>) => void }) {
  const [open, setOpen] = useState(r.state === "stopped");
  const [pill, label, tip] = STATE[r.state];
  const pct = r.months_all ? Math.round((100 * r.months_done) / r.months_all) : 0;
  const now = r.months.find((m) => m.state === "sending" || m.state === "sent");
  return (
    <div className="past-request" style={{ borderTop: "1px solid var(--line, #ddd)", padding: "8px 0" }}>
      <div className="row" style={{ justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
        <span>
          <b>{r.site}</b>{" "}
          <span className="muted">
            {monthName(r.since)} to {monthName(r.until)}
          </span>{" "}
          <span className={"pill " + pill} data-tip={tip}>
            {label}
          </span>
        </span>
        <span className="row" style={{ gap: 6 }}>
          <button className="small" onClick={() => setOpen(!open)} data-tip="each month: what the sender sent and what was added to the points">
            {open ? "Hide months" : "Months"}
          </button>
          {admin && r.state === "stopped" ? (
            <button className="small primary" data-tip="send, or copy, the month that failed again; the rest follows" onClick={() => onChange(syncApi.retryPast(r.source, r.id, true))}>
              Try again
            </button>
          ) : null}
          {admin && (r.state === "waiting" || r.state === "sending" || r.state === "stopped") ? (
            <button
              className="small"
              data-tip="the months not yet sent are not sent. What was copied into point data stays"
              onClick={() => {
                if (window.confirm(`Stop bringing in past data for ${r.site}? What was already copied stays.`)) onChange(syncApi.cancelPast(r.source, r.id, true));
              }}
            >
              Cancel
            </button>
          ) : null}
        </span>
      </div>
      <div className="row" style={{ gap: 8, marginTop: 4 }}>
        <div style={{ flex: 1, maxWidth: 320, height: 6, borderRadius: 3, background: "var(--line, #ddd)", overflow: "hidden" }} aria-label={`${pct}% of months in`}>
          <div style={{ width: `${pct}%`, height: "100%", background: r.state === "stopped" ? "var(--bad, #b42318)" : "var(--ok, #2e7d32)" }} />
        </div>
        <span className="small muted">
          {n(r.months_done)} of {n(r.months_all)} months in · {n(r.samples)} samples added
          {now ? ` · ${monthName(now.month)} ${MONTH[now.state]}` : ""}
        </span>
      </div>
      {r.error ? <div className="err" style={{ marginTop: 6 }}>{r.error}</div> : null}
      {open ? (
        <table className="checks thin" style={{ marginTop: 6 }}>
          <thead>
            <tr>
              <th>month</th>
              <th />
              <th style={{ textAlign: "right" }} data-tip="rows the sender wrote to the landing table">
                sent
              </th>
              <th style={{ textAlign: "right" }} data-tip="samples the copy added to point data: what the points did not already have">
                added
              </th>
              <th />
            </tr>
          </thead>
          <tbody>
            {r.months.map((m) => (
              <tr key={m.month}>
                <td>{monthName(m.month)}</td>
                <td className={m.state === "failed" ? "" : "muted"}>{MONTH[m.state]}</td>
                <td style={{ textAlign: "right" }}>{m.sent_rows != null ? n(m.sent_rows) : ""}</td>
                <td style={{ textAlign: "right" }}>{m.samples != null ? n(m.samples) : ""}</td>
                <td className="muted small">{m.error ?? m.note ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </div>
  );
}

export function PastData({ source, admin, onClose }: { source: Pick<SyncSource, "code" | "label">; admin: boolean; onClose: () => void }) {
  const [st, setSt] = useState<PastStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [site, setSite] = useState("");
  const [since, setSince] = useState(monthsBack(24));
  const [again, setAgain] = useState(false);
  const [dry, setDry] = useState<PastAsk | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    syncApi
      .past(source.code)
      .then(setSt)
      .catch((e) => setErr((e as Error).message));
  }, [source.code]);
  const going = (st?.requests ?? []).some((r) => r.state === "waiting" || r.state === "sending");
  useEffect(() => {
    load();
    const t = window.setInterval(load, going ? 10000 : 60000);
    return () => window.clearInterval(t);
  }, [load, going]);

  const ready = useMemo(() => (st?.sites ?? []).filter((s) => s.ready > 0), [st]);
  // what the ask would do, as it is filled in
  useEffect(() => {
    if (!admin || !st || !ready.length || !/^\d{4}-\d{2}$/.test(since)) return setDry(null);
    let live = true;
    syncApi
      .askPast(source.code, { site: site || null, since, again, commit: false })
      .then((r) => live && setDry(r))
      .catch(() => live && setDry(null));
    return () => {
      live = false;
    };
  }, [admin, st, ready.length, source.code, site, since, again]);

  function change(what: Promise<{ problems: string[] }>) {
    setErr(null);
    setBusy(true);
    what
      .then((r) => {
        if (r.problems.length) setErr(r.problems.join("; "));
        load();
      })
      .catch((e) => setErr((e as Error).message))
      .finally(() => setBusy(false));
  }

  const bound = (st?.sites ?? []).reduce((a, s) => a + s.bound, 0);
  return (
    <div className="panel" style={{ padding: "12px 16px", marginTop: 10 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span>
          <b>Past data</b> <span className="muted">{source.label}</span>
        </span>
        <button onClick={onClose} title="close past data">
          ×
        </button>
      </div>
      <p className="muted small" style={{ marginTop: 4 }}>
        The source sends what is new by itself. Here you ask it for what it holds from before. Its sender picks the request up at its next
        call and sends a month at a time, newest first, and Plenum adds each month to the points as it comes in. A point takes past data
        once it is bound to one of the source's points and its building is published.
      </p>
      {err ? <div className="err">{err}</div> : null}
      {st === null ? (
        <Loading />
      ) : (
        <>
          {!ready.length ? (
            <div className="muted" style={{ margin: "8px 0" }}>
              No point takes past data from this source yet.{" "}
              {bound ? `${n(bound)} of its points are bound: publish their building and start its point data (Publish), and they will.` : "Bind its points on Data integration, then publish their building."}
            </div>
          ) : admin ? (
            <form
              className="row"
              style={{ gap: 8, flexWrap: "wrap", alignItems: "end", margin: "8px 0" }}
              onSubmit={(e) => {
                e.preventDefault();
                change(syncApi.askPast(source.code, { site: site || null, since, again, commit: true }));
              }}
            >
              <label className="small">
                <div className="muted">Site</div>
                <select value={site} onChange={(e) => setSite(e.target.value)}>
                  <option value="">
                    Every site with points ({ready.length} {ready.length === 1 ? "site" : "sites"}, {n(ready.reduce((a, s) => a + s.ready, 0))} points)
                  </option>
                  {ready.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} · {n(s.ready)} points{s.sent_from ? ` · in back to ${monthName(s.sent_from)}` : ""}
                    </option>
                  ))}
                </select>
              </label>
              <label className="small">
                <div className="muted">Back to</div>
                <input type="month" value={since} max={monthsBack(0)} onChange={(e) => setSince(e.target.value)} data-tip="the first month wanted. Months the source holds nothing for are passed over" />
              </label>
              <span className="row" style={{ gap: 4 }}>
                {[1, 2, 4].map((y) => (
                  <button key={y} type="button" className="small" onClick={() => setSince(monthsBack(12 * y))}>
                    {y} {y === 1 ? "year" : "years"}
                  </button>
                ))}
              </span>
              <label className="small row" style={{ gap: 4 }} data-tip="send again what was sent for a point before: for after a point's historian id was put right. Otherwise only what is new is sent: points bound since, or months further back">
                <input type="checkbox" checked={again} onChange={(e) => setAgain(e.target.checked)} /> send again what was sent before
              </label>
              <button className="primary" type="submit" disabled={busy || !dry || dry.problems.length > 0}>
                Bring in past data
              </button>
              <div className="small muted" style={{ flexBasis: "100%" }}>
                {dry === null
                  ? ""
                  : dry.problems.length
                    ? dry.problems.join("; ")
                    : `${n(dry.points)} points at ${n(dry.sites.length)} ${dry.sites.length === 1 ? "site" : "sites"}, ${monthName(dry.since)} to ${monthName(dry.until)} (${n(dry.sites[0]?.months ?? 0)} months). A large site takes the source some minutes a month.`}
              </div>
            </form>
          ) : (
            <div className="muted small" style={{ margin: "8px 0" }}>
              An admin asks for past data.
            </div>
          )}
          {st.requests.length ? (
            <div style={{ marginTop: 6 }}>
              {st.requests.map((r) => (
                <Request key={r.id} r={r} admin={admin} onChange={change} />
              ))}
            </div>
          ) : null}
          {going && st.requests.some((r) => r.state === "waiting") ? (
            <p className="muted small">
              Waiting means the source's sender has not asked yet. It asks at its next scheduled call{st.sender ? ` (it says it is: ${st.sender})` : ""}. A sender from
              before 0.41.0 does not take these requests: update it.
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}
