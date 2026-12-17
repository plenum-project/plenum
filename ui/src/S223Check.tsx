import { Fragment, useEffect, useRef, useState } from "react";
import {
  api,
  type S223Check,
  type S223CrosswalkRow,
  type S223Import,
  type S223ImportRemoved,
  type S223LoadSummary,
  type S223State,
} from "./api";
import { can, useMe } from "./auth";

// ASHRAE 223 beside Brick (0.36.0), on the Ontology check page. Brick stays
// the model's ontology; this is the same model said in a second standard and
// checked against that standard's own rules, one building at a time.
// A finding is one of two kinds, and they are never added together: what the
// model says that 223 refuses, and what 223 requires that the model does not
// hold yet (the inlets, outlets and connections Plenum does not record).

// The standard's own words, readable: its class names come in backticks, and
// a rule about one thing calls that thing X (the names are listed under it).
const tidy223 = (m: string) => m.replace(/`([^`]+)`/g, "$1").replace(/^X\b/, "It");

function Groups({ c }: { c: S223Check }) {
  if (!c.groups.length) return <div className="muted">Nothing was reported.</div>;
  return (
    <table className="checks">
      <tbody>
        {c.groups.map((g, i) => (
          <tr key={i}>
            <td style={{ whiteSpace: "nowrap" }}>
              {g.kind === "missing" ? (
                <span className="pill">missing info</span>
              ) : (
                <span className={"pill " + (g.severity === "violation" ? "blocking" : "advisory")}>{g.severity}</span>
              )}
            </td>
            <td style={{ textAlign: "right" }}>{g.count.toLocaleString()}</td>
            <td>
              {tidy223(g.message)}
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

// A project's 223 model read into a building (0.39.0). The file is read first
// and what it would do is shown; nothing is kept until the person says so.
// An import can be taken out again as one piece.

function counted(c: Record<string, number> | undefined) {
  const order = ["spaces", "zones", "equipment", "points"];
  const said = order.filter((k) => c?.[k]).map((k) => `${c![k].toLocaleString()} ${k}`);
  return said.length ? said.join(", ") : "nothing";
}

function ImportLines({ r }: { r: S223Import }) {
  const m = r.summary;
  if (!("statements" in m)) return null;
  return (
    <div>
      <div>
        New: <b>{counted(m.made)}</b>. Matched to what is already there: <b>{counted(m.matched)}</b>.
      </div>
      <div>
        {m.ports.toLocaleString()} connection points (inlets and outlets), {m.connections.toLocaleString()} connections
        (ducts, pipes, wires), {m.junctions.toLocaleString()} junction{m.junctions === 1 ? "" : "s"},{" "}
        {m.domain_spaces.toLocaleString()} domain spaces.
      </div>
      <div>
        {m.feeds.toLocaleString()} feeds link{m.feeds === 1 ? "" : "s"} follow from the connections
        {m.feeds_already ? ` (${m.feeds_already.toLocaleString()} were there already)` : ""}
        {m.loops ? `. ${m.loops.toLocaleString()} way${m.loops === 1 ? "" : "s"} back (return ducts and pipes) stay as connections only` : ""}.
      </div>
      <div className="muted">
        {m.statements.toLocaleString()} statements in the file. {m.kept.toLocaleString()} say things Plenum has no table
        for: they are kept as said, and the 223 export writes them back.
      </div>
      {m.skipped.map((x, i) => (
        <div key={i} className="muted">
          {x}
        </div>
      ))}
      {r.check ? (
        <div style={{ marginTop: 6 }}>
          The file against 223's own rules:{" "}
          {r.check.broken ? (
            <span className="pill blocking">{r.check.broken.toLocaleString()} fail the standard</span>
          ) : (
            <span className="pill ok">nothing fails the standard</span>
          )}{" "}
          <span className="muted">
            {r.check.missing.toLocaleString()} missing info, {r.check.warnings.toLocaleString()} warning
            {r.check.warnings === 1 ? "" : "s"}
          </span>
          {r.check.groups
            .filter((g) => g.severity === "violation")
            .slice(0, 8)
            .map((g, i) => (
              <div key={i} className="muted">
                {g.count.toLocaleString()} × {tidy223(g.message)}
              </div>
            ))}
        </div>
      ) : null}
    </div>
  );
}

function Imports({ state, edit, onChange }: { state: S223State; edit: boolean; onChange: () => void }) {
  const pick = useRef<HTMLInputElement>(null);
  const [rows, setRows] = useState<S223Import[] | null>(null);
  const [building, setBuilding] = useState<string>("");
  const [file, setFile] = useState<File | null>(null);
  const [read, setRead] = useState<S223Import | null>(null);
  const [going, setGoing] = useState<{ id: string; r: S223ImportRemoved } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const reload = () =>
    void api
      .s223Imports()
      .then((r) => setRows(r.imports))
      .catch((e) => setErr(e.message));
  useEffect(reload, []);
  const target = building || state.buildings[0]?.building_id || "";
  const run = (f: File | null, commit: boolean) => {
    setBusy(true);
    setErr(null);
    api
      .s223Import(target, f, commit, !commit && state.release.validator)
      .then((r) => {
        if (!r.ok) {
          setErr(r.problems.join("; "));
          setRead(null);
        } else if (r.committed) {
          setRead(null);
          setFile(null);
          reload();
          onChange();
        } else {
          setFile(f);
          setRead(r);
        }
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const remove = (id: string, commit: boolean) => {
    setBusy(true);
    setErr(null);
    api
      .s223ImportRemove(id, commit)
      .then((r) => {
        if (!r.ok) setErr(r.problems.join("; "));
        else if (r.committed) {
          setGoing(null);
          reload();
          onChange();
        } else setGoing({ id, r });
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <>
      <h2 className="check-section">Read in a 223 file</h2>
      <p className="muted check-line">
        Bring in a building handed over as a 223 model. Nothing is kept until you say so.
      </p>
      {edit && state.buildings.length ? (
        <div className="row" style={{ marginBottom: 8 }}>
          <label>
            Into{" "}
            <select value={target} onChange={(e) => setBuilding(e.target.value)} disabled={busy || read !== null}>
              {state.buildings.map((b) => (
                <option key={b.building_id} value={b.building_id}>
                  {b.building}
                </option>
              ))}
            </select>
          </label>
          <input
            ref={pick}
            type="file"
            accept=".ttl,text/turtle"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) run(f, false);
            }}
          />
          <button className="small" disabled={busy || read !== null} onClick={() => pick.current?.click()}>
            {busy && !read && !going ? "Reading…" : "Read a 223 file in"}
          </button>
          <button
            className="small"
            disabled={busy || read !== null}
            data-tip="the file that comes with Plenum: the air system of the sample building of `plenum demo`, in full 223. Read it into that building to see what a handover looks like."
            onClick={() => run(null, false)}
          >
            Try the sample file
          </button>
        </div>
      ) : null}
      {err ? <div className="err">{err}</div> : null}
      {read ? (
        <div className="panel release">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <span>
              <span className="pill advisory">read, not kept</span> <b>{read.source}</b>{" "}
              <span className="muted">into {read.building}</span>
            </span>
            <span className="row">
              <button className="primary" disabled={busy} onClick={() => run(file, true)}>
                {busy ? "Reading it in…" : "Read it in"}
              </button>
              <button className="small" disabled={busy} onClick={() => setRead(null)}>
                Cancel
              </button>
            </span>
          </div>
          <ImportLines r={read} />
        </div>
      ) : null}
      <div className="panel">
        {!rows ? (
          <div className="muted">Loading…</div>
        ) : rows.length === 0 ? (
          <div className="muted">No 223 file has been read in.</div>
        ) : (
          <table className="checks">
            <thead>
              <tr>
                <th>Building</th>
                <th>File</th>
                <th>Read in</th>
                <th>What it gave</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((i) => (
                <Fragment key={i.import_id}>
                  <tr>
                    <td>
                      <b>{i.building}</b>
                    </td>
                    <td>{i.source}</td>
                    <td className="muted">
                      {i.loaded_at ? new Date(i.loaded_at).toLocaleString() : ""}
                      {i.loaded_by ? ` by ${i.loaded_by}` : ""}
                    </td>
                    <td className="muted">
                      {"statements" in i.summary
                        ? `new: ${counted(i.summary.made)} · matched: ${counted(i.summary.matched)} · ${i.summary.ports.toLocaleString()} connection points, ${i.summary.connections.toLocaleString()} connections`
                        : ""}
                    </td>
                    <td style={{ textAlign: "right" }}>
                      {edit ? (
                        <button className="small" disabled={busy} onClick={() => remove(i.import_id!, false)}>
                          Take out
                        </button>
                      ) : null}
                    </td>
                  </tr>
                  {going?.id === i.import_id ? (
                    <tr>
                      <td colSpan={5}>
                        <div className="row" style={{ justifyContent: "space-between" }}>
                          <span>
                            Taking it out removes{" "}
                            <b>
                              {Object.entries(going.r.removed)
                                .filter(([, n]) => n)
                                .map(([k, n]) => `${n.toLocaleString()} ${k}`)
                                .join(", ") || "nothing"}
                            </b>
                            . What it only matched stays.
                            {going.r.left.map((x, k) => (
                              <div key={k} className="muted">
                                {x}
                              </div>
                            ))}
                          </span>
                          <span className="row">
                            <button className="primary" disabled={busy} onClick={() => remove(i.import_id!, true)}>
                              Take it out
                            </button>
                            <button className="small" disabled={busy} onClick={() => setGoing(null)}>
                              Cancel
                            </button>
                          </span>
                        </div>
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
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
      <h2 className="check-section">ASHRAE 223</h2>
      <p className="muted check-line">The same model, checked against Standard 223&apos;s rules, one building at a time.</p>
      <div className="panel release">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <span>
            <b>{rel.release.replace(/\s*\(.*\)$/, "")}</b>{" "}
            <span className="muted">
              {rel.packaged
                ? "the copy packaged with Plenum"
                : `${rel.source}, loaded ${rel.loaded_at ? new Date(rel.loaded_at).toLocaleDateString() : ""}${rel.loaded_by ? ` by ${rel.loaded_by}` : ""}`}
              {" · "}
              {rel.classes.toLocaleString()} classes · {(rel.by_family["Medium"] ?? 0).toLocaleString()} mediums ·{" "}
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
              <button disabled={busy !== null} data-tip="the standard's ontology file, 223p.ttl from data.ashrae.org. It is read first: nothing is loaded until you say so." onClick={() => pick.current?.click()}>
                {busy === "release" ? "Checking the release…" : "Check a newer release"}
              </button>
              {!rel.packaged ? (
                <button disabled={busy !== null} data-tip="go back to the release that ships inside Plenum" onClick={() => release(null, false)}>
                  Use the packaged copy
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
                <th>Last check</th>
                <th style={{ textAlign: "right" }} data-tip="what the model says that 223 does not accept">
                  Fails the standard
                </th>
                <th style={{ textAlign: "right" }} data-tip="what 223 asks for that nobody has recorded yet, such as inlets, outlets and the ducts between them: not a fault">
                  Missing info
                </th>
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
      <Imports state={state} edit={edit} onChange={reload} />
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
