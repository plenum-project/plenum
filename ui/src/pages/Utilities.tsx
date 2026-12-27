import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { SplitPanes } from "../Split";
import { X } from "lucide-react";
import ClassPicker from "../ClassPicker";
import Aliases from "../Aliases";
import HistorianId from "../HistorianId";
import MeasurePicker from "../MeasurePicker";
import { ClassIcon } from "../icons";
import { CHANGED, api, notifyChanged, setScreenContext, type ClassOption, type CustomItem, type EditResult, type MechRef, type Meter, type UtilitiesResult } from "../api";
import { can, useMe } from "../auth";
import { useUndo, type Undoable } from "../diagram";
import { Empty, Loading } from "../States";
import { BuildingScope } from "../BuildingScope";

// Utilities (0.11.0, decisions 2026-11-10): the meters, the meters
// under them and what they measure, built on the diagram. Explanations are in
// the Help topic (`plenum/help/utilities.md`), not on the screen.
//
// A meter is equipment whose Brick class is a Meter, so it is made, renamed
// and removed by the same operations as any equipment. Its own facts are the
// two links (`hasSubMeter`, `meters`), its meter ID and utility account
// (identifiers: each on one meter only), and whether it is virtual.
//
// 0.11.8: what a meter measures is one of four kinds of thing (MeasurePicker);
// a custom item — what only a meter knows — is selected, renamed and removed
// here like a meter; a meter is duplicated; links and moves are undone.

const SCOPE_KEY = "draft.utilities.scope";
const UTILITY_KEY = "draft.utilities.utility";
const ALL = "*"; // every utility

const UtilDiagram = lazy(() => import("../UtilDiagram"));

type Form =
  | { kind: "add"; name: string; cls: ClassOption | null; at: string }
  | { kind: "newtype"; label: string; parent: ClassOption | null }
  | { kind: "rename"; name: string }
  | { kind: "type"; cls: ClassOption | null }
  | { kind: "remove" };

const METER: ClassOption = { curie: "brick:Meter", label: "Meter", parent: null };

