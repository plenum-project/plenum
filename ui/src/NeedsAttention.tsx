import { useEffect, useMemo, useState } from "react";
import { api, notifyChanged, type AttentionGroup, type AttentionKind, type AttentionLine, type AttentionResult, type ClassOption, type SetpointPair } from "./api";
import ClassPicker from "./ClassPicker";
import UnitPicker from "./UnitPicker";

// Needs attention: the list on the Point check page (0.46.1; above Data
// integration's Points table from 0.45.3 to 0.46.0). One list of
// plain sentences for the building chosen at the top of the page, the way
// Data quality's Clean tab lists what it found: each line says what is wrong
// and asks the fix, with the suggestion already chosen, and the fix is one
// click. The last thing done has an Undo.
//
//   Wrong type            a point whose type says less than its name does, or
//                         something else (too_general, 0.42.0)
//   Setpoint not matched  a setpoint a reader cannot pair with its sensor on
//                         its own (setpoints_to_link, 0.44.0). The page says
//                         match and unmatch; the ops say link.
//   No unit               a number point with no unit that nobody said has
//                         none and whose class is not a count
//
// Alike lines are one line ("and 107 more like it"), fixed together or opened.
// The whole list is one request (/api/points/attention), read again after
// each change. Matched and Left as it is list what was answered, to take back.

export type Attention = "all" | AttentionKind | "matched" | "left";

// what a link asks for: ?attention=type|setpoint|unit|matched|left; the
// names of 0.45.3 still work
export function attentionFrom(v: string | null): Attention | null {
  if (v === "class") return "type";
  if (v === "setpoints") return "setpoint";
  return v === "all" || v === "type" || v === "setpoint" || v === "unit" || v === "matched" || v === "left" ? v : null;
}

const VIEWS: [Attention, string, string][] = [
  ["all", "All", "everything that needs attention"],
  ["type", "Wrong type", "points whose type may not be what their name says"],
  ["setpoint", "Setpoint not matched", "setpoints not matched to the sensor they are for"],
  ["unit", "No unit", "number points with no unit"],
];

type Problems = { problems: string[] };
type Done = { said: string; undo?: () => Promise<Problems> };

const n = (k: number, one: string, many = one + "s") => `${k.toLocaleString()} ${k === 1 ? one : many}`;
const held = (lines: AttentionLine[]) => lines.some((l) => l.store === "flowing");
const HOLD = "Its data waits until the building's points are published again (Publish).";

// a class and every renamed point put back as they were
async function classBack(lines: AttentionLine[]): Promise<Problems> {
  const r = await api.setPoints(
    lines.map((l) => l.point_id),
    { brick_class: lines[0].curie },
  );
  if (r.problems.length) return r;
  for (const l of lines) await api.edit({ action: "rename", target: l.point_id, name: l.point, commit: true });
  return { problems: [] };
}

