import { useEffect, useRef, useState } from "react";
import {
  api,
  type BrickCheckResult,
  type BrickClassChange,
  type BrickDeviation,
  type BrickFinding,
  type BrickRelease,
  type BrickUpgradeSummary,
  type LinkManyResult,
  type MoveResult,
  type PointMove,
  type SetpointPair,
  type SetpointsResult,
  type TooGeneralResult,
} from "./api";
import { can, useMe } from "./auth";
import Standard223 from "./S223Check";

// The ontology check (named so in 0.17.7, on its own page: it covers the
// whole model, and the ontology may not always be Brick alone), and the
// deviations from Brick a person approved (0.12.1).
// Plenum follows Brick; where Brick's rule does not fit the building, the
// finding is approved here, one at a time, with a reason.

const where = (n: { name: string; curie: string; building: string | null }) =>
  `${n.curie.replace(/^[a-z]+:/, "").replace(/_/g, " ")}${n.building ? `, ${n.building}` : ""}`;

function What({ f }: { f: BrickFinding | BrickDeviation }) {
  return (
    <>
      <div>
        <b>{f.subject.name}</b>
        {f.path ? <> {f.path} </> : null}
        {f.object ? <b>{f.object.name}</b> : null}
      </div>
      <div className="muted">
        {where(f.subject)}
        {f.object ? <> → {where(f.object)}</> : null}
      </div>
    </>
  );
}

function FindingRow({ f, edit, done }: { f: BrickFinding; edit: boolean; done: () => void }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const approve = () => {
    setBusy(true);
    setErr(null);
    api
      .approveDeviations([f], reason)
      .then((r) => (r.ok ? done() : setErr(r.problems.join("; "))))
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <tr>
      <td>
        <span className={"pill " + (f.severity === "violation" ? "blocking" : "advisory")}>{f.severity}</span>
      </td>
      <td>
        <What f={f} />
      </td>
      <td>
        {edit ? (
          open ? (
            <div className="row">
              <input
                autoFocus
                style={{ minWidth: 320 }}
                placeholder="Why the model is right as built"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && reason.trim() && approve()}
              />
              <button className="primary" disabled={busy || !reason.trim()} onClick={approve}>
                Approve
              </button>
              <button onClick={() => setOpen(false)}>Cancel</button>
            </div>
          ) : (
            <button onClick={() => setOpen(true)}>Approve deviation</button>
          )
        ) : null}
        {err ? <div className="err-inline">{err}</div> : null}
      </td>
    </tr>
  );
}