export default function Utilities() {
  const me = useMe();
  const canEdit = can(me, "operator");
  const [data, setData] = useState<UtilitiesResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // a link from Data integration names the meter to open, and its building (0.30.4)
  const [params] = useSearchParams();
  const asked = params.get("meter");
  const [scope, setScope] = useState(() => (asked ? (params.get("building") ?? "") : (localStorage.getItem(SCOPE_KEY) ?? "")));
  const [utility, setUtility] = useState(() => (asked ? ALL : (localStorage.getItem(UTILITY_KEY) ?? ALL)));
  const [selected, setSelected] = useState<string | null>(asked); // a meter, or a custom item
  const [back, setBack] = useState<string | null>(null); // what was selected before Add meter: Cancel goes back to it
  const [placeNew, setPlaceNew] = useState<string | null>(null); // a meter just made: the diagram puts it in view
  const [form, setForm] = useState<Form | null>(null);
  const [buildings, setBuildings] = useState<{ id: string; name: string; site: string }[]>([]);
  const [ids, setIds] = useState({ meter_id: "", account: "" });
  const undo = useUndo(canEdit);

  const load = useCallback(() => {
    api
      .utilities(scope || null)
      .then((r) => {
        setData(r);
        setErr(null);
      })
      .catch((e) => setErr((e as Error).message));
  }, [scope]);
  useEffect(() => {
    load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, [load]);
  useEffect(() => localStorage.setItem(SCOPE_KEY, scope), [scope]);
  useEffect(() => localStorage.setItem(UTILITY_KEY, utility), [utility]);
  // what was done on one picture is not undone on another
  const forget = undo.clear;
  useEffect(() => forget(), [scope, utility, forget]);
  useEffect(() => {
    api
      .tree(undefined, 1, false)
      .then((r) => {
        const out: { id: string; name: string; site: string }[] = [];
        for (const site of r.roots) for (const b of site.children) if (b.kind === "location") out.push({ id: b.id, name: b.name, site: site.name });
        setBuildings(out);
      })
      .catch(() => {});
  }, []);

  const byId = useMemo(() => new Map((data?.meters ?? []).map((m) => [m.id, m])), [data]);
  const customById = useMemo(() => new Map((data?.custom ?? []).map((c) => [c.id, c])), [data]);
  const meter = selected ? (byId.get(selected) ?? null) : null;
  const item = selected && !meter ? (customById.get(selected) ?? null) : null;
  const sel = meter ?? item; // what Rename, Change type and Remove act on
  const shownUtility = utility !== ALL && (data?.utilities ?? []).some((u) => u.key === utility) ? utility : ALL;
  // a field shows its saved value again when another meter is chosen or when
  // that value is saved — never because the field beside it was saved
  useEffect(() => setIds((i) => ({ ...i, meter_id: meter?.meter_id ?? "" })), [meter?.id, meter?.meter_id]);
  useEffect(() => setIds((i) => ({ ...i, account: meter?.account ?? "" })), [meter?.id, meter?.account]);
  useEffect(() => {
    setScreenContext({
      screen: "Utilities",
      building: data?.scope?.name,
      meters: data ? String(data.meters.length) : undefined,
      selected_meter: meter ? `${meter.name} (${meter.label}, id ${meter.id})` : undefined,
      selected_custom_item: item ? `${item.name} (${item.label}, id ${item.id})` : undefined,
    });
  }, [data, meter, item]);

  async function run(fn: () => Promise<EditResult>, then?: (r: EditResult) => void, undoable?: Undoable) {
    setBusy(true);
    setErr(null);
    try {
      const r = await fn();
      if (r.problems.length) return setErr(r.problems.join("; "));
      then?.(r);
      if (undoable) undo.push(undoable);
      notifyChanged();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  // an undo: done without becoming something to undo
  async function quiet(steps: (() => Promise<EditResult>)[]) {
    setErr(null);
    try {
      for (const step of steps) {
        const r = await step();
        if (r.problems.length) {
          setErr("Undo: " + r.problems.join("; "));
          break;
        }
      }
    } catch (e) {
      setErr("Undo: " + (e as Error).message);
    }
    notifyChanged();
  }
  const nameOf = (id: string) => byId.get(id)?.name ?? customById.get(id)?.name ?? data?.measured.find((t) => t.id === id)?.name ?? "it";
  const link = (a: string, p: "hasSubMeter" | "meters", o: string) =>
    void run(() => api.meterLink(a, p, o), undefined, { what: `linking ${nameOf(a)} to ${nameOf(o)}`, undo: () => quiet([() => api.meterLink(a, p, o, true)]) });
  const unlink = (a: string, p: "hasSubMeter" | "meters", o: string) =>
    void run(() => api.meterLink(a, p, o, true), undefined, { what: `removing the link from ${nameOf(a)} to ${nameOf(o)}`, undo: () => quiet([() => api.meterLink(a, p, o)]) });
  // a measured box deleted from the picture: every link drawn to it goes, as one thing to undo
  const unlinkAll = (thing: MechRef, by: Meter[]) =>
    void run(
      async () => {
        let last: EditResult | null = null;
        for (const m of by) {
          last = await api.meterLink(m.id, "meters", thing.id, true);
          if (last.problems.length) break;
        }
        return last!;
      },
      undefined,
      { what: `removing ${thing.name} from the diagram`, undo: () => quiet(by.map((m) => () => api.meterLink(m.id, "meters", thing.id))) },
    );

  const others = (data?.meters ?? []).filter((m) => m.id !== meter?.id);
  const refRow = (r: MechRef, tip: string, remove: (() => void) | null) => (
    <ul className="links" key={r.id}>
      <li>
        <ClassIcon curie={r.curie} />
        {byId.has(r.id) || customById.has(r.id) ? (
          <a
            href="#"
            onClick={(e) => {
              e.preventDefault();
              setSelected(r.id);
            }}
          >
            {r.name}
          </a>
        ) : (
          <span>{r.name}</span>
        )}
        <span className="muted">{r.label}</span>
        {remove ? (
          <button className="x" disabled={busy} data-tip={tip} aria-label={tip} onClick={remove}>
            <X size={12} strokeWidth={2} />
          </button>
        ) : null}
      </li>
    </ul>
  );

  function detail(m: Meter) {
    return (
      <div className="panel">
        <div className="detail">
          <h2>
            <ClassIcon curie={m.curie} size={18} /> {m.name}
          </h2>
          <div className="muted">
            class {m.label}
            {m.building ? ` · in ${m.building.name}` : ""}
            {m.points ? ` · ${m.points} point${m.points === 1 ? "" : "s"}` : ""}
          </div>
          {m.building_meter ? <p className="muted small">Building meter: the building's total is read from this meter.</p> : null}

          <h3>Meter ID</h3>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              if (ids.meter_id.trim() !== (m.meter_id ?? "")) void run(() => api.setMeterIdentifier(m.id, { meter_id: ids.meter_id.trim() }));
            }}
          >
            <input value={ids.meter_id} disabled={!canEdit} aria-label="meter ID" data-tip="your own number for this meter; on one meter only" onChange={(e) => setIds({ ...ids, meter_id: e.target.value })} />
            {canEdit ? <button className="small" disabled={busy || ids.meter_id.trim() === (m.meter_id ?? "")}>Save</button> : null}
          </form>

          <h3>Utility account</h3>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              if (ids.account.trim() !== (m.account ?? "")) void run(() => api.setMeterIdentifier(m.id, { account: ids.account.trim() }));
            }}
          >
            <input value={ids.account} disabled={!canEdit} aria-label="utility account" data-tip="the utility's account for this meter; one account can be on several meters" onChange={(e) => setIds({ ...ids, account: e.target.value })} />
            {canEdit ? <button className="small" disabled={busy || ids.account.trim() === (m.account ?? "")}>Save</button> : null}
          </form>
          {m.account_shared_with.length ? (
            <p className="muted small">
              Also on this account:{" "}
              {m.account_shared_with.map((o, i) => (
                <span key={o.id}>
                  {i ? ", " : ""}
                  <a href="#" onClick={(e) => { e.preventDefault(); setSelected(o.id); }}>{o.name}</a>
                </span>
              ))}
            </p>
          ) : null}

          <HistorianId id={m.id} value={m.historian_id} canEdit={canEdit} busy={busy} run={run} />
          <Aliases id={m.id} aliases={m.aliases} canEdit={canEdit} busy={busy} run={run} />

          <h3>Virtual</h3>
          <label className="row" style={{ gap: 8 }} data-tip="calculated from other meters, not read from a device. The mark only: nothing is calculated yet">
            <input type="checkbox" checked={m.virtual} disabled={busy || !canEdit} onChange={(e) => void run(() => api.setMeterVirtual(m.id, e.target.checked))} />
            Virtual meter
          </label>

          <h3>Generation</h3>
          <label className="row" style={{ gap: 8 }}>
            <input type="checkbox" checked={m.generation} disabled={busy || !canEdit} onChange={(e) => void run(() => api.setMeterGeneration(m.id, e.target.checked))} />
            Generation
          </label>
          <div className="muted small">Measures what the site produces, such as solar. Not ticked: what it uses.</div>

          <h3>Under</h3>
          {m.submeter_of ? (
            refRow(m.submeter_of, `take ${m.name} out from under ${m.submeter_of.name}`, canEdit ? () => unlink(m.submeter_of!.id, "hasSubMeter", m.id) : null)
          ) : (
            <div className="muted small">no meter: a main meter</div>
          )}
          {canEdit && !m.submeter_of && others.length ? (
            <select className="small" value="" disabled={busy} onChange={(e) => e.target.value && link(e.target.value, "hasSubMeter", m.id)}>
              <option value="">Put under a meter…</option>
              {others.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
          ) : null}

          <h3>Submeters</h3>
          {m.submeters.length ? m.submeters.map((s) => refRow(s, `take ${s.name} out from under ${m.name}`, canEdit ? () => unlink(m.id, "hasSubMeter", s.id) : null)) : <div className="muted small">none</div>}
          {canEdit && others.some((o) => !o.submeter_of && o.id !== m.submeter_of?.id) ? (
            <select className="small" value="" disabled={busy} onChange={(e) => e.target.value && link(m.id, "hasSubMeter", e.target.value)}>
              <option value="">Add a submeter…</option>
              {others
                .filter((o) => !o.submeter_of && o.id !== m.submeter_of?.id)
                .map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
            </select>
          ) : null}

          <h3>Measures</h3>
          {m.meters.length ? m.meters.map((t) => refRow(t, `${m.name} no longer measures ${t.name}`, canEdit ? () => unlink(m.id, "meters", t.id) : null)) : <div className="muted small">nothing yet</div>}
          {canEdit ? (
            <MeasurePicker
              meter={m}
              buildings={buildings}
              scope={scope}
              custom={data?.custom ?? []}
              busy={busy}
              run={run}
              link={(object, name) =>
                void run(() => api.meterLink(m.id, "meters", object), undefined, {
                  what: `linking ${m.name} to ${name}`,
                  undo: () => quiet([() => api.meterLink(m.id, "meters", object, true)]),
                })
              }
            />
          ) : null}
        </div>
      </div>
    );
  }

  // a custom item: what only a meter knows about
  function customDetail(c: CustomItem) {
    return (
      <div className="panel">
        <div className="detail">
          <h2>
            <ClassIcon curie={c.curie} kind="equipment" size={18} /> {c.name}
          </h2>
          <div className="muted">
            class {c.label}
            {c.building ? ` · in ${c.building.name}` : ""} · custom item
          </div>
          <HistorianId id={c.id} value={c.historian_id} canEdit={canEdit} busy={busy} run={run} />
          <Aliases id={c.id} aliases={c.aliases} canEdit={canEdit} busy={busy} run={run} />
          <h3>Measured by</h3>
          {c.metered_by.length ? (
            c.metered_by.map((m) => refRow(m, `${m.name} no longer measures ${c.name}`, canEdit ? () => unlink(m.id, "meters", c.id) : null))
          ) : (
            <div className="muted small">no meter yet</div>
          )}
        </div>
      </div>
    );
  }

  const placePicker = (value: string, onChange: (v: string) => void) => (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="building">
      <option value="">Choose a building…</option>
      {buildings.map((b) => (
        <option key={b.id} value={b.id}>
          {b.name}
        </option>
      ))}
    </select>
  );
  const notMeasured = (data?.custom ?? []).filter((c) => c.metered_by.length === 0);
  const cancelAdd = () => {
    setForm(null);
    setSelected(back);
    setBack(null);
  };

  return (
    <div className="page-fill">
      <BuildingScope
        title="Utilities"
        value={scope}
        buildings={buildings}
        onChange={(id) => {
          setScope(id);
          setSelected(null);
        }}
      />
      {err ? <div className="err">{err}</div> : null}
      <SplitPanes id="utilities" className="tree-layout util-layout" sizes={[2.4, 1]}>
        <div className="panel diagram">
          <div className="row dg-bar">
            <select className="small" value={shownUtility} data-tip="every meter, with grey lines — or one utility: only its meters, in its colour" onChange={(e) => setUtility(e.target.value)}>
              <option value={ALL}>All utilities</option>
              {(data?.utilities ?? []).map((u) => (
                <option key={u.key} value={u.key}>
                  {u.label} ({u.meters})
                </option>
              ))}
            </select>
            <span className="row" style={{ gap: 10 }}>
              {canEdit && undo.what ? (
                <button className="small" disabled={busy} data-tip={`undo ${undo.what} (Ctrl+Z)`} onClick={() => void undo.undo()}>
                  Undo
                </button>
              ) : null}
              <span className="muted small">
                {(data?.meters ?? []).filter((m) => shownUtility === ALL || m.utility === shownUtility).length} meters
                {data?.scope ? ` · ${data.scope.name}` : ""}
              </span>
            </span>
          </div>
          <div className="dg-canvas">
            {data ? (
              <Suspense fallback={<Loading />}>
                <UtilDiagram
                  key={scope + "/" + shownUtility}
                  data={data}
                  utility={shownUtility === ALL ? null : shownUtility}
                  selected={selected}
                  onSelect={(id, what) => {
                    // a measured box that is not a custom item has no detail of its own here
                    if (what === "thing" && !customById.has(id)) return;
                    // clicking the selected one again clears it
                    setSelected((cur) => (cur === id ? null : id));
                    setForm(null);
                  }}
                  onDeselect={() => {
                    if (!form) setSelected(null);
                  }}
                  view={`utilities/${scope || "all"}/${shownUtility === ALL ? "all" : shownUtility}`}
                  canEdit={canEdit}
                  onLink={link}
                  onUnlink={unlink}
                  onUnlinkAll={unlinkAll}
                  onMoved={undo.push}
                  placeNew={placeNew}
                  onPlaced={() => setPlaceNew(null)}
                />
              </Suspense>
            ) : null}
          </div>
        </div>

        <div className="tree-side">
          {canEdit ? (
            <div className="panel editbar">
              {form?.kind === "add" ? (
                <form
                  className="editform fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!form.name.trim() || !form.cls || (buildings.length > 0 && !form.at)) return;
                    void run(
                      () => api.addEquipment({ name: form.name.trim(), brick_class: form.cls!.curie, located_in: form.at || null }),
                      (r) => {
                        setForm(null);
                        setBack(null);
                        if (r.target) {
                          setSelected(r.target.id);
                          setPlaceNew(r.target.id);
                        }
                      },
                    );
                  }}
                >
                  <b>New meter</b>
                  <label className="field">
                    <span>Name</span>
                    <input autoFocus value={form.name} placeholder="EM-MAIN" aria-label="meter name" onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  </label>
                  <label className="field">
                    <span>Type</span>
                    <ClassPicker under="brick:Meter" value={form.cls} placeholder="type to find a kind of meter" onChange={(cls) => setForm({ ...form, cls })} />
                  </label>
                  <p className="muted small">A <b>Building</b> type (Building Electrical Meter, Building Water Meter) makes this the meter the building's total is read from, in every calculation.</p>
                  {buildings.length ? (
                    <label className="field">
                      <span>Building</span>
                      {placePicker(form.at, (at) => setForm({ ...form, at }))}
                    </label>
                  ) : null}
                  <div className="row">
                    <button className="primary" disabled={busy || !form.name.trim() || !form.cls || (buildings.length > 0 && !form.at)}>Add</button>
                    <button type="button" onClick={cancelAdd}>
                      Cancel
                    </button>
                    <button type="button" className="small" data-tip="a kind of meter Brick does not have: steam" onClick={() => setForm({ kind: "newtype", label: "", parent: METER })}>
                      New kind of meter…
                    </button>
                  </div>
                </form>
              ) : form?.kind === "newtype" ? (
                <form
                  className="editform fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!form.label.trim() || !form.parent) return;
                    void run(
                      () => api.addEquipmentClass(form.label.trim(), form.parent!.curie),
                      (r) => setForm({ kind: "add", name: "", cls: r.target ? { curie: r.target.curie, label: r.target.name, parent: form.parent!.curie } : null, at: scope }),
                    );
                  }}
                >
                  <b>New kind of meter</b>
                  <label className="field">
                    <span>Name</span>
                    <input autoFocus value={form.label} placeholder="Steam Meter" aria-label="new kind of meter" onChange={(e) => setForm({ ...form, label: e.target.value })} />
                  </label>
                  <label className="field">
                    <span>It is a kind of</span>
                    <ClassPicker under="brick:Meter" value={form.parent} placeholder="the kind of meter it is under" onChange={(parent) => setForm({ ...form, parent })} />
                  </label>
                  <div className="row">
                    <button className="primary" disabled={busy || !form.label.trim() || !form.parent}>Add kind</button>
                    <button type="button" onClick={cancelAdd}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : sel && form?.kind === "rename" ? (
                <form
                  className="editform fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (form.name.trim() && form.name.trim() !== sel.name) void run(() => api.edit({ action: "rename", target: sel.id, name: form.name.trim(), commit: true }), () => setForm(null));
                  }}
                >
                  <label className="field">
                    <span>New name</span>
                    <input autoFocus value={form.name} aria-label="new name" onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  </label>
                  <div className="row">
                    <button className="primary" disabled={busy || !form.name.trim() || form.name.trim() === sel.name}>Rename</button>
                    <button type="button" onClick={() => setForm(null)}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : sel && form?.kind === "type" ? (
                <form
                  className="editform fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (form.cls && form.cls.curie !== sel.curie) void run(() => api.setEquipment(sel.id, { brick_class: form.cls!.curie }), () => setForm(null));
                  }}
                >
                  <label className="field">
                    <span>Type</span>
                    <ClassPicker under={meter ? "brick:Meter" : undefined} value={form.cls} placeholder={meter ? "type to find a kind of meter" : "type to find a type"} autoFocus onChange={(cls) => setForm({ ...form, cls })} />
                  </label>
                  {meter ? (
                    <p className="muted small">A <b>Building</b> type (Building Electrical Meter, Building Water Meter) makes this the meter the building's total is read from, in every calculation.</p>
                  ) : null}
                  <div className="row">
                    <button className="primary" disabled={busy || !form.cls || form.cls.curie === sel.curie}>Change</button>
                    <button type="button" onClick={() => setForm(null)}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : sel && form?.kind === "remove" ? (
                <div className="editform row">
                  <span>
                    Remove <b>{sel.name}</b>? Its links go with it.
                  </span>
                  <button
                    className="danger"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => api.edit({ action: "remove", target: sel.id, commit: true }),
                        () => {
                          setForm(null);
                          setSelected(null);
                        },
                      )
                    }
                  >
                    Remove
                  </button>
                  <button onClick={() => setForm(null)}>Cancel</button>
                </div>
              ) : (
                <div className="row">
                  <button
                    disabled={busy}
                    onClick={() => {
                      // a new meter starts from nothing: what was selected is put aside, not copied
                      setBack(selected);
                      setSelected(null);
                      setForm({ kind: "add", name: "", cls: null, at: scope });
                    }}
                  >
                    Add meter
                  </button>
                  {sel ? (
                    <>
                      {meter ? (
                        <button
                          disabled={busy}
                          data-tip="a second meter like this one: same type, building, meter above and what it measures. Meter ID, utility account and Historian ID are left empty"
                          onClick={() =>
                            void run(
                              () => api.duplicateMeter(meter.id),
                              (r) => {
                                if (r.target) {
                                  setSelected(r.target.id);
                                  setPlaceNew(r.target.id);
                                }
                              },
                            )
                          }
                        >
                          Duplicate
                        </button>
                      ) : null}
                      <button disabled={busy} onClick={() => setForm({ kind: "rename", name: sel.name })}>Rename</button>
                      <button disabled={busy} onClick={() => setForm({ kind: "type", cls: { curie: sel.curie, label: sel.label, parent: null } })}>Change type</button>
                      <button disabled={busy} onClick={() => setForm({ kind: "remove" })}>Remove</button>
                    </>
                  ) : null}
                </div>
              )}
            </div>
          ) : null}
          {form?.kind === "add" || form?.kind === "newtype" ? null : meter ? detail(meter) : item ? customDetail(item) : <div className="panel"><Empty>Select a meter to see it here.</Empty></div>}
          {(data?.totals ?? []).length ? (
            <div className="panel">
              <div className="detail">
                <h3 style={{ marginTop: 0 }} data-tip="the meters each building's total is read from, as it will be published">
                  Building totals
                </h3>
                {(data?.totals ?? []).map((t) => (
                  <div key={t.building.id + t.utility} className="total-row">
                    <div>
                      <b>{t.utility_label}</b>
                      {scope ? "" : ` · ${t.building.name}`}: {t.counted.map((c) => c.name).join(" + ")}
                    </div>
                    {t.note ? <p className={t.counted.length > 1 ? "small total-added" : "muted small"}>{t.note}</p> : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
          {notMeasured.length ? (
            <div className="panel">
              <div className="detail">
                <h3 style={{ marginTop: 0 }} data-tip="custom items no meter measures. They are on no picture, so they are listed here">
                  Custom items not measured
                </h3>
                {notMeasured.map((c) => refRow({ id: c.id, name: c.name, curie: c.curie, kind: "equipment", label: c.label + (c.building ? ` · ${c.building.name}` : "") }, "", null))}
              </div>
            </div>
          ) : null}
        </div>
      </SplitPanes>
    </div>
  );
}
