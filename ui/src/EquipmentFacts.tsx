import { Fragment, useEffect, useState } from "react";
import { api, type AttributeDef, type EditResult, type EquipmentFact, type SiteFact } from "./api";
import FactValue, { isWebAddress } from "./FactValue";

// The facts on an equipment (0.17.9, decisions 2026-11-20): its maker, model,
// serial number, asset tag, when it was installed, and how it is controlled.
// The keys are REC's for an asset; "Control" is Plenum's own, so an equipment
// with no controller (a mechanical valve) says so and is not mistaken for one
// whose points are not connected yet. A fact a table of equipment brought in
// shows whose it is; what is typed here is the operator's word and wins.
// Shown on an equipment in Mechanical; the facts are published with it.
//
// Design facts (0.45.0): "Add a fact" defines a fact of the site's own (design
// airflow, cooling capacity, motor power) for this class of equipment or for
// every equipment, and it becomes a field on each of them. "Facts this site
// defined" lists them all, by class, to remove one made by mistake. Plenum
// ships no list of design facts: each site defines its own.
export default function EquipmentFacts({
  id,
  curie,
  label,
  attributes,
  canEdit,
  busy,
  run,
}: {
  id: string;
  curie: string;
  label: string; // the class in words: "Chiller"
  attributes: Record<string, EquipmentFact> | undefined;
  canEdit: boolean;
  busy: boolean;
  run: (fn: () => Promise<EditResult>) => Promise<void> | void;
}) {
  const [defs, setDefs] = useState<AttributeDef[]>([]);
  const [again, setAgain] = useState(0); // read the definitions again after one was added or removed
  const [adding, setAdding] = useState(false);
  const [listing, setListing] = useState(false);
  useEffect(() => {
    let live = true;
    api
      .attributeDefs(curie)
      .then((r) => live && setDefs(r.defs))
      .catch(() => live && setDefs([]));
    return () => {
      live = false;
    };
  }, [curie, again]);
  const have = attributes ?? {};
  const known = new Set(defs.map((d) => d.key));
  const others = Object.keys(have)
    .filter((k) => !known.has(k))
    .sort();
  if (defs.length === 0 && others.length === 0 && !canEdit) return null;
  const changed = async (fn: () => Promise<EditResult>) => {
    await run(fn);
    setAgain((n) => n + 1);
  };
  return (
    <>
      <h3>Facts</h3>
      <table className="facts">
        <tbody>
          {defs.map((d, i) => (
            <Fragment key={`${id}:${d.key}`}>
              {d.grp === "design" && defs[i - 1]?.grp !== "design" ? (
                <tr>
                  <td colSpan={2} className="muted small" data-tip="how this type of equipment was meant to run. Named the same at every site; leave empty what is not known">
                    Design
                  </td>
                </tr>
              ) : null}
              <Fact id={id} def={d} fact={have[d.key]} canEdit={canEdit} busy={busy} run={run} />
            </Fragment>
          ))}
          {others.map((k) => (
            <tr key={k}>
              <td>{k}</td>
              <td>
                <FactValue value={have[k].value} unit={have[k].unit} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {canEdit ? (
        <div className="row" style={{ gap: 8, marginTop: 4 }}>
          {!adding ? (
            <button className="small" disabled={busy} data-tip="a fact of your own, such as a design airflow or a capacity: it becomes a field on every equipment of the class" onClick={() => setAdding(true)}>
              Add a fact…
            </button>
          ) : null}
          <button className="small" onClick={() => setListing(!listing)} data-tip="every fact this site defined, by class, to review or remove one">
            {listing ? "Hide the facts this site defined" : "Facts this site defined…"}
          </button>
        </div>
      ) : null}
      {adding ? (
        <AddFact
          curie={curie}
          label={label}
          busy={busy}
          onCancel={() => setAdding(false)}
          onSave={async (body) => {
            await changed(() => api.edit({ action: "define_attribute", ...body, commit: true }));
            setAdding(false);
          }}
        />
      ) : null}
      {listing ? <SiteFacts again={again} busy={busy} onRemove={(key) => changed(() => api.edit({ action: "remove_attribute_def", key, commit: true }))} /> : null}
    </>
  );
}

// a fact of the site's own, for this class or every equipment: its name, a
// number or text, and the unit it is in
function AddFact({
  curie,
  label,
  busy,
  onCancel,
  onSave,
}: {
  curie: string;
  label: string;
  busy: boolean;
  onCancel: () => void;
  onSave: (body: { key: string; label: string; datatype: string; unit: string | null; applies_to: string[] }) => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [datatype, setDatatype] = useState("number");
  const [unit, setUnit] = useState("");
  const [scope, setScope] = useState<"class" | "all">(curie === "brick:Equipment" ? "all" : "class");
  const key = name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return (
    <form
      className="note-inline"
      onSubmit={(e) => {
        e.preventDefault();
        if (key)
          void onSave({
            key,
            label: name.trim(),
            datatype,
            unit: datatype === "number" || datatype === "integer" ? unit.trim() || null : null,
            applies_to: [scope === "class" ? curie : "brick:Equipment"],
          });
      }}
    >
      <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
        <input autoFocus value={name} placeholder="name: Design airflow" aria-label="name of the fact" onChange={(e) => setName(e.target.value)} />
        <select value={datatype} aria-label="kind of value" onChange={(e) => setDatatype(e.target.value)}>
          <option value="number">number</option>
          <option value="integer">whole number</option>
          <option value="text">text</option>
          <option value="boolean">yes or no</option>
        </select>
        {datatype === "number" || datatype === "integer" ? (
          <input value={unit} placeholder="unit (optional): cfm" aria-label="unit" style={{ width: 130 }} onChange={(e) => setUnit(e.target.value)} />
        ) : null}
      </div>
      <div className="row" style={{ gap: 12, marginTop: 4 }}>
        <span className="muted small">applies to</span>
        {curie !== "brick:Equipment" ? (
          <label>
            <input type="radio" checked={scope === "class"} onChange={() => setScope("class")} /> every {label}
          </label>
        ) : null}
        <label>
          <input type="radio" checked={scope === "all"} onChange={() => setScope("all")} /> every equipment
        </label>
      </div>
      <div className="row" style={{ gap: 6, marginTop: 4 }}>
        <button className="small primary" disabled={busy || !key}>
          Add
        </button>
        <button className="small" type="button" onClick={onCancel}>
          Cancel
        </button>
        {key ? <span className="muted small" data-tip="the name it is stored and published under">key {key}</span> : null}
      </div>
    </form>
  );
}

// every fact the site defined, by class, with a way to remove one made by mistake
function SiteFacts({ again, busy, onRemove }: { again: number; busy: boolean; onRemove: (key: string) => Promise<void> }) {
  const [facts, setFacts] = useState<SiteFact[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  useEffect(() => {
    api
      .siteFacts()
      .then((r) => setFacts(r.facts))
      .catch((e) => setErr((e as Error).message));
  }, [again]);
  if (err) return <div className="err">{err}</div>;
  if (!facts) return null;
  if (!facts.length) return <div className="muted small">This site has defined no facts of its own yet.</div>;
  return (
    <table className="facts" style={{ marginTop: 6 }}>
      <thead>
        <tr>
          <th>Fact</th>
          <th>Applies to</th>
          <th>Kind</th>
          <th data-tip="how many things have a value for it">Values</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {facts.map((f) => (
          <tr key={f.key}>
            <td data-tip={"key " + f.key}>{f.label}</td>
            <td>{f.applies_to.map((c) => c.label).join(", ")}</td>
            <td className="muted">
              {f.datatype}
              {f.unit ? `, ${f.unit}` : ""}
            </td>
            <td>{f.values}</td>
            <td>
              {asking === f.key ? (
                <span className="row" style={{ gap: 4 }}>
                  <span className="muted small">{f.values ? `its ${f.values} value${f.values === 1 ? " is" : "s are"} kept, under the other facts` : "no values"}</span>
                  <button className="small" disabled={busy} onClick={() => void onRemove(f.key).then(() => setAsking(null))}>
                    Remove
                  </button>
                  <button className="small" onClick={() => setAsking(null)}>
                    Keep
                  </button>
                </span>
              ) : (
                <button className="small" disabled={busy} data-tip="a fact defined by mistake: it stops being a field" onClick={() => setAsking(f.key)}>
                  Remove…
                </button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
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
        // a value recorded in another unit of the same kind (kW for tons) stays in it
        unit: clears ? undefined : (fact?.unit ?? undefined),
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
          ) : !canEdit ? (
            <span>
              <FactValue value={fact?.value ?? "—"} />
            </span>
          ) : (
            <input
              value={text}
              disabled={!canEdit}
              aria-label={def.label}
              inputMode={def.datatype === "number" || def.datatype === "integer" ? "decimal" : undefined}
              style={def.grp === "design" ? { width: 110 } : undefined}
              onChange={(e) => setText(e.target.value)}
            />
          )}
          {fact?.unit || def.unit ? (
            <span className="muted" data-tip={fact?.unit && def.unit && fact.unit !== def.unit ? `recorded in ${fact.unit}; the field's own unit is ${def.unit}` : undefined}>
              {fact?.unit || def.unit}
            </span>
          ) : null}
          {isWebAddress(value) && !changed ? (
            <a href={value.trim()} target="_blank" rel="noopener noreferrer" className="small" data-tip={value}>
              open
            </a>
          ) : null}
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
