import { Fragment, useEffect, useRef, useState } from "react";
import { api, type S223Check, type S223CrosswalkRow, type S223LoadSummary, type S223State } from "./api";
import { can, useMe } from "./auth";

// ASHRAE 223 beside Brick (0.36.0), on the Ontology check page. Brick stays
// the model's ontology; this is the same model said in a second standard and
// checked against that standard's own rules, one building at a time.
// A finding is one of two kinds, and they are never added together: what the
// model says that 223 refuses, and what 223 requires that the model does not
// hold yet (the inlets, outlets and connections Plenum does not record).

function Groups({ c }: { c: S223Check }) {
  if (!c.groups.length) return <div className="muted">Nothing was reported.</div>;
  return (
    <table className="checks">
      <tbody>
        {c.groups.map((g, i) => (
          <tr key={i}>
            <td style={{ whiteSpace: "nowrap" }}>
              {g.kind === "missing" ? (
                <span className="pill">not recorded</span>
              ) : (
                <span className={"pill " + (g.severity === "violation" ? "blocking" : "advisory")}>{g.severity}</span>
              )}
            </td>
            <td style={{ textAlign: "right" }}>{g.count.toLocaleString()}</td>
            <td>
              {g.message}
              <div className="muted">
                {g.examples.map((e) => e.name).join(", ")}
                {g.count > g.examples.length ? ", …" : ""}
              </div>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Crosswalk() {
  const [rows, setRows] = useState<S223CrosswalkRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api
      .s223Crosswalk()
      .then((r) => setRows(r.rows))
      .catch((e) => setErr(e.message));
  }, []);
  if (err) return <div className="err">{err}</div>;
  if (!rows) return <div className="muted">Loading…</div>;
  return (
    <table className="checks">
      <thead>
        <tr>
          <th>Brick class in use</th>
          <th style={{ textAlign: "right" }}>Things</th>
          <th>Written in 223 as</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.brick}>
            <td>
              <b>{r.label}</b> <span className="muted mono">{r.brick}</span>
            </td>
            <td style={{ textAlign: "right" }}>{r.entities.toLocaleString()}</td>
            <td>
              {r.s223 ? (
                <>
                  <span className="mono">s223:{r.s223}</span>{" "}
                  <span className="muted">{r.own ? "set here" : r.via ? `as ${r.via}` : ""}</span>
                </>
              ) : (
                <span className="muted">no 223 class</span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function Standard223() {
  const me = useMe();
  const edit = can(me, "operator");
  const admin = can(me, "admin");
  const pick = useRef<HTMLInputElement>(null);
  const [state, setState] = useState<S223State | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null); // a building id, or "release"
  const [open, setOpen] = useState<string | null>(null);
  const [classes, setClasses] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [read, setRead] = useState<S223LoadSummary | null>(null);
  const reload = () =>
    void api
      .s223()
      .then(setState)
      .catch((e) => setErr(e.message));
  useEffect(reload, []);
  if (!state) return err ? <div className="err">{err}</div> : null;
  const rel = state.release;
  const check = (id: string) => {
    setBusy(id);
    setErr(null);
    api
      .s223Check(id)
      .then((r) => {
        if (r.problems.length) setErr(r.problems.join("; "));
        else setOpen(id);
        reload();
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(null));
  };
  const release = (f: File | null, commit: boolean) => {
    setBusy("release");
    setErr(null);
    api
      .s223Load(f, commit)
      .then((r) => {
        if (!r.ok) {
          setErr(r.problems.join("; "));
          setFile(null);
          setRead(null);
        } else if (r.committed) {
          setFile(null);
          setRead(null);
          reload();
        } else {
          setFile(f);
          setRead(r.summary);
        }
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(null));
  };
  return (
    <>
      <h2 style={{ marginTop: 28 }}>ASHRAE 223</h2>
      <p className="muted" style={{ maxWidth: 760 }}>
        The same model, said in ASHRAE Standard 223 and checked against that standard's own rules, one building at a
        time. Brick stays the model's ontology. 223 also describes each equipment's inlets and outlets and the ducts and
        pipes between them; Plenum does not record those yet, and the check lists them as not recorded, not as faults.
      </p>
      <div className="panel release">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <span>
            <b>{rel.release}</b>{" "}
            <span className="muted">
              {rel.loaded_by && !rel.packaged ? `by ${rel.loaded_by} · ` : ""}
              {rel.classes.toLocaleString()} classes, {(rel.by_family["Medium"] ?? 0).toLocaleString()} mediums ·{" "}
              {rel.crosswalk + rel.own} Brick classes have a 223 class
            </span>
          </span>
          {admin ? (
            <span className="row">
              <input
                ref={pick}
                type="file"
                accept=".ttl,text/turtle"
                style={{ display: "none" }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) release(f, false);
                }}
              />
              <button className="small" disabled={busy !== null} data-tip="the standard's ontology file, 223p.ttl from data.ashrae.org. It is read first: nothing is loaded until you say so." onClick={() => pick.current?.click()}>
                {busy === "release" ? "Reading…" : "Check a newer release…"}
              </button>
              {!rel.packaged ? (
                <button className="small" disabled={busy !== null} data-tip="go back to the release that ships inside Plenum" onClick={() => release(null, false)}>
                  Use the packaged copy…
                </button>
              ) : null}
            </span>
          ) : null}
        </div>
        {read ? (
          <div className="pending-release">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>
                <span className="pill advisory">read, not loaded</span> <b>{read.release}</b>{" "}
                <span className="muted">in place of {read.was}</span>
              </span>
              <span className="row">
                <button className="primary" disabled={busy !== null} onClick={() => release(file, true)}>
                  Load this release
                </button>
                <button
                  className="small"
                  disabled={busy !== null}
                  onClick={() => {
                    setFile(null);
                    setRead(null);
                  }}
                >
                  Cancel
                </button>
              </span>
            </div>
            <div className="muted">
              {read.classes.toLocaleString()} classes: {read.added.length} added, {read.removed.length} removed.
              {read.mediums_in_use_removed.length + read.classes_in_use_removed.length === 0
                ? " Nothing this model names is removed."
                : ""}
            </div>
            {read.mediums_in_use_removed.map((m) => (
              <div key={m.medium}>
                Removed, and recorded on {m.links} link{m.links === 1 ? "" : "s"}: medium <span className="mono">{m.medium}</span>
              </div>
            ))}
            {read.classes_in_use_removed.map((c) => (
              <div key={c.brick}>
                Removed, and in use: <span className="mono">{c.brick}</span> is written as <span className="mono">s223:{c.s223}</span>
              </div>
            ))}
          </div>
        ) : null}
        {!rel.validator ? (
          <div className="muted" style={{ marginTop: 8 }}>
            The 223 check cannot run on this host yet: its validator is an optional part of Plenum (the s223 extra; see
            Help). The export and the mediums work without it.
          </div>
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}
      <div className="panel">
        {state.buildings.length === 0 ? (
          <div className="muted">No building yet.</div>
        ) : (
          <table className="checks">
            <thead>
              <tr>
                <th>Building</th>
                <th>Last 223 check</th>
                <th style={{ textAlign: "right" }}>Against the standard</th>
                <th style={{ textAlign: "right" }}>Not recorded yet</th>
                <th style={{ textAlign: "right" }}>No 223 class</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {state.buildings.map((b) => (
                <Fragment key={b.building_id}>
                  <tr>
                    <td>
                      <b>{b.building}</b>
                    </td>
                    <td className="muted">
                      {b.checked_at
                        ? `${new Date(b.checked_at).toLocaleString()}${b.checked_by ? ` by ${b.checked_by}` : ""} · ${b.statements.toLocaleString()} statements, ${b.seconds} s`
                        : "not checked yet"}
                      {b.stale ? <div>checked against another release: {b.release}</div> : null}
                    </td>
                    <td style={{ textAlign: "right" }}>
                      {b.checked_at ? (
                        b.broken ? (
                          <span className="pill blocking">{b.broken.toLocaleString()}</span>
                        ) : (
                          <span className="pill ok">none</span>
                        )
                      ) : null}
                    </td>
                    <td style={{ textAlign: "right" }}>{b.checked_at ? b.missing.toLocaleString() : ""}</td>
                    <td style={{ textAlign: "right" }}>{b.checked_at ? b.untyped.toLocaleString() : ""}</td>
                    <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                      {b.checked_at ? (
                        <button className="small" onClick={() => setOpen(open === b.building_id ? null : b.building_id)}>
                          {open === b.building_id ? "Hide" : "Show"}
                        </button>
                      ) : null}{" "}
                      {edit && rel.validator ? (
                        <button className="small" disabled={busy !== null} onClick={() => check(b.building_id)}>
                          {busy === b.building_id ? "Checking…" : b.checked_at ? "Check again" : "Check"}
                        </button>
                      ) : null}
                    </td>
                  </tr>
                  {open === b.building_id ? (
                    <tr>
                      <td colSpan={6}>
                        <Groups c={b} />
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="row" style={{ marginTop: 10 }}>
        <button className="small" onClick={() => setClasses(!classes)}>
          {classes ? "Hide" : "Show"} which 223 class each Brick class is written as
        </button>
      </div>
      {classes ? (
        <div className="panel">
          <Crosswalk />
        </div>
      ) : null}
    </>
  );
}
