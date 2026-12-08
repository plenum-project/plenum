import { useEffect, useState } from "react";
import { api, notifyChanged, type ClassOption, type PointToName } from "./api";
import ClassPicker from "./ClassPicker";
import { Loading } from "./States";

// A point dropped on an equipment or a space does not just land (decisions
// 2026-11-10): the controller's name for it ("ZN-T") says what its programmer
// called it, not what it is. Here each gets its standard name — a Brick point
// class, with a qualifier when the target has two of the same. What was
// answered before for the same controller name is offered; nothing is guessed.
type Row = { p: PointToName; cls: ClassOption | null; qualifier: string };

export default function NamePoints({
  target,
  ids,
  onClose,
}: {
  target: { id: string; name: string };
  ids: string[];
  onClose: (done: boolean) => void;
}) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [taken, setTaken] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState<null | { label: string; parent: ClassOption | null; row: number }>(null);

  useEffect(() => {
    api
      .suggestPointNames(target.id, ids)
      .then((r) => {
        setTaken(r.taken);
        setRows(r.points.map((p) => ({ p, cls: p.suggestion, qualifier: "" })));
      })
      .catch((e) => setErr((e as Error).message));
  }, [target.id, ids]);

  const name = (r: Row) => (r.cls ? (r.cls.label + " " + r.qualifier.trim()).trim() : "");
  const set = (i: number, patch: Partial<Row>) =>
    setRows((rs) => (rs ?? []).map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const usable = (rows ?? []).filter((r) => !r.p.bound_to);
  // the same name twice on one target: say so before the server has to
  const clash = (r: Row) => {
    const n = name(r).toLowerCase();
    if (!n) return false;
    return taken.includes(n) || usable.filter((o) => name(o).toLowerCase() === n).length > 1;
  };
  const ready = usable.length > 0 && usable.every((r) => r.cls && !clash(r));

  async function save() {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.bindPoints(
        target.id,
        usable.map((x) => ({ point: x.p.id, brick_class: x.cls!.curie, qualifier: x.qualifier.trim() || null })),
      );
      if (r.problems.length) return setErr(r.problems.join("; "));
      notifyChanged();
      onClose(true);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function addName() {
    if (!adding || !adding.label.trim() || !adding.parent) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await api.addPointClass(adding.label.trim(), adding.parent.curie);
      if (r.problems.length || !r.target) return setErr(r.problems.join("; "));
      set(adding.row, {
        cls: { curie: r.target.curie, label: r.target.name, parent: adding.parent.label, own: true },
      });
      setAdding(null);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-back" onClick={() => onClose(false)}>
      <div className="modal name-points" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ margin: 0 }}>Points onto {target.name}</h2>
          <button onClick={() => onClose(false)} data-tip="close without adding">
            ×
          </button>
        </div>
        {err ? <div className="err">{err}</div> : null}
        {rows === null ? (
          <Loading />
        ) : (
          <table className="name-points-table">
            <thead>
              <tr>
                <th data-tip="what the controller calls it">On the device</th>
                <th data-tip="what it is, from Brick's list">Name</th>
                <th data-tip="only to tell two of the same apart: North, 2">Qualifier</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.p.id} className={r.p.bound_to ? "bound" : ""}>
                  <td>
                    <b>{r.p.device_name}</b>
                    {r.p.object ? <span className="pill obj">{r.p.object}</span> : null}
                    <span className="cls">
                      {r.p.kind ?? ""}
                      {r.p.unit ? ` ${r.p.unit}` : ""}
                    </span>
                  </td>
                  {r.p.bound_to ? (
                    <td colSpan={3} className="muted">
                      already in the model as {r.p.bound_to}
                    </td>
                  ) : (
                    <>
                      <td>
                        <ClassPicker
                          kind="Point"
                          value={r.cls}
                          placeholder="type to find a name"
                          autoFocus={i === 0 && !r.cls}
                          onChange={(c) => set(i, { cls: c })}
                        />
                      </td>
                      <td>
                        <input
                          className="qualifier"
                          value={r.qualifier}
                          aria-label={`qualifier for ${r.p.device_name}`}
                          onChange={(e) => set(i, { qualifier: e.target.value })}
                        />
                      </td>
                      <td>
                        {clash(r) ? (
                          <span className="pill bad" data-tip={`${target.name} would have two points named ${name(r)}`}>
                            needs a qualifier
                          </span>
                        ) : (
                          <button
                            className="small"
                            data-tip="Brick has no name for it: add your own, under the Brick name it is a kind of"
                            onClick={() => setAdding({ label: "", parent: null, row: i })}
                          >
                            New name…
                          </button>
                        )}
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {adding ? (
          <div className="panel editbar" style={{ marginTop: 10 }}>
            <b>New name for {rows?.[adding.row]?.p.device_name}</b>
            <input
              autoFocus
              placeholder="the name, in words"
              value={adding.label}
              onChange={(e) => setAdding({ ...adding, label: e.target.value })}
            />
            <span data-tip="the Brick name it is a kind of: Pressure Sensor, Command, Setpoint">
              <ClassPicker
                kind="Point"
                value={adding.parent}
                placeholder="a kind of…"
                onChange={(c) => setAdding({ ...adding, parent: c })}
              />
            </span>
            <button className="primary" disabled={busy || !adding.label.trim() || !adding.parent} onClick={() => void addName()}>
              Add name
            </button>
            <button onClick={() => setAdding(null)}>Cancel</button>
          </div>
        ) : null}
        <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 12 }}>
          <button onClick={() => onClose(false)}>Cancel</button>
          <button className="primary" disabled={busy || !ready} onClick={() => void save()}>
            Add {usable.length === 1 ? "point" : `${usable.length} points`}
          </button>
        </div>
      </div>
    </div>
  );
}
