import { useEffect, useState } from "react";
import {
  api,
  notifyChanged,
  type LinkManyResult,
  type MoveResult,
  type PointMove,
  type SetpointLinksResult,
  type SetpointPair,
  type SetpointsResult,
  type TooGeneralResult,
} from "./api";

// Needs attention, on Data integration's Points tab (0.45.3): two checks of
// what points are, moved from the Ontology check page, where the owner looked
// for them as work on points and not on the ontology. The Ontology check keeps
// a line each with the count and a link here.
//
//   Point class vs. name          points whose class says less than their
//                                 name does (0.42.0)
//   Setpoints and their sensors   which sensor each setpoint is for (0.44.0):
//                                 pick one per row and Link it, tick several,
//                                 or link the suggested ones; the links made
//                                 are listed with Unlink
//
// Each is read when it is opened, for the building chosen at the top of the
// page (or every building), and again with Check again.

export type Attention = "class" | "setpoints";

const label = (curie: string) => curie.replace(/^[a-z]+:/, "").replace(/_/g, " ");
const plural = (n: number, one: string, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;

export default function NeedsAttention({ building, edit, open }: { building: string; edit: boolean; open: Attention | null }) {
  return (
    <div className="needs-attention">
      <div className="na-title">Needs attention</div>
      <TooGeneral building={building} edit={edit} startOpen={open === "class"} />
      <Setpoints building={building} edit={edit} startOpen={open === "setpoints"} />
    </div>
  );
}

// a section that reads its check the first time it is opened
function Section({
  id,
  title,
  line,
  count,
  startOpen,
  onOpen,
  children,
}: {
  id: string;
  title: string;
  line: string;
  count: string | null;
  startOpen: boolean;
  onOpen: () => void;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(startOpen);
  useEffect(() => {
    if (startOpen) setOpen(true);
  }, [startOpen]);
  useEffect(() => {
    if (open) onOpen();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  return (
    <details id={id} open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>
        <b>{title}</b> <span className="muted">{count ?? line}</span>
      </summary>
      <div className="na-body">{children}</div>
    </details>
  );
}

// Points whose class says less than their names do (0.42.0). The SHACL
// check passes a valid but too general class: a reheat valve's command left
// on the VAV box as a plain Valve Position Command. Brick says what a valve
// controls on the valve, so the fix gives the point a part of that class
// (Reheat Valve, Chilled Water Valve) and moves it on.
function TooGeneral({ building, edit, startOpen }: { building: string; edit: boolean; startOpen: boolean }) {
  const [r, setR] = useState<TooGeneralResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [preview, setPreview] = useState<MoveResult | null>(null);
  const load = () => {
    setBusy(true);
    setErr(null);
    setPreview(null);
    api
      .tooGeneral(building || undefined)
      .then(setR)
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  // another building: what was read is not its
  useEffect(() => setR(null), [building]);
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
        else if (commit) {
          load();
          notifyChanged();
        } else setPreview(m);
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <Section
      id="point-class"
      title="Point class vs. name"
      line="points whose class says less than their name does"
      count={r ? `${plural(r.findings.length, "point")} of ${r.checked.toLocaleString()}` : null}
      startOpen={startOpen}
      onOpen={() => r || load()}
    >
      <div className="row" style={{ marginBottom: 10 }}>
        <button disabled={busy} onClick={load}>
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
                Makes {preview.parts_made.length} valve part{preview.parts_made.length === 1 ? "" : "s"} and moves {preview.moved.length} point
                {preview.moved.length === 1 ? "" : "s"} onto them. Each keeps its id, binding and history.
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
        <table className="checks thin">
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
                  {building ? null : <div className="muted">{f.building}</div>}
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
      ) : null}
    </Section>
  );
}

// Which sensor a setpoint is for (0.44.0): asked only where a reader cannot
// pair them on its own. Each row has the sensors it could be for, the
// suggested one chosen (0.45.3), and Link; ticked rows are linked together.
function Setpoints({ building, edit, startOpen }: { building: string; edit: boolean; startOpen: boolean }) {
  const [r, setR] = useState<SetpointsResult | null>(null);
  const [made, setMade] = useState<SetpointLinksResult | null>(null);
  const [choice, setChoice] = useState<Record<string, string>>({}); // setpoint -> the sensor chosen
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ pairs: SetpointPair[]; what: string; m: LinkManyResult } | null>(null);
  const load = () => {
    setBusy(true);
    setErr(null);
    setPreview(null);
    const b = building || undefined;
    Promise.all([api.setpointsToLink(b), api.setpointLinks(b)])
      .then(([found, links]) => {
        setR(found);
        setMade(links);
        setChoice(Object.fromEntries(found.findings.map((f) => [f.point_id, f.suggest?.id ?? ""])));
        setTicked(new Set());
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  useEffect(() => {
    setR(null);
    setMade(null);
  }, [building]);
  const suggested: SetpointPair[] = r ? r.findings.filter((f) => f.suggest).map((f) => ({ setpoint: f.point_id, sensor: f.suggest!.id })) : [];
  const tickedPairs: SetpointPair[] = r ? r.findings.filter((f) => ticked.has(f.point_id) && choice[f.point_id]).map((f) => ({ setpoint: f.point_id, sensor: choice[f.point_id] })) : [];

  // one row is linked at once; several are shown first, then committed
  const link = (pairs: SetpointPair[], commit: boolean, what = "") => {
    setBusy(true);
    setErr(null);
    setSaid(null);
    api
      .linkSetpoints(pairs, commit)
      .then((m) => {
        if (m.problems.length) return setErr(m.problems.join("; "));
        if (!commit) return setPreview({ pairs, what, m });
        setSaid(`${plural(m.linked.length, "setpoint")} linked`);
        load();
        notifyChanged();
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const unlink = (setpoint: string) => {
    setBusy(true);
    setErr(null);
    setSaid(null);
    api
      .unlinkSetpoint(setpoint, true)
      .then((u) => {
        if (u.problems.length) return setErr(u.problems.join("; "));
        load();
        notifyChanged();
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const all = r !== null && r.findings.length > 0 && r.findings.every((f) => !choice[f.point_id] || ticked.has(f.point_id)) && ticked.size > 0;

  return (
    <Section
      id="setpoints"
      title="Setpoints and their sensors"
      line="setpoints that could be for more than one sensor"
      count={r ? `${plural(r.findings.length, "setpoint")} to link, ${r.linked.toLocaleString()} of ${r.checked.toLocaleString()} linked` : null}
      startOpen={startOpen}
      onOpen={() => r || load()}
    >
      <div className="row" style={{ marginBottom: 10 }}>
        <button disabled={busy} onClick={load}>
          {busy ? "Checking…" : r ? "Check again" : "Check"}
        </button>
        {r && !r.findings.length ? <span className="pill ok">none</span> : null}
        {r ? (
          <span className="muted">
            {r.checked.toLocaleString()} setpoints checked: {r.findings.length} to link, {r.linked} linked
          </span>
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}
      {said ? <div className="muted small">{said}</div> : null}
      {r && edit && (suggested.length || ticked.size) ? (
        <div className="row" style={{ marginBottom: 10 }}>
          {preview ? (
            <>
              <span>
                Links {plural(preview.m.linked.length, "setpoint")} to {preview.what}.
              </span>
              <button className="primary" disabled={busy} onClick={() => link(preview.pairs, true)}>
                Commit
              </button>
              <button onClick={() => setPreview(null)}>Cancel</button>
            </>
          ) : (
            <>
              {suggested.length ? (
                <button disabled={busy} data-tip="each to the sensor its row suggests; shows what it would do first" onClick={() => link(suggested, false, "the sensors suggested")}>
                  Link the {plural(suggested.length, "suggested setpoint")}
                </button>
              ) : null}
              {ticked.size ? (
                <button disabled={busy || !tickedPairs.length} data-tip="each ticked row to the sensor chosen on it; shows what it would do first" onClick={() => link(tickedPairs, false, "the sensors chosen")}>
                  Link {tickedPairs.length} ticked
                </button>
              ) : null}
            </>
          )}
        </div>
      ) : null}
      {r && r.findings.length ? (
        <table className="checks thin">
          <thead>
            <tr>
              {edit ? (
                <th>
                  <input
                    type="checkbox"
                    checked={all}
                    aria-label="tick every row with a sensor chosen"
                    onChange={(e) => setTicked(e.target.checked ? new Set(r.findings.filter((f) => choice[f.point_id]).map((f) => f.point_id)) : new Set())}
                  />
                </th>
              ) : null}
              <th>Setpoint</th>
              <th>Sensor it is for</th>
              {edit ? <th /> : null}
            </tr>
          </thead>
          <tbody>
            {r.findings.map((f) => (
              <tr key={f.point_id}>
                {edit ? (
                  <td>
                    <input
                      type="checkbox"
                      checked={ticked.has(f.point_id)}
                      disabled={!choice[f.point_id]}
                      aria-label={`tick ${f.point} of ${f.owner}`}
                      onChange={(e) => {
                        const next = new Set(ticked);
                        if (e.target.checked) next.add(f.point_id);
                        else next.delete(f.point_id);
                        setTicked(next);
                      }}
                    />
                  </td>
                ) : null}
                <td>
                  <b>{f.owner}</b> {f.point}
                  {building ? null : <div className="muted">{f.building}</div>}
                </td>
                <td>
                  {edit ? (
                    <select
                      className="small"
                      value={choice[f.point_id] ?? ""}
                      aria-label={`the sensor ${f.point} of ${f.owner} is for`}
                      onChange={(e) => {
                        setChoice({ ...choice, [f.point_id]: e.target.value });
                        if (!e.target.value) {
                          const next = new Set(ticked);
                          next.delete(f.point_id);
                          setTicked(next);
                        }
                      }}
                    >
                      <option value="">choose a sensor</option>
                      {f.candidates.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                          {f.suggest?.id === c.id ? " (suggested)" : ""}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <>
                      {f.candidates.map((c) => c.name).join(", ")}
                      {f.suggest ? <span className="muted"> · suggested: {f.suggest.name}</span> : null}
                    </>
                  )}
                </td>
                {edit ? (
                  <td>
                    <button
                      className="small"
                      disabled={busy || !choice[f.point_id]}
                      data-tip={choice[f.point_id] ? "link this setpoint to the sensor chosen" : "choose the sensor it is for first"}
                      onClick={() => link([{ setpoint: f.point_id, sensor: choice[f.point_id] }], true)}
                    >
                      Link
                    </button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {made && made.links.length ? (
        <>
          <h3>Linked</h3>
          <table className="checks thin">
            <thead>
              <tr>
                <th>Setpoint</th>
                <th>Sensor it is for</th>
                {edit ? <th /> : null}
              </tr>
            </thead>
            <tbody>
              {made.links.map((k) => (
                <tr key={k.setpoint_id}>
                  <td>
                    <b>{k.owner}</b> {k.setpoint}
                    {building ? null : <div className="muted">{k.building}</div>}
                  </td>
                  <td>
                    {k.sensor_owner && k.sensor_owner !== k.owner ? <b>{k.sensor_owner} </b> : null}
                    {k.sensor}
                  </td>
                  {edit ? (
                    <td>
                      <button className="small" disabled={busy} data-tip="take the link away; both points stay" onClick={() => unlink(k.setpoint_id)}>
                        Unlink
                      </button>
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
    </Section>
  );
}