// `page`: the list is the whole page (Point check), so it fills it and the
// page's own heading names it
export default function NeedsAttention({ building, edit, open, page = false }: { building: string; edit: boolean; open: Attention | null; page?: boolean }) {
  const [r, setR] = useState<AttentionResult | null>(null);
  const [view, setView] = useState<Attention>(open ?? "all");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<Done | null>(null);
  const [opened, setOpened] = useState<Set<string>>(new Set()); // groups shown line by line
  const [picking, setPicking] = useState<string | null>(null); // the line or group whose picker is open
  const [pickedClass, setPickedClass] = useState<ClassOption | null>(null);
  const [units, setUnits] = useState<Record<string, string>>({}); // the unit chosen on a line or group
  const [sensor, setSensor] = useState<Record<string, string>>({}); // setpoint -> the sensor chosen
  const [ticked, setTicked] = useState<Set<string>>(new Set());

  const load = () => {
    setBusy(true);
    setErr(null);
    api
      .needsAttention(building || undefined)
      .then((got) => {
        setR(got);
        if (got.problems.length) setErr(got.problems.join("; "));
        setTicked(new Set());
        setPicking(null);
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  useEffect(() => {
    setR(null);
    setDone(null);
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [building]);
  useEffect(() => {
    if (open) {
      setView(open);
      document.getElementById("needs-attention")?.scrollIntoView({ block: "nearest" });
    }
  }, [open]);

  const groups = useMemo(() => (r ? r.groups.filter((g) => view === "all" || g.kind === view) : []), [r, view]);
  const setpointLines = useMemo(() => (r ? r.groups.filter((g) => g.kind === "setpoint").flatMap((g) => g.lines) : []), [r]);
  const chosenSensor = (l: AttentionLine) => sensor[l.point_id] ?? l.suggest?.id ?? "";

  // every change: done, then the list read again; its Undo stays until the next
  async function act(job: () => Promise<Problems>, said: string, undo?: () => Promise<Problems>) {
    setBusy(true);
    setErr(null);
    try {
      const got = await job();
      if (got.problems.length) {
        setErr(got.problems.join("; "));
        setBusy(false);
        return;
      }
      setDone({ said, undo });
      notifyChanged();
    } catch (e) {
      setErr((e as Error).message);
    }
    load();
  }
  async function undoLast() {
    if (!done?.undo) return;
    const undo = done.undo;
    await act(undo, "Undone.");
  }

  // --- the fixes, for one line or a whole group -------------------------------
  const ids = (lines: AttentionLine[]) => lines.map((l) => l.point_id);
  const who = (lines: AttentionLine[]) => (lines.length === 1 ? `${lines[0].point} on ${lines[0].owner}` : n(lines.length, "point"));

  function putOnPart(lines: AttentionLine[], curie: string, label: string) {
    let made: string[] = [];
    void act(
      async () => {
        const m = await api.movePoints(
          lines.map((l) => ({ point: l.point_id, new_part: { name: `${l.owner} ${label}`, brick_class: curie } })),
          true,
        );
        made = m.parts_made.map((p) => p.id);
        return m;
      },
      `${who(lines)} ${lines.length === 1 ? "is" : "are"} now on ${lines.length === 1 ? `${lines[0].owner} ${label}` : `a ${label} of each`}. Each point keeps its id, binding and history.`,
      async () => {
        const back = await api.movePoints(
          lines.map((l) => ({ point: l.point_id, to: l.owner_id })),
          true,
        );
        if (back.problems.length) return back;
        for (const id of made) await api.edit({ action: "remove", target: id, commit: true });
        return { problems: [] };
      },
    );
  }
  function setClass(lines: AttentionLine[], c: ClassOption) {
    void act(
      () => api.setPoints(ids(lines), { brick_class: c.curie }),
      `${who(lines)} ${lines.length === 1 ? "is" : "are"} now ${c.label}.`,
      () => classBack(lines),
    );
  }
  function leave(lines: AttentionLine[]) {
    void act(
      () => api.leaveAsIs(ids(lines), true),
      `${who(lines)} ${lines.length === 1 ? "is" : "are"} left as ${lines.length === 1 ? "it is" : "they are"}. Left as it is lists ${lines.length === 1 ? "it" : "them"}.`,
      () => api.leaveAsIs(ids(lines), false),
    );
  }
  function match(pairs: SetpointPair[], said: string) {
    void act(
      () => api.linkSetpoints(pairs, true),
      said,
      () => api.unlinkSetpoints(pairs.map((p) => p.setpoint)),
    );
  }
  function setUnit(lines: AttentionLine[], unit: string) {
    void act(
      () => api.setPoints(ids(lines), { unit }),
      `${who(lines)} ${lines.length === 1 ? "is" : "are"} now in ${unit}.` + (held(lines) ? " " + HOLD : ""),
      () => api.setPoints(ids(lines), { unit: "" }),
    );
  }
  function hasNone(lines: AttentionLine[]) {
    void act(
      () => api.setPoints(ids(lines), { no_unit: true }),
      `${who(lines)} ${lines.length === 1 ? "has" : "have"} no unit, and ${lines.length === 1 ? "is" : "are"} not asked again. Nothing is sent to the store for this.`,
      () => api.setPoints(ids(lines), { no_unit: false }),
    );
  }

  // --- what a line offers -----------------------------------------------------
  function picker(key: string, lines: AttentionLine[]) {
    const l = lines[0];
    if (picking !== key) return null;
    if (l.kind === "type") {
      const valve = l.finding === "valve on its equipment";
      return (
        <div className="row na-pick">
          <ClassPicker
            kind={valve ? "Equipment" : "Point"}
            under={valve ? "brick:Valve" : undefined}
            value={pickedClass}
            onChange={setPickedClass}
            placeholder={valve ? "the kind of valve it is on" : "the type it really is"}
            autoFocus
          />
          <button
            className="small primary"
            disabled={busy || !pickedClass}
            onClick={() => pickedClass && (valve ? putOnPart(lines, pickedClass.curie, pickedClass.label) : setClass(lines, pickedClass))}
          >
            Change
          </button>
          <button className="small" onClick={() => setPicking(null)}>
            Cancel
          </button>
        </div>
      );
    }
    if (l.kind === "setpoint") {
      return (
        <div className="row na-pick">
          <select className="small" value={chosenSensor(l)} aria-label={`the sensor ${l.point} on ${l.owner} is for`} onChange={(e) => setSensor({ ...sensor, [l.point_id]: e.target.value })}>
            <option value="">choose a sensor</option>
            {l.candidates.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {l.suggest?.id === c.id ? " (suggested)" : ""}
              </option>
            ))}
          </select>
          <button
            className="small primary"
            disabled={busy || !chosenSensor(l)}
            onClick={() => {
              const s = chosenSensor(l);
              const name = l.candidates.find((c) => c.id === s)?.name ?? "the sensor";
              match([{ setpoint: l.point_id, sensor: s }], `${l.point} on ${l.owner} is matched to ${name}.`);
            }}
          >
            Match
          </button>
          <button className="small" onClick={() => setPicking(null)}>
            Cancel
          </button>
        </div>
      );
    }
    return null;
  }

  function actions(key: string, lines: AttentionLine[]) {
    if (!edit) return null;
    const l = lines[0];
    const many = lines.length > 1;
    const like = many ? ` all ${lines.length} like this` : "";
    const pick = (
      <button
        className="small"
        disabled={busy}
        onClick={() => {
          setPickedClass(null);
          setPicking(picking === key ? null : key);
        }}
      >
        {l.suggest ? "Pick another" : "Pick one"}
      </button>
    );
    if (l.kind === "type") {
      const s = l.suggest;
      return (
        <div className="row na-acts">
          {s?.curie ? (
            <button className="small primary" disabled={busy} data-tip="make the part if it is not there and put the point on it; it keeps its id, binding and history" onClick={() => putOnPart(lines, s.curie!, s.label!)}>
              {many ? `Change${like}` : "Change"}
            </button>
          ) : null}
          {many ? null : pick}
          <button className="small" disabled={busy} data-tip="it is right as it is: not listed again (Left as it is takes it back)" onClick={() => leave(lines)}>
            {many ? `Leave${like}` : "Leave it"}
          </button>
        </div>
      );
    }
    if (l.kind === "setpoint") {
      const pairs = lines.filter((x) => x.suggest?.id).map((x) => ({ setpoint: x.point_id, sensor: x.suggest!.id! }));
      return (
        <div className="row na-acts">
          {pairs.length ? (
            <button
              className="small primary"
              disabled={busy}
              onClick={() => match(pairs, many ? `${n(pairs.length, "setpoint")} matched to the sensor suggested for each.` : `${l.point} on ${l.owner} is matched to ${l.suggest!.name}.`)}
            >
              {many ? `Match${like}` : "Match"}
            </button>
          ) : null}
          {many ? null : pick}
        </div>
      );
    }
    const unit = units[key] ?? l.suggest?.unit ?? "";
    return (
      <div className="row na-acts">
        <span data-tip="a label: it converts nothing" onFocusCapture={() => setPicking(key)}>
          <UnitPicker value={unit} placeholder="a unit" onChange={(u) => setUnits({ ...units, [key]: u })} />
        </span>
        <button className="small primary" disabled={busy || !unit} onClick={() => setUnit(lines, unit)}>
          {many ? `Set${like}` : "Set"}
        </button>
        <button className="small" disabled={busy} data-tip="a count or a request: it rightly has no unit, and is not asked again" onClick={() => hasNone(lines)}>
          {many ? `They have none` : "It has none"}
        </button>
      </div>
    );
  }

  function tick(l: AttentionLine) {
    if (!edit || l.kind !== "setpoint") return null;
    return (
      <input
        type="checkbox"
        className="na-tick"
        checked={ticked.has(l.point_id)}
        disabled={!chosenSensor(l)}
        aria-label={`tick ${l.point} on ${l.owner}`}
        onChange={(e) => {
          const next = new Set(ticked);
          if (e.target.checked) next.add(l.point_id);
          else next.delete(l.point_id);
          setTicked(next);
        }}
      />
    );
  }

  function sentence(l: AttentionLine, ask = true) {
    return (
      <>
        {l.text} {ask ? <b>{l.ask}</b> : null}
        {ask && l.kind === "unit" && l.suggest?.why ? <span className="muted"> ({l.suggest.why})</span> : null}
        {building ? null : <span className="muted"> · {l.building}</span>}
      </>
    );
  }

  function group(g: AttentionGroup) {
    const first = g.lines[0];
    const many = g.lines.length > 1;
    const isOpen = opened.has(g.key);
    const toggle = () => {
      const next = new Set(opened);
      if (isOpen) next.delete(g.key);
      else next.add(g.key);
      setOpened(next);
    };
    return (
      <div className="na-line" key={g.key}>
        <div className="na-text">
          {many ? null : tick(first)}
          <span>{sentence(first)}</span>
        </div>
        {many ? (
          <div className="muted small">
            {n(g.lines.length - 1, "more like it", "more like it")}:{" "}
            {g.lines
              .slice(1, 6)
              .map((l) => l.owner)
              .join(", ")}
            {g.lines.length > 6 ? ", …" : ""}{" "}
            <a
              href="#"
              onClick={(e) => {
                e.preventDefault();
                toggle();
              }}
            >
              {isOpen ? "Hide them" : "Show them"}
            </a>
          </div>
        ) : null}
        {first.kind === "unit" && held(g.lines) ? <div className="muted small">{many ? "Setting a unit holds their data until the building's points are published again." : "Setting a unit holds its data until the building's points are published again."}</div> : null}
        {actions(g.key, g.lines)}
        {many ? null : picker(g.key, g.lines)}
        {many && isOpen
          ? g.lines.map((l) => (
              <div className="na-line sub" key={l.point_id}>
                <div className="na-text">
                  {tick(l)}
                  <span>{sentence(l, false)}</span>
                </div>
                {actions(l.point_id, [l])}
                {picker(l.point_id, [l])}
              </div>
            ))
          : null}
      </div>
    );
  }

  const suggested = setpointLines.filter((l) => l.suggest?.id).map((l) => ({ setpoint: l.point_id, sensor: l.suggest!.id! }));
  const tickedPairs = setpointLines.filter((l) => ticked.has(l.point_id) && chosenSensor(l)).map((l) => ({ setpoint: l.point_id, sensor: chosenSensor(l) }));
  const total = r ? r.counts.type + r.counts.setpoint + r.counts.unit : 0;
  const where = building ? "in this building" : "in any building";

  return (
    <div className={"needs-attention" + (page ? " whole" : "")} id="needs-attention">
      <div className="row na-head">
        {page ? null : <span className="na-title">Needs attention</span>}
        <div className="row" role="group" aria-label="what to show">
          {VIEWS.map(([k, w, tip]) => (
            <button key={k} className={"q-chip" + (view === k ? " on" : "")} aria-pressed={view === k} data-tip={tip} onClick={() => setView(k)}>
              {w}
              {r ? ` ${(k === "all" ? total : r.counts[k as AttentionKind]).toLocaleString()}` : ""}
            </button>
          ))}
        </div>
        <span className="spacer" />
        {r ? (
          <>
            <button className={"q-chip" + (view === "matched" ? " on" : "")} aria-pressed={view === "matched"} data-tip="the setpoints matched to a sensor, with Unmatch" onClick={() => setView("matched")}>
              Matched {r.matched.length.toLocaleString()}
            </button>
            <button className={"q-chip" + (view === "left" ? " on" : "")} aria-pressed={view === "left"} data-tip="what you said is right as it is, or has no unit, with Ask again" onClick={() => setView("left")}>
              Left as it is {r.left.length.toLocaleString()}
            </button>
          </>
        ) : null}
        <button className="small" disabled={busy} onClick={load}>
          {busy ? "Checking…" : "Check again"}
        </button>
      </div>
      {done ? (
        <div className="q-filled" role="status">
          <span>{done.said}</span>
          {done.undo && edit ? (
            <button className="small" disabled={busy} onClick={() => void undoLast()}>
              Undo
            </button>
          ) : null}
          <button className="small" disabled={busy} onClick={() => setDone(null)} aria-label="dismiss">
            ×
          </button>
        </div>
      ) : null}
      {err ? <div className="err">{err}</div> : null}
      {edit && r && (view === "all" || view === "setpoint") && setpointLines.length ? (
        <div className="row na-bulk">
          {suggested.length ? (
            <button className="small" disabled={busy} data-tip="each setpoint to the sensor suggested on its line; Undo takes them all back" onClick={() => match(suggested, `${n(suggested.length, "setpoint")} matched to the sensor suggested for each.`)}>
              Match every suggested one ({suggested.length.toLocaleString()})
            </button>
          ) : null}
          {ticked.size ? (
            <button className="small" disabled={busy || !tickedPairs.length} onClick={() => match(tickedPairs, `${n(tickedPairs.length, "setpoint")} matched.`)}>
              Match {tickedPairs.length} ticked
            </button>
          ) : (
            <span className="muted small">or tick several setpoints and match them together</span>
          )}
        </div>
      ) : null}
      <div className={"na-list" + (picking ? " picking" : "")}>
        {!r ? (
          <div className="muted small">{busy ? "Checking…" : ""}</div>
        ) : view === "matched" ? (
          r.matched.length ? (
            r.matched.map((k) => (
              <div className="na-line" key={k.setpoint_id}>
                <div className="na-text">
                  <span>
                    {k.setpoint} on {k.owner} is matched to {k.sensor_owner && k.sensor_owner !== k.owner ? `${k.sensor_owner}: ` : ""}
                    {k.sensor}.{building ? null : <span className="muted"> · {k.building}</span>}
                  </span>
                </div>
                {edit ? (
                  <div className="row na-acts">
                    <button
                      className="small"
                      disabled={busy}
                      data-tip="take the match away; both points stay"
                      onClick={() =>
                        void act(
                          () => api.unlinkSetpoint(k.setpoint_id, true),
                          `${k.setpoint} on ${k.owner} is no longer matched to a sensor.`,
                          () => api.linkSetpoints([{ setpoint: k.setpoint_id, sensor: k.sensor_id }], true),
                        )
                      }
                    >
                      Unmatch
                    </button>
                  </div>
                ) : null}
              </div>
            ))
          ) : (
            <div className="muted small">No setpoint is matched to a sensor {where} yet.</div>
          )
        ) : view === "left" ? (
          r.left.length ? (
            r.left.map((x) => (
              <div className="na-line" key={x.kind + x.point_id}>
                <div className="na-text">
                  <span>
                    {x.kind === "type" ? `You left the type of ${x.point} on ${x.owner} as it is.` : `You said ${x.point} on ${x.owner} has no unit.`}
                    {building ? null : <span className="muted"> · {x.building}</span>}
                  </span>
                </div>
                {edit ? (
                  <div className="row na-acts">
                    <button
                      className="small"
                      disabled={busy}
                      data-tip="list it again under Needs attention"
                      onClick={() =>
                        void (x.kind === "type"
                          ? act(
                              () => api.leaveAsIs([x.point_id], false),
                              `${x.point} on ${x.owner} is checked again.`,
                              () => api.leaveAsIs([x.point_id], true),
                            )
                          : act(
                              () => api.setPoints([x.point_id], { no_unit: false }),
                              `${x.point} on ${x.owner} is asked for a unit again.`,
                              () => api.setPoints([x.point_id], { no_unit: true }),
                            ))
                      }
                    >
                      Ask again
                    </button>
                  </div>
                ) : null}
              </div>
            ))
          ) : (
            <div className="muted small">Nothing was left as it is {where}.</div>
          )
        ) : groups.length ? (
          groups.map(group)
        ) : (
          <div className="muted small">{total ? "Nothing of this kind needs attention." : `Nothing needs attention ${where}.`}</div>
        )}
        {r && r.not_asked && (view === "all" || view === "unit") ? (
          <div className="muted small na-note">
            {n(r.not_asked, "count is", "counts are")} not asked for a unit: {r.not_asked === 1 ? "its type has" : "their types have"} none by nature.
          </div>
        ) : null}
      </div>
    </div>
  );
}
