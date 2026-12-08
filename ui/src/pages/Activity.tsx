import { useCallback, useEffect, useState } from "react";
import { activityApi, type ActivityDoc, type ActivityEntry } from "../api";
import { Empty, Loading } from "../States";

// Activity (0.26.0, docs/activity.md): who changed what, and when. The
// database keeps it and the server words it; this page lists it, newest
// first, and narrows it. It asks when it is opened, when a filter changes
// and on Refresh, never on a timer.

function day(at: string): string {
  return new Date(at).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
}

export default function Activity() {
  const [doc, setDoc] = useState<ActivityDoc | null>(null);
  const [entries, setEntries] = useState<ActivityEntry[]>([]);
  const [who, setWho] = useState("");
  const [area, setArea] = useState("");
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(
    (before?: string) => {
      setBusy(true);
      activityApi
        .read({ before, who, area, q })
        .then((got) => {
          setErr(null);
          setDoc(got);
          setEntries((have) => (before ? [...have, ...got.entries] : got.entries));
        })
        .catch((e) => setErr(e.message))
        .finally(() => setBusy(false));
    },
    [who, area, q],
  );
  useEffect(() => load(), [load]);
  if (err && !doc) return <div className="err">{err}</div>;
  if (!doc) return <Loading />;
  const narrowed = Boolean(who || area || q);
  let last = "";
  return (
    <div className="activity">
      <div className="diag-head">
        <h1>Activity</h1>
        <select aria-label="Who" value={who} onChange={(e) => setWho(e.target.value)}>
          <option value="">Everyone</option>
          {doc.people.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
        <select aria-label="What" value={area} onChange={(e) => setArea(e.target.value)}>
          <option value="">Everything</option>
          {doc.areas.map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </select>
        <form
          className="activity-find"
          onSubmit={(e) => {
            e.preventDefault();
            setQ(typed.trim());
          }}
        >
          <input type="search" aria-label="Find a name" placeholder="Find a name" value={typed} onChange={(e) => setTyped(e.target.value)} />
          <button className="small" type="submit">
            Find
          </button>
        </form>
        {narrowed ? (
          <button
            className="small"
            onClick={() => {
              setWho("");
              setArea("");
              setTyped("");
              setQ("");
            }}
          >
            Show everything
          </button>
        ) : null}
        <button className="small" disabled={busy} onClick={() => load()}>
          Refresh
        </button>
      </div>
      <p className="muted small">
        Who changed what, newest first, whichever way it was done: in the web app, by the agent, by an AI assistant or from the command line.{" "}
        {doc.kept_since ? `Kept since ${new Date(doc.kept_since).toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" })}.` : "Nothing has been changed since Plenum began keeping this."}
      </p>
      {err ? <div className="err">{err}</div> : null}
      {entries.length === 0 ? (
        <Empty>{narrowed ? "Nothing matches. Choose Show everything to see all of it." : "Nothing has been changed yet. The next change anyone makes will be listed here."}</Empty>
      ) : (
        <section className="panel activity-list">
          {entries.map((e, i) => {
            const d = day(e.at);
            const head = d !== last;
            last = d;
            return (
              <div key={`${e.at}-${e.who}-${i}`}>
                {head ? <h3 className="activity-day">{d}</h3> : null}
                <div className="activity-entry">
                  <div className="activity-when">{new Date(e.at).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}</div>
                  <div className="activity-who">
                    <b>{e.who}</b>
                    {e.via ? <div className="muted small">through {e.via}</div> : null}
                  </div>
                  <ul className="activity-lines">
                    {e.lines.map((ln, j) => (
                      <li key={j}>
                        <span className="activity-area">{ln.area}</span> {ln.text}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            );
          })}
        </section>
      )}
      {doc.older ? (
        <button className="small activity-older" disabled={busy} onClick={() => load(doc.older ?? undefined)}>
          Show older
        </button>
      ) : null}
    </div>
  );
}
