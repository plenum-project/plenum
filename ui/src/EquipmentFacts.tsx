import { useEffect, useState } from "react";
import { api, type AttributeDef, type EditResult, type EquipmentFact } from "./api";

// The facts on an equipment (0.17.9, decisions 2026-11-20): its maker, model,
// serial number, asset tag, when it was installed, and how it is controlled.
// The keys are REC's for an asset; "Control" is Plenum's own, so an equipment
// with no controller (a mechanical valve) says so and is not mistaken for one
// whose points are not connected yet. A fact a table of equipment brought in
// shows whose it is; what is typed here is the operator's word and wins.
// Shown on an equipment in Mechanical; the facts are published with it.
export default function EquipmentFacts({
  id,
  curie,
  attributes,
  canEdit,
  busy,
  run,
}: {
  id: string;
  curie: string;
  attributes: Record<string, EquipmentFact> | undefined;
  canEdit: boolean;
  busy: boolean;
  run: (fn: () => Promise<EditResult>) => Promise<void> | void;
}) {
  const [defs, setDefs] = useState<AttributeDef[]>([]);
  useEffect(() => {
    let live = true;
    api
      .attributeDefs(curie)
      .then((r) => live && setDefs(r.defs))
      .catch(() => live && setDefs([]));
    return () => {
      live = false;
    };
  }, [curie]);
  const have = attributes ?? {};
  const known = new Set(defs.map((d) => d.key));
  const others = Object.keys(have)
    .filter((k) => !known.has(k))
    .sort();
  if (defs.length === 0 && others.length === 0) return null;
  return (
    <>
      <h3>Facts</h3>
      <table className="facts">
        <tbody>
          {defs.map((d) => (
            <Fact key={`${id}:${d.key}`} id={id} def={d} fact={have[d.key]} canEdit={canEdit} busy={busy} run={run} />
          ))}
          {others.map((k) => (
            <tr key={k}>
              <td>{k}</td>
              <td>
                {String(have[k].value)}
                {have[k].unit ? ` ${have[k].unit}` : ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function Fact({
  id,
  def,
  fact,
  canEdit,
  busy,
  run,
}: {
  id: string;
  def: AttributeDef;
  fact: EquipmentFact | undefined;
  canEdit: boolean;
  busy: boolean;
  run: (fn: () => Promise<EditResult>) => Promise<void> | void;
}) {
  const value = fact ? String(fact.value) : "";
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [id, value]);
  const changed = text.trim() !== value;
  // an empty field takes the operator's own value off; a source's value is not theirs to clear
  const clears = text.trim() === "";
  const can = changed && !(clears && fact?.source !== "operator");
  const save = () =>
    run(() =>
      api.edit({
        action: clears ? "clear_attribute" : "set_attribute",
        target: id,
        key: def.key,
        value: clears ? null : text.trim(),
        commit: true,
      }),
    );
  const from = fact && fact.source !== "operator" ? fact.source : null;
  return (
    <tr className={fact ? "" : "empty"}>
      <td>{def.label}</td>
      <td>
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            if (can) void save();
          }}
        >
          {def.choices ? (
            <select
              value={text}
              disabled={!canEdit}
              aria-label={def.label}
              data-tip={
                def.key === "control_type"
                  ? "how it is controlled. None (mechanical) is a device with no controller, which is why it has no points"
                  : undefined
              }
              onChange={(e) => setText(e.target.value)}
            >
              <option value="">—</option>
              {def.choices.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          ) : (
            <input
              value={text}
              disabled={!canEdit}
              aria-label={def.label}
              inputMode={def.datatype === "number" || def.datatype === "integer" ? "decimal" : undefined}
              onChange={(e) => setText(e.target.value)}
            />
          )}
          {def.unit ? <span className="muted">{def.unit}</span> : null}
          {from ? (
            <span className="muted small" data-tip="where this value came from; type over it to record your own">
              from {from}
            </span>
          ) : null}
          {canEdit && changed ? (
            <button className="small" disabled={busy || !can}>
              Save
            </button>
          ) : null}
        </form>
      </td>
    </tr>
  );
}
