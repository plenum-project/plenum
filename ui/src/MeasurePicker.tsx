import { useEffect, useMemo, useState } from "react";
import { api, type ClassOption, type CustomItem, type EditResult, type MechanicalResult, type Meter, type Node } from "./api";
import ClassPicker from "./ClassPicker";
import { ClassIcon } from "./icons";
import { Loading } from "./States";

// What a meter measures, chosen in Utilities (0.11.8). Four kinds of
// thing, each picked from what is there — never typed by name or code:
//
// - Equipment        what Mechanical built, in one building
// - Space            a building, one of its floors, or a room on that floor
// - Loop or system   Brick lets a meter measure a Collection: a makeup water
//                    meter measures the loop, not an inlet invented for it
// - Custom           what only a meter knows — an MRI, a transformer, a
//                    panel — made here, kept out of Mechanical
type Kind = "equipment" | "space" | "loop" | "custom";
const KINDS: [Kind, string][] = [
  ["equipment", "Equipment"],
  ["space", "Space"],
  ["loop", "Loop or system"],
  ["custom", "Custom"],
];
const EQUIPMENT: ClassOption = { curie: "brick:Equipment", label: "Equipment", parent: null };
const SHOWN = 60; // of a filtered list; the filter narrows the rest

export default function MeasurePicker({
  meter,
  buildings,
  scope,
  custom,
  busy,
  link,
  run,
}: {
  meter: Meter;
  buildings: { id: string; name: string }[];
  scope: string; // the building the page is showing, "" for all
  custom: CustomItem[];
  busy: boolean;
  link: (object: string, name: string) => void; // this meter measures it
  run: (fn: () => Promise<EditResult>, then?: (r: EditResult) => void) => Promise<void> | void;
}) {
  const [kind, setKind] = useState<Kind | null>(null);
  const [at, setAt] = useState(""); // the building being picked from
  const [mech, setMech] = useState<MechanicalResult | null>(null);
  const [floors, setFloors] = useState<Node[] | null>(null);
  const [floor, setFloor] = useState("");
  const [room, setRoom] = useState("");
  const [find, setFind] = useState("");
  const [make, setMake] = useState<{ name: string; cls: ClassOption | null; at: string } | null>(null);
  const [newType, setNewType] = useState<{ label: string; parent: ClassOption | null } | null>(null);

  // a different meter starts over, in that meter's own building
  useEffect(() => {
    setKind(null);
    setAt(meter.building?.id ?? scope ?? "");
    setFind("");
    setMake(null);
    setNewType(null);
  }, [meter.id, meter.building?.id, scope]);
  useEffect(() => {
    setFloor("");
    setRoom("");
    setFind("");
    setMech(null);
    setFloors(null);
    if (!at || !kind || kind === "custom") return;
    let live = true;
    if (kind === "space")
      api
        .tree(at, 2, false, false)
        .then((r) => live && setFloors((r.roots[0]?.children ?? []).filter((n) => n.kind === "location")))
        .catch(() => live && setFloors([]));
    else
      api
        .mechanicalList(at)
        .then((r) => live && setMech(r))
        .catch(() => live && setMech(null));
    return () => {
      live = false;
    };
  }, [at, kind]);

  const has = useMemo(() => new Set(meter.meters.map((t) => t.id)), [meter]);
  const words = find.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const match = (...text: (string | null | undefined)[]) => {
    const hay = text.filter(Boolean).join(" ").toLowerCase();
    return words.every((w) => hay.includes(w));
  };
  const building = (
    <label className="field">
      <span>Building</span>
      <select value={at} onChange={(e) => setAt(e.target.value)} aria-label="building">
        <option value="">Choose a building…</option>
        {buildings.map((b) => (
          <option key={b.id} value={b.id}>
            {b.name}
          </option>
        ))}
      </select>
    </label>
  );
  const filter = (placeholder: string) => (
    <label className="field">
      <span>Find</span>
      <input value={find} placeholder={placeholder} aria-label="find" onChange={(e) => setFind(e.target.value)} />
    </label>
  );
  const pick = (rows: { id: string; name: string; curie: string; note: string }[], none: string) => {
    const open = rows.filter((r) => !has.has(r.id) && match(r.name, r.note));
    return (
      <>
        <ul className="picklist">
          {open.slice(0, SHOWN).map((r) => (
            <li key={r.id}>
              <button type="button" disabled={busy} onClick={() => link(r.id, r.name)}>
                <ClassIcon curie={r.curie} />
                <span>{r.name}</span>
                <span className="muted">{r.note}</span>
              </button>
            </li>
          ))}
        </ul>
        {open.length === 0 ? <div className="muted small">{none}</div> : null}
        {open.length > SHOWN ? <div className="muted small">{open.length - SHOWN} more: type in Find to narrow the list</div> : null}
      </>
    );
  };

  const rooms = floors?.find((f) => f.id === floor)?.children.filter((n) => n.kind === "location") ?? [];
  const space = room || floor || at;
  const spaceName = room ? rooms.find((r) => r.id === room)?.name : floor ? floors?.find((f) => f.id === floor)?.name : buildings.find((b) => b.id === at)?.name;

  return (
    <div className="measure">
      <div className="kinds" role="group" aria-label="what it measures">
        {KINDS.map(([k, label]) => (
          <button key={k} type="button" className={"small" + (kind === k ? " on" : "")} disabled={busy} onClick={() => setKind(kind === k ? null : k)}>
            {label}
          </button>
        ))}
      </div>

      {kind === "equipment" ? (
        <div className="fields">
          {building}
          {at ? (
            <>
              {filter("name or type: AHU, chiller")}
              {mech ? pick(mech.equipment.map((e) => ({ id: e.id, name: e.name, curie: e.curie, note: e.label })), mech.equipment.length ? "nothing matches" : "No equipment in this building yet. It is built in Mechanical.") : <Loading />}
            </>
          ) : null}
        </div>
      ) : null}

      {kind === "loop" ? (
        <div className="fields">
          {building}
          {at ? (
            mech ? (
              pick(
                mech.collections.map((c) => ({ id: c.id, name: c.name, curie: c.curie, note: c.label })),
                mech.collections.length ? "all of them are measured by this meter" : "No loops or systems in this building yet. They are built in Mechanical.",
              )
            ) : (
              <div className="muted small">…</div>
            )
          ) : null}
        </div>
      ) : null}

      {kind === "space" ? (
        <div className="fields">
          {building}
          {at ? (
            <>
              <label className="field">
                <span>Floor</span>
                <select
                  value={floor}
                  aria-label="floor"
                  onChange={(e) => {
                    setFloor(e.target.value);
                    setRoom("");
                  }}
                >
                  <option value="">The whole building</option>
                  {(floors ?? []).map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
                </select>
              </label>
              {floor ? (
                <label className="field">
                  <span>Room</span>
                  <select value={room} aria-label="room" onChange={(e) => setRoom(e.target.value)}>
                    <option value="">The whole floor</option>
                    {rooms.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
              <div className="row">
                <button type="button" className="primary" disabled={busy || !space || has.has(space)} onClick={() => link(space, spaceName ?? "")}>
                  Add space
                </button>
                {space && has.has(space) ? <span className="muted small">{spaceName} is already measured by this meter</span> : <span className="muted small">{spaceName}</span>}
              </div>
            </>
          ) : null}
        </div>
      ) : null}

      {kind === "custom" ? (
        <div className="fields">
          {newType ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!newType.label.trim() || !newType.parent) return;
                void run(
                  () => api.addEquipmentClass(newType.label.trim(), newType.parent!.curie),
                  (r) => {
                    setNewType(null);
                    if (r.target && make) setMake({ ...make, cls: { curie: r.target.curie, label: r.target.name, parent: newType.parent!.curie } });
                  },
                );
              }}
            >
              <label className="field">
                <span>Name of the type</span>
                <input autoFocus value={newType.label} placeholder="MRI" aria-label="name of the type" onChange={(e) => setNewType({ ...newType, label: e.target.value })} />
              </label>
              <label className="field">
                <span>It is a kind of</span>
                <ClassPicker value={newType.parent} placeholder="Equipment, or something finer" onChange={(parent) => setNewType({ ...newType, parent })} />
              </label>
              <div className="row">
                <button className="primary" disabled={busy || !newType.label.trim() || !newType.parent}>
                  Add type
                </button>
                <button type="button" onClick={() => setNewType(null)}>
                  Cancel
                </button>
              </div>
            </form>
          ) : make ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!make.name.trim() || !make.cls || (buildings.length > 0 && !make.at)) return;
                void run(
                  () => api.addEquipment({ name: make.name.trim(), brick_class: make.cls!.curie, located_in: make.at || null, metered_only: true }),
                  (r) => {
                    setMake(null);
                    if (r.target) link(r.target.id, r.target.name);
                  },
                );
              }}
            >
              <label className="field">
                <span>Name</span>
                <input autoFocus value={make.name} placeholder="MRI-1" aria-label="custom item name" onChange={(e) => setMake({ ...make, name: e.target.value })} />
              </label>
              <label className="field">
                <span>Type</span>
                <ClassPicker value={make.cls} placeholder="type to find a type: transformer" onChange={(cls) => setMake({ ...make, cls })} />
              </label>
              {buildings.length ? (
                <label className="field">
                  <span>Building</span>
                  <select value={make.at} aria-label="building" onChange={(e) => setMake({ ...make, at: e.target.value })}>
                    <option value="">Choose a building…</option>
                    {buildings.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
              <div className="row">
                <button className="primary" disabled={busy || !make.name.trim() || !make.cls || (buildings.length > 0 && !make.at)}>
                  Add and measure
                </button>
                <button type="button" onClick={() => setMake(null)}>
                  Cancel
                </button>
                <button type="button" className="small" data-tip="a type Brick does not have: MRI" onClick={() => setNewType({ label: "", parent: EQUIPMENT })}>
                  New type…
                </button>
              </div>
            </form>
          ) : (
            <>
              {custom.length > 6 ? filter("name or type") : null}
              {pick(
                custom.map((c) => ({ id: c.id, name: c.name, curie: c.curie, note: c.label + (c.building ? ` · ${c.building.name}` : "") })),
                custom.length ? "nothing else to choose" : "No custom items yet: an MRI, a transformer, a panel.",
              )}
              <div className="row">
                <button type="button" disabled={busy} data-tip="something a meter measures that is not mechanical equipment. It shows here, not in Mechanical" onClick={() => setMake({ name: "", cls: null, at: meter.building?.id ?? scope ?? "" })}>
                  New custom item…
                </button>
              </div>
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