function DeviationRow({ d, edit, done }: { d: BrickDeviation; edit: boolean; done: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const revoke = () =>
    api
      .revokeDeviation(d.id)
      .then((r) => (r.ok ? done() : setErr(r.problems.join("; "))))
      .catch((e) => setErr(e.message));
  return (
    <tr>
      <td>
        <What f={d} />
      </td>
      <td>
        <div>{d.reason}</div>
        <div className="muted">
          {d.approved_by}, {d.approved_at.slice(0, 10)}
        </div>
      </td>
      <td>
        {edit ? <button onClick={revoke}>Revoke</button> : null}
        {err ? <div className="err-inline">{err}</div> : null}
      </td>
    </tr>
  );
}

const plural = (n: number, one: string, many = one + "s") => `${n} ${n === 1 ? one : many}`;

function ClassChanges({ rows }: { rows: BrickClassChange[] }) {
  return (
    <table className="checks">
      <thead>
        <tr>
          <th>Class the model uses</th>
          <th>In the model</th>
          <th>Brick says</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((c) => (
          <tr key={c.curie}>
            <td>
              <b>{c.label}</b> <span className="muted mono">{c.curie}</span>
            </td>
            <td>{c.entities.toLocaleString()}</td>
            <td>
              {c.change === "removed" ? "no longer in the release" : "deprecated"}
              {c.replaced_by ? (
                <>
                  : use <span className="mono">{c.replaced_by}</span>
                </>
              ) : null}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// What a Brick release changes for the model (0.18.10): checked before it is
// loaded, and kept with the release once it is.
function UpgradeSummary({ s }: { s: BrickUpgradeSummary }) {
  const nothing =
    !s.new_findings.length && !s.resolved_findings.length && !s.stale.length && !s.reworded.length && !s.model_classes.length;
  return (
    <div className="upgrade-summary">
      <div className="muted">
        Against {s.was}
        {s.checked_at ? `, checked ${new Date(s.checked_at).toLocaleString()} by ${s.checked_by}` : ""}
      </div>
      <dl className="node-facts">
        <div>
          <dt>Violations</dt>
          <dd>
            {s.before.violations} → <b>{s.after.violations}</b>
          </dd>
        </div>
        <div>
          <dt>Warnings</dt>
          <dd>
            {s.before.warnings} → <b>{s.after.warnings}</b>
          </dd>
        </div>
        <div>
          <dt>Approved deviations that still apply</dt>
          <dd>
            {s.before.approved} → <b>{s.after.approved}</b>
          </dd>
        </div>
        <div>
          <dt>Classes</dt>
          <dd>
            {s.classes.after.toLocaleString()}{" "}
            <span className="muted">
              ({s.classes.added} added, {s.classes.removed} gone, {s.classes.newly_deprecated} newly deprecated)
            </span>
          </dd>
        </div>
      </dl>
      {nothing ? <div>This release changes nothing for the model: the same findings, the same approved deviations.</div> : null}
      {s.reworded.length ? (
        <>
          <h3>Approved deviations whose rule Brick reworded: read them again</h3>
          <table className="checks">
            <tbody>
              {s.reworded.map((w) => (
                <tr key={w.deviation.id}>
                  <td>
                    <What f={w.deviation} />
                  </td>
                  <td>
                    <div>{w.deviation.reason}</div>
                    <div className="muted">
                      {w.deviation.approved_by}, {w.deviation.approved_at.slice(0, 10)}
                    </div>
                  </td>
                  <td>
                    <div className="muted">Brick said: {w.was}</div>
                    <div>Brick now says: {w.now}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
      {s.stale.length ? (
        <>
          <h3>Approved deviations this release no longer reports</h3>
          <table className="checks">
            <tbody>
              {s.stale.map((d) => (
                <tr key={d.id}>
                  <td>
                    <What f={d} />
                  </td>
                  <td>
                    <div>{d.reason}</div>
                    <div className="muted">
                      {d.approved_by}, {d.approved_at.slice(0, 10)}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
      {s.new_findings.length ? (
        <>
          <h3>New findings</h3>
          <table className="checks">
            <tbody>
              {s.new_findings.map((f) => (
                <tr key={`${f.subject.id}|${f.path}|${f.object?.id}|${f.component}`}>
                  <td>
                    <span className={"pill " + (f.severity === "violation" ? "blocking" : "advisory")}>{f.severity}</span>
                  </td>
                  <td>
                    <What f={f} />
                  </td>
                  <td className="muted">{f.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
      {s.resolved_findings.length ? (
        <>
          <h3>Findings this release no longer reports</h3>
          <table className="checks">
            <tbody>
              {s.resolved_findings.map((f) => (
                <tr key={`${f.subject.id}|${f.path}|${f.object?.id}|${f.component}`}>
                  <td>
                    <What f={f} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
      {s.model_classes.length ? (
        <>
          <h3>Classes the model uses that this release changes</h3>
          <ClassChanges rows={s.model_classes} />
        </>
      ) : null}
    </div>
  );
}

// The Brick in use, and upgrading it. Anyone reads it; an admin upgrades.
function Release({ release, reload, onLoaded }: { release: BrickRelease | null; reload: () => void; onLoaded: () => void }) {
  const admin = can(useMe(), "admin");
  const pick = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"check" | "load" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (!release) return null;
  const p = release.pending;
  const check = (f: File) => {
    setBusy("check");
    setErr(null);
    api
      .brickUpgradeCheck(f)
      .then((r) => {
        if (!r.ok) setErr(r.problems.join("; "));
        reload();
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(null));
  };
  const load = () => {
    if (!p) return;
    setBusy("load");
    setErr(null);
    api
      .brickUpgradeLoad(p.sha256)
      .then((r) => {
        if (!r.ok) return setErr(r.problems.join("; "));
        reload();
        onLoaded(); // the check, against the release just loaded
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(null));
  };
  const discard = () =>
    api
      .brickUpgradeDiscard()
      .then(reload)
      .catch((e) => setErr(e.message));
  return (
    <div className="panel release">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span>
          <b>Brick {release.version ?? ""}</b>{" "}
          <span className="muted">
            {release.packaged
              ? "the copy packaged with brickschema"
              : `${release.source}, loaded ${release.loaded_at ? new Date(release.loaded_at).toLocaleDateString() : ""}${release.loaded_by ? ` by ${release.loaded_by}` : ""}`}
            {" · "}
            {release.classes.toLocaleString()} classes
          </span>
        </span>
        {admin ? (
          <>
            <input
              ref={pick}
              type="file"
              accept=".ttl,text/turtle"
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) check(f);
              }}
            />
            <button disabled={busy !== null} data-tip="a Brick.ttl from Brick's releases page: it is checked against the model first, not loaded" onClick={() => pick.current?.click()}>
              {busy === "check" ? "Checking the release…" : "Check a newer release"}
            </button>
          </>
        ) : null}
      </div>
      {busy === "check" ? <div className="muted">The model is checked against the Brick in use and against the new release. Nothing is loaded.</div> : null}
      {err ? <div className="err">{err}</div> : null}
      {release.deprecated_in_use.length ? (
        <details>
          <summary>{plural(release.deprecated_in_use.length, "class", "classes")} the model uses that this Brick deprecates</summary>
          <ClassChanges rows={release.deprecated_in_use} />
        </details>
      ) : null}
      {release.summary ? (
        <details>
          <summary>What this release changed when it was loaded</summary>
          <UpgradeSummary s={release.summary} />
        </details>
      ) : null}
      {p ? (
        <div className="pending-release">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <span>
              <span className="pill advisory">checked, not loaded</span> <b>Brick {p.version}</b> <span className="muted">{p.source}</span>
            </span>
            {admin ? (
              <span className="row">
                <button className="primary" disabled={busy !== null} onClick={load}>
                  {busy === "load" ? "Loading…" : `Load Brick ${p.version}`}
                </button>
                <button disabled={busy !== null} onClick={discard}>
                  Discard
                </button>
              </span>
            ) : null}
          </div>
          <UpgradeSummary s={p.summary} />
        </div>
      ) : null}
    </div>
  );
}

// Points whose class says less than their names do (0.42.0). The SHACL
// check above passes a valid but too general class: a reheat valve's
// command left on the VAV box as a plain Valve Position Command. Brick
// says what a valve controls on the valve, so the fix gives the point a
// part of that class (Reheat Valve, Chilled Water Valve) and moves it on.
const label = (curie: string) => curie.replace(/^[a-z]+:/, "").replace(/_/g, " ");

function TooGeneral({ edit }: { edit: boolean }) {
  const [r, setR] = useState<TooGeneralResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [preview, setPreview] = useState<MoveResult | null>(null);
  const load = () => {
    setBusy(true);
    setErr(null);
    setPreview(null);
    api
      .tooGeneral()
      .then(setR)
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const fixable = r ? r.findings.filter((f) => f.suggest) : [];
  const moves: PointMove[] = fixable.map((f) => ({
    point: f.point_id,
    new_part: { name: `${f.owner} ${label(f.suggest as string)}`, brick_class: f.suggest as string },
  }));
  const fix = (commit: boolean) => {
    setBusy(true);
    setErr(null);
    api
      .movePoints(moves, commit)
      .then((m) => {
        if (m.problems.length) setErr(m.problems.join("; "));
        else if (commit) load();
        else setPreview(m);
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <>
      <h2 className="check-section">Point class vs. name</h2>
      <p className="muted check-line">Points whose class says less than their name does.</p>
      <div className="row" style={{ marginBottom: 10 }}>
        <button className="primary" disabled={busy} onClick={load}>
          {busy ? "Checking…" : r ? "Check again" : "Check"}
        </button>
        {r ? (
          Object.keys(r.by_kind).length ? (
            <span className="muted">
              {r.checked.toLocaleString()} points checked:{" "}
              {Object.entries(r.by_kind)
                .map(([k, n]) => `${n} ${k}`)
                .join(", ")}
            </span>
          ) : (
            <>
              <span className="pill ok">none</span>
              <span className="muted">{r.checked.toLocaleString()} points checked</span>
            </>
          )
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}
      {r && fixable.length && edit ? (
        <div className="row" style={{ marginBottom: 10 }}>
          {preview ? (
            <>
              <span>
                Makes {preview.parts_made.length} valve part{preview.parts_made.length === 1 ? "" : "s"} and moves{" "}
                {preview.moved.length} point{preview.moved.length === 1 ? "" : "s"} onto them. Each keeps its id,
                binding and history.
              </span>
              <button className="primary" disabled={busy} onClick={() => fix(true)}>
                Commit
              </button>
              <button onClick={() => setPreview(null)}>Cancel</button>
            </>
          ) : (
            <button disabled={busy} onClick={() => fix(false)}>
              Give {fixable.length} point{fixable.length === 1 ? "" : "s"} the valve the words name
            </button>
          )}
        </div>
      ) : null}
      {r && r.findings.length ? (
        <div className="panel">
        <table className="checks">
          <thead>
            <tr>
              <th>Point</th>
              <th>The device calls it</th>
              <th>What is wrong</th>
              <th>Fix</th>
            </tr>
          </thead>
          <tbody>
            {r.findings.map((f) => (
              <tr key={f.point_id}>
                <td>
                  <b>{f.owner}</b> {f.point}
                  <div className="muted">{f.building}</div>
                </td>
                <td className="mono">{f.device_name ?? "—"}</td>
                <td>
                  {f.kind}: {f.says}
                </td>
                <td>{f.suggest ? `a ${label(f.suggest)} part of ${f.owner}` : "a person decides"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      ) : null}
    </>
  );
}

// Which sensor a setpoint is for (0.44.0): asked only where the owner has
// more than one sensor of the setpoint's quantity.
function Setpoints({ edit }: { edit: boolean }) {
  const [r, setR] = useState<SetpointsResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [preview, setPreview] = useState<LinkManyResult | null>(null);
  const load = () => {
    setBusy(true);
    setErr(null);
    setPreview(null);
    api
      .setpointsToLink()
      .then(setR)
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const pairs: SetpointPair[] = r
    ? r.findings.filter((f) => f.suggest).map((f) => ({ setpoint: f.point_id, sensor: f.suggest!.id }))
    : [];
  const link = (commit: boolean) => {
    setBusy(true);
    setErr(null);
    api
      .linkSetpoints(pairs, commit)
      .then((m) => {
        if (m.problems.length) setErr(m.problems.join("; "));
        else if (commit) load();
        else setPreview(m);
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <>
      <h2 className="check-section">Setpoints and their sensors</h2>
      <p className="muted check-line">Setpoints that could be for more than one sensor.</p>
      <div className="row" style={{ marginBottom: 10 }}>
        <button className="primary" disabled={busy} onClick={load}>
          {busy ? "Checking…" : r ? "Check again" : "Check"}
        </button>
        {r ? (
          r.findings.length ? (
            <span className="muted">
              {r.checked.toLocaleString()} setpoints checked: {r.findings.length} to link, {r.linked} linked
            </span>
          ) : (
            <>
              <span className="pill ok">none</span>
              <span className="muted">
                {r.checked.toLocaleString()} setpoints checked, {r.linked} linked
              </span>
            </>
          )
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}
      {r && pairs.length && edit ? (
        <div className="row" style={{ marginBottom: 10 }}>
          {preview ? (
            <>
              <span>
                Links {preview.linked.length} setpoint{preview.linked.length === 1 ? "" : "s"} to the sensor
                {preview.linked.length === 1 ? "" : "s"} their names pair them with.
              </span>
              <button className="primary" disabled={busy} onClick={() => link(true)}>
                Commit
              </button>
              <button onClick={() => setPreview(null)}>Cancel</button>
            </>
          ) : (
            <button disabled={busy} onClick={() => link(false)}>
              Link {pairs.length} setpoint{pairs.length === 1 ? "" : "s"} the names pair
            </button>
          )}
        </div>
      ) : null}
      {r && r.findings.length ? (
        <div className="panel">
          <table className="checks">
            <thead>
              <tr>
                <th>Setpoint</th>
                <th>Sensors it could be for</th>
                <th>Fix</th>
              </tr>
            </thead>
            <tbody>
              {r.findings.map((f) => (
                <tr key={f.point_id}>
                  <td>
                    <b>{f.owner}</b> {f.point}
                    <div className="muted">{f.building}</div>
                  </td>
                  <td>{f.candidates.map((c) => c.name).join(", ")}</td>
                  <td>{f.suggest ? `link to ${f.suggest.name}` : "a person decides"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}

export default function BrickCheck() {
  const me = useMe();
  const edit = can(me, "operator");
  const [r, setR] = useState<BrickCheckResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [release, setRelease] = useState<BrickRelease | null>(null);
  const loadRelease = () => void api.brickRelease().then(setRelease).catch(() => undefined);
  useEffect(loadRelease, []);
  const run = () => {
    setBusy(true);
    setErr(null);
    api
      .validateBrick()
      .then(setR)
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  // a finding the check could not take apart is still shown, as Brick printed it
  const loose = r ? r.violations.length + r.warnings.length - r.findings.length : 0;
  return (
    <>
      <h1>Ontology check</h1>
      <h2 className="check-section">Brick</h2>
      <p className="muted check-line">Is every class one Brick has, and is every link one Brick allows?</p>
      <Release release={release} reload={loadRelease} onLoaded={run} />
      <div className="row" style={{ marginBottom: 10 }}>
        {edit ? (
          <button className="primary" disabled={busy} onClick={run}>
            {busy ? "Checking…" : r ? "Check again" : "Check"}
          </button>
        ) : (
          <span className="muted">An operator runs the check.</span>
        )}
        {r ? (
          r.ok ? (
            <span className="pill ok">conforms</span>
          ) : (
            <span className="pill blocking">
              {r.violations.length} violation{r.violations.length === 1 ? "" : "s"}
            </span>
          )
        ) : null}
        {r?.deviations.length ? (
          <span className="pill advisory">
            {r.deviations.length} approved deviation{r.deviations.length === 1 ? "" : "s"}
          </span>
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}
      {r && r.findings.length ? (
        <div className="panel">
          <table className="checks">
            <thead>
              <tr>
                <th />
                <th>What Brick does not accept</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {r.findings.map((f) => (
                <FindingRow
                  key={`${f.subject.id}|${f.path}|${f.object?.id}|${f.component}`}
                  f={f}
                  edit={edit}
                  done={run}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {r && loose > 0 ? (
        <div className="panel">
          <pre className="mono" style={{ whiteSpace: "pre-wrap" }}>
            {[...r.violations, ...r.warnings].join("\n\n")}
          </pre>
        </div>
      ) : null}
      {r && r.deviations.length ? (
        <div className="panel">
          <table className="checks">
            <thead>
              <tr>
                <th>Approved deviation</th>
                <th>Reason</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {r.deviations.map((d) => (
                <DeviationRow key={d.id} d={d} edit={edit} done={run} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {r && r.stale.length ? (
        <div className="panel">
          <table className="checks">
            <thead>
              <tr>
                <th>Approved, but no longer reported by the check</th>
                <th>Reason</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {r.stale.map((d) => (
                <DeviationRow key={d.id} d={d} edit={edit} done={run} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <TooGeneral edit={edit} />
      <Setpoints edit={edit} />
      <Standard223 />
    </>
  );
}
