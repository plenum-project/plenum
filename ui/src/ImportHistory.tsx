import { useCallback, useEffect, useRef, useState } from "react";
import { api, historyApi, type HistoryStatus } from "./api";

// Import history (0.29.0; docs/publish.md, History import). A building's
// past samples, held by another system, wait in a landing table in the
// analytics store under that system's ids. Here a person sends a file there,
// copies what waits into point data a month at a time, reads what was left
// out, and clears the landing rows when the building looks right.
//
// The copy runs one month per request, so the dialog can say how far it is
// and a month that fails is named and run again alone.

const n = (v: number) => v.toLocaleString();
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "numeric", day: "numeric" });

export function ImportHistory({ building, canEdit, onClose }: { building: { id: string; name: string }; canEdit: boolean; onClose: () => void }) {
  const [s, setS] = useState<HistoryStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null); // what is running, in words
  const [sureClear, setSureClear] = useState(false);
  const stop = useRef(false);
  const file = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const r = await historyApi.status(building.id);
      if (r.problems.length) setErr(r.problems.join("; "));
      setS(r);
    } catch (e) {
      setErr((e as Error).message);
    }
  }, [building.id]);
  useEffect(() => {
    void load();
  }, [load]);

  async function send(f: File) {
    setErr(null);
    setSaid(null);
    setBusy(`Reading ${f.name}…`);
    try {
      const up = await api.upload(f);
      const dry = await historyApi.load(up.path, false);
      if (dry.problems.length) {
        setErr(dry.problems.join("; "));
        return;
      }
      setBusy(`Sending ${n(dry.samples)} samples…`);
      const r = await historyApi.load(up.path, true);
      if (r.problems.length) setErr(r.problems.join("; "));
      else
        setSaid(
          `${n(r.samples)} samples of ${n(r.sources)} source ids are in the landing table` +
            (r.skipped ? ` (${n(r.skipped)} rows had no id, time or value and were skipped)` : "") +
            ". Nothing is in point data until you copy.",
        );
      await load();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
      if (file.current) file.current.value = "";
    }
  }

  async function copy(months: string[]) {
    setErr(null);
    setSaid(null);
    stop.current = false;
    let added = 0;
    const failed: string[] = [];
    try {
      for (let i = 0; i < months.length && !stop.current; i++) {
        setBusy(`Copying ${months[i]} (${i + 1} of ${months.length})…`);
        const r = await historyApi.copy(building.id, true, months[i]);
        added += r.samples;
        if (r.problems.length) failed.push(r.problems.join("; "));
        await load();
      }
      if (failed.length) setErr(failed.join(" "));
      setSaid(`${n(added)} samples were added to point data.${stop.current ? " Stopped: the months left are still waiting." : ""} Look at the building in Trends before clearing the landing rows.`);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function clear() {
    setErr(null);
    setSaid(null);
    setBusy("Clearing the landing rows…");
    try {
      const r = await historyApi.clear(building.id, true);
      if (r.problems.length) setErr(r.problems.join("; "));
      else setSaid(`${n(r.samples)} landing rows were cleared. What was copied into point data stays.`);
      setSureClear(false);
      await load();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const waiting = s ? s.months.filter((m) => m.landed > 0 && m.state !== "copied").map((m) => m.month) : [];
  return (
    <div className="modal-back" onClick={busy ? undefined : onClose}>
      <div className="modal" style={{ width: "min(720px, 96vw)", maxHeight: "90vh", overflow: "auto" }} onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>Import history: {building.name}</h2>
        {!s && !err ? <p className="muted">Asking the analytics store…</p> : null}
        {s && s.target ? (
          <>
            <p>
              <b>{n(s.with_id)}</b> of {n(s.points)} published points carry a historian id.{" "}
              {s.with_id < s.points ? (
                <span className="muted" data-tip="a row of history finds its point through the point's historian id: its id in the system the history comes from. A point with none takes no history. Give it one in the points table or with set_historian_id, then publish the building's points again">
                  {n(s.points - s.with_id)} have none and take no history.
                </span>
              ) : null}
            </p>
            {s.why_not ? <div className="note">{s.why_not}</div> : null}
            {!s.why_not ? (
              <p>
                {s.landed ? (
                  <>
                    <b>{n(s.landed)}</b> rows wait in the landing table for {n(s.sources)} of those points.
                  </>
                ) : (
                  <span className="muted">Nothing waits in the landing table for this building's points.</span>
                )}
              </p>
            ) : null}
            {s.months.length ? (
              <table className="checks thin">
                <thead>
                  <tr>
                    <th>Month</th>
                    <th style={{ textAlign: "right" }}>Rows waiting</th>
                    <th>State</th>
                    <th style={{ textAlign: "right" }}>Samples copied</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {s.months.map((m) => (
                    <tr key={m.month}>
                      <td>{m.month}</td>
                      <td style={{ textAlign: "right" }}>{m.landed ? n(m.landed) : m.cleared_at ? <span className="muted">cleared</span> : "—"}</td>
                      <td>
                        {m.state === "copied" ? (
                          <span className="pill ok" data-tip={m.copied_at ? `copied ${new Date(m.copied_at).toLocaleString()}${m.copied_by ? ` by ${m.copied_by}` : ""}` : undefined}>
                            copied
                          </span>
                        ) : m.state === "failed" ? (
                          <span className="pill blocking" data-tip={m.error ?? undefined}>
                            failed
                          </span>
                        ) : m.state === "copying" ? (
                          <span className="pill advisory" data-tip="a copy of this month began and did not say it ended. Run it again: only what is missing is added">
                            not finished
                          </span>
                        ) : (
                          <span className="pill" data-tip={m.copied_at ? "more of this month arrived since it was copied" : "in the landing table, not in point data yet"}>
                            waiting
                          </span>
                        )}
                      </td>
                      <td style={{ textAlign: "right" }}>{m.copied != null ? n(m.copied) : ""}</td>
                      <td>
                        {canEdit && m.landed > 0 && m.state !== "copied" && m.state !== "waiting" ? (
                          <button className="small" disabled={!!busy} onClick={() => void copy([m.month])}>
                            Run again
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
            {s.left_out.length ? (
              <div className="note" style={{ marginTop: 10 }}>
                <b>Left out of a copy</b> (one point, one unit):
                <ul style={{ margin: "4px 0 0" }}>
                  {s.left_out.map((x) => (
                    <li key={x.point}>
                      {x.point}: {x.why}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {s.landed && s.no_history_count ? (
              <p className="muted small" style={{ marginTop: 10 }}>
                {n(s.no_history_count)} {s.no_history_count === 1 ? "point has" : "points have"} a historian id and no rows in the landing table: {s.no_history.slice(0, 8).join(", ")}
                {s.no_history_count > 8 ? ", …" : ""}
              </p>
            ) : null}
          </>
        ) : null}
        {s && s.unclaimed_count ? (
          <details style={{ marginTop: 10 }}>
            <summary>
              {n(s.unclaimed_count)} source {s.unclaimed_count === 1 ? "id" : "ids"} in the landing table ({n(s.unclaimed_samples)} rows) {s.unclaimed_count === 1 ? "is" : "are"} claimed by no published point
            </summary>
            <p className="muted small">
              In any building. They are never copied. An id here that should be a point's is a historian id that is missing, misspelled or not published yet.
            </p>
            <table className="checks thin">
              <tbody>
                {s.unclaimed.map((u) => (
                  <tr key={u.source_id}>
                    <td>
                      <code>{u.source_id}</code>
                    </td>
                    <td style={{ textAlign: "right" }}>{n(u.samples)} rows</td>
                    <td className="muted">
                      {day(u.first)} to {day(u.last)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        ) : null}
        {busy ? <p className="muted">{busy}</p> : null}
        {said ? <p>{said}</p> : null}
        {err ? <div className="err">{err}</div> : null}
        {sureClear && s ? (
          <p>
            <b>Are you sure?</b> {n(s.landed)} rows leave the landing table and cannot be brought back: they would have to be sent again. What was copied into point data stays.
          </p>
        ) : null}
        <div className="row" style={{ marginTop: 14, flexWrap: "wrap" }}>
          {canEdit && s && s.target && !s.why_not ? (
            <>
              <input ref={file} type="file" accept=".csv,.txt" style={{ display: "none" }} onChange={(e) => (e.target.files?.[0] ? void send(e.target.files[0]) : undefined)} />
              <button disabled={!!busy} onClick={() => file.current?.click()} data-tip="a CSV file with columns source_id, ts, value and optionally unit: one row a sample. It is sent to the landing table, not to point data">
                Send a file…
              </button>
              <button className="primary" disabled={!!busy || !waiting.length} onClick={() => void copy(waiting)}>
                Copy into point data{waiting.length ? ` (${waiting.length} ${waiting.length === 1 ? "month" : "months"})` : ""}
              </button>
              {sureClear ? (
                <button disabled={!!busy} onClick={() => void clear()}>
                  Yes, clear them
                </button>
              ) : (
                <button disabled={!!busy || !s.can_clear} onClick={() => setSureClear(true)} data-tip={s.can_clear ? "delete this building's rows from the landing table, so the store does not hold its history twice" : "offered once every month that has rows is copied"}>
                  Clear landing rows…
                </button>
              )}
            </>
          ) : null}
          {busy && busy.startsWith("Copying") ? (
            <button onClick={() => (stop.current = true)}>Stop after this month</button>
          ) : (
            <button disabled={!!busy} onClick={onClose}>
              Close
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
