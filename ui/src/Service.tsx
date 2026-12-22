import { useState } from "react";
import { api, type EditResult, type MechEquipment, type ServiceResult } from "./api";

// In service, or out of service (0.45.0): an equipment decommissioned or shut
// down for works. Out of service, its points are no longer read from their
// devices (the device stays, for what else it serves), nothing it sends from
// that day goes to the data foundation, data quality and Home stop asking
// about it, and Mechanical hides it unless asked to show it. What is stored
// stays and Trends reads it. Its parts follow unless left out. The dry run
// says what changes, then it is done; back in service the same way.
const today = () => new Date().toISOString().slice(0, 10);

export default function Service({
  eq,
  canEdit,
  busy,
  run,
}: {
  eq: MechEquipment;
  canEdit: boolean;
  busy: boolean;
  run: (fn: () => Promise<EditResult>) => Promise<void> | void;
}) {
  const out = eq.in_service === false;
  const [open, setOpen] = useState(false);
  const [date, setDate] = useState(today());
  const [note, setNote] = useState("");
  const [parts, setParts] = useState(true);
  const [dry, setDry] = useState<ServiceResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const status = out ? "in_service" : "out_of_service";
  const reset = () => {
    setOpen(false);
    setDry(null);
    setErr(null);
    setNote("");
    setDate(today());
  };
  const check = () => {
    setErr(null);
    api
      .setService(eq.id, status, date || null, note.trim() || null, parts, false)
      .then((r) => (r.problems.length ? setErr(r.problems.join("; ")) : setDry(r)))
      .catch((e) => setErr((e as Error).message));
  };
  return (
    <>
      <h3>Service</h3>
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        {out ? (
          <span>
            <span className="pill">out of service{eq.service_changed_on ? ` since ${eq.service_changed_on}` : ""}</span>
            {eq.service_note ? <span className="muted small"> {eq.service_note}</span> : null}
          </span>
        ) : (
          <span className="muted">
            in service{eq.service_changed_on ? ` since ${eq.service_changed_on}` : ""}
          </span>
        )}
        {canEdit && !open ? (
          <button
            className="small"
            disabled={busy}
            data-tip={
              out
                ? "its points are read again, from the day you give"
                : "decommissioned or shut down: its points stop being read, and it is left out of data quality and Home"
            }
            onClick={() => setOpen(true)}
          >
            {out ? "Back in service…" : "Take out of service…"}
          </button>
        ) : null}
      </div>
      {open ? (
        <div className="note-inline">
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            <label className="small">
              from{" "}
              <input type="date" value={date} aria-label="the day it changed" onChange={(e) => { setDate(e.target.value); setDry(null); }} />
            </label>
            <input value={note} placeholder="why (optional)" aria-label="why" onChange={(e) => setNote(e.target.value)} />
            <label className="small" data-tip="its parts (an air handler's fans, a plant's chillers) follow it">
              <input type="checkbox" checked={parts} onChange={(e) => { setParts(e.target.checked); setDry(null); }} /> with its parts
            </label>
          </div>
          {err ? <div className="err">{err}</div> : null}
          {dry ? (
            <div className="small" style={{ marginTop: 4 }}>
              {dry.changes.map((c) => (
                <div key={c.id}>
                  {c.name}
                  {c.part ? <span className="muted"> (part)</span> : null}: {c.points} point{c.points === 1 ? "" : "s"}
                </div>
              ))}
              {dry.unchanged.length ? <div className="muted">already so: {dry.unchanged.join(", ")}</div> : null}
              {(dry.notes ?? []).map((n) => (
                <div key={n} className="muted">
                  {n}
                </div>
              ))}
            </div>
          ) : null}
          <div className="row" style={{ gap: 6, marginTop: 4 }}>
            {dry ? (
              <button
                className="small primary"
                disabled={busy}
                onClick={() => {
                  const d = date || null;
                  reset();
                  void run(() => api.setService(eq.id, status, d, note.trim() || null, parts, true));
                }}
              >
                {out ? "Put back in service" : "Take out of service"}
              </button>
            ) : (
              <button className="small" disabled={busy} onClick={check}>
                Check what changes
              </button>
            )}
            <button className="small" onClick={reset}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
    </>
  );
}
