import { useEffect, useState } from "react";
import { api, CHANGED, notifyChanged, type PointHistory as History } from "./api";

// Times from the server are UTC; a stretch's have no zone written.
const utc = (t: string) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(t) ? t : t + "Z");
const when = (t: string) =>
  utc(t).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const count = (n: number) => `${n.toLocaleString()} sample${n === 1 ? "" : "s"}`;

// The samples of a point that are already in the analytics store: which
// adjustment each stretch was sent under, and the offer to rewrite the
// earlier ones to the present adjustment (0.21.0). Shown only when there is
// something to say: an adjustment was ever published, or a correction made.
export default function PointHistory({ id, canEdit }: { id: string; canEdit: boolean }) {
  const [h, setH] = useState<History | null>(null);
  const [open, setOpen] = useState(false); // the "Correct them" form
  const [since, setSince] = useState(""); // a local date; "": from the first sample
  const [dry, setDry] = useState<null | { samples: number; problem: string | null; note: string }>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const load = () =>
      api
        .pointHistory(id)
        .then((r) => live && setH(r))
        .catch(() => live && setH(null));
    void load();
    window.addEventListener(CHANGED, load);
    return () => {
      live = false;
      window.removeEventListener(CHANGED, load);
    };
  }, [id]);
  useEffect(() => {
    setOpen(false);
    setSince("");
    setErr(null);
  }, [id]);

  const sinceIso = since ? new Date(since + "T00:00:00").toISOString() : null;
  useEffect(() => {
    if (!open) return setDry(null);
    let live = true;
    setDry(null);
    api
      .correctPointHistory(id, sinceIso, false)
      .then((r) => live && setDry({ samples: r.samples, problem: r.problems.length ? r.problems.join("; ") : null, note: r.note }))
      .catch((e) => live && setDry({ samples: 0, problem: (e as Error).message, note: "" }));
    return () => {
      live = false;
    };
  }, [open, id, sinceIso]);

  if (!h || h.problems.length) return null;
  if (h.stretches.length < 2 && !h.corrections.length) return null;

  async function go(fn: () => Promise<{ problems: string[] }>, then?: () => void) {
    setBusy(true);
    setErr(null);
    try {
      const r = await fn();
      if (r.problems.length) return setErr(r.problems.join("; "));
      then?.();
      notifyChanged();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const now = h.now ?? "as the device sends it";
  return (
    <div className="point-history">
      <h3 data-tip="the samples already in the analytics store, and the adjustment each stretch was sent under">Samples already stored</h3>
      {h.stretches.length > 1 ? (
        <ul className="plain">
          {h.stretches.map((s, i) => (
            <li key={i}>
              <span className="muted">
                {s.through ? `${i === 0 ? "up to" : `${when(s.after)} to`} ${when(s.through)}` : `since ${when(s.after)}`}
              </span>{" "}
              {s.words ?? "as the device sent it"}
            </li>
          ))}
        </ul>
      ) : (
        <div className="muted">All of them read {now}.</div>
      )}

      {h.can_correct && canEdit && !open ? (
        <div className="row" style={{ gap: 8 }}>
          <span>Earlier samples do not read as the point does now.</span>
          <button className="small" disabled={busy} data-tip="rewrite the earlier samples to the present adjustment. What was first sent is kept, and it can be undone" onClick={() => setOpen(true)}>
            Correct them…
          </button>
        </div>
      ) : null}
      {!h.can_correct && h.why_not && h.stretches.length > 1 ? <div className="muted">{h.why_not[0].toUpperCase() + h.why_not.slice(1)}.</div> : null}

      {open ? (
        <form
          className="editform adjust-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!dry || dry.problem) return;
            void go(
              () => api.correctPointHistory(id, sinceIso, true),
              () => setOpen(false),
            );
          }}
        >
          <div className="row">
            <label htmlFor="ph-since">Starting from</label>
            <input id="ph-since" type="date" value={since} onChange={(e) => setSince(e.target.value)} />
            <span className="muted">{since ? "" : "the first sample"}</span>
          </div>
          <div className="adjust-seen" aria-live="polite">
            {!dry ? (
              <span className="muted">Counting…</span>
            ) : dry.problem ? (
              <span className="bad">{dry.problem[0].toUpperCase() + dry.problem.slice(1)}</span>
            ) : dry.note ? (
              dry.note
            ) : (
              <>
                {count(dry.samples)} will be rewritten to read {now}. What was first sent is kept, and you can undo this.
              </>
            )}
          </div>
          <div className="row">
            <button className="primary small" type="submit" disabled={busy || !dry || !!dry.problem}>
              {busy ? "Correcting…" : "Correct samples"}
            </button>
            <button className="small" type="button" disabled={busy} onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}
      {err ? <div className="bad">{err}</div> : null}

      {h.corrections.length ? (
        <ul className="plain point-corrections">
          {h.corrections.map((c) => (
            <li key={c.id} className={c.state === "undone" ? "muted" : undefined}>
              <span>
                {c.state === "undone" ? "Undone: " : c.state === "done" ? "" : "Stopped part way: "}
                {count(c.samples)} {c.since ? `from ${when(c.since)}` : "from the first sample"} corrected to {c.words ?? "as the device sends it"}
                <span className="muted">
                  {" "}
                  · {c.by ?? "someone"}, {when(c.at)}
                </span>
              </span>
              {c.can_undo && canEdit ? (
                <button
                  className="small"
                  disabled={busy}
                  onClick={() => {
                    if (!window.confirm("Undo this correction? The samples will read again as they were sent.")) return;
                    void go(() => api.undoPointHistory(c.id));
                  }}
                >
                  Undo
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
