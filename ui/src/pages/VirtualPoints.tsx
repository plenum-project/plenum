import { useEffect, useMemo, useRef, useState } from "react";
import { SplitPanes } from "../Split";
import { Empty, Loading } from "../States";
import ClassPicker from "../ClassPicker";
import UnitPicker from "../UnitPicker";
import FindPicker, { type FindRow } from "../FindPicker";
import { TemplateEdit, TemplateList } from "../VirtualTemplates";
import {
  CHANGED,
  api,
  notifyChanged,
  type ClassOption,
  type Meter,
  type Missing,
  type PointRow,
  type VirtualCheck,
  type VirtualMeter,
  type VirtualPoint,
  type VirtualPreview,
  type VirtualProposal,
  type VirtualTemplate,
} from "../api";

// The Virtual points tab of Data integration (0.21.0): points Plenum works
// out from other points by a formula. The list on the left, with the sums
// Plenum would make for meters marked virtual; on the right the one being
// made or changed, with what its formula gives drawn before it is saved.

export type Owner = { id: string; name: string; kind: string; label: string };

type Form = {
  id: string | null; // null: a new one
  owner: string; // an owner's id
  cls: ClassOption | null;
  name: string;
  unit: string;
  formula: string;
  step: string; // seconds, or "" for "as its inputs"
  missing: Missing | ""; // "": not chosen, what the class suggests (0.45.2)
};

// what a step does when an input has no reading of its own in it (0.45.2)
const MISSING: [Missing, string][] = [
  ["carry", "use its last reading (levels such as temperature or power)"],
  ["gap", "leave the step empty (usage such as energy, water, gas)"],
];

const STEPS: [string, string][] = [
  ["", "as its inputs are sampled"],
  ["60", "1 minute"],
  ["300", "5 minutes"],
  ["900", "15 minutes"],
  ["1800", "30 minutes"],
  ["3600", "1 hour"],
  ["86400", "1 day"],
];

// the kinds a virtual point can belong to, and a formula's points be found under
const OWNER_KINDS: [string, string][] = [
  ["equipment", "Equipment"],
  ["meter", "Meters"],
  ["collection", "Loops and systems"],
  ["location", "Spaces"],
];
const POINT_KINDS: [string, string][] = [["own", "Its own points"], ...OWNER_KINDS];

const utc = (t: string) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(t) ? t : t + "Z");
const when = (t: string) => utc(t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const num = (v: number) => (Math.abs(v) >= 1000 ? v.toFixed(0) : v.toPrecision(4).replace(/\.?0+$/, ""));
const every = (s: number) => (s % 3600 === 0 ? `${s / 3600} h` : s % 60 === 0 ? `${s / 60} min` : `${s} s`);

function Line({ values, start, end, height, label, unit }: { values: [string, number, boolean?][]; start: string; end: string; height: number; label: string; unit?: string | null }) {
  const W = 720,
    L = 56,
    R = 12,
    T = 10,
    B = height > 120 ? 24 : 6;
  if (!values.length)
    return (
      <div className="vp-line">
        <div className="vp-line-name">{label}</div>
        <div className="muted">no values in this range</div>
      </div>
    );
  const t0 = utc(start).getTime(),
    t1 = utc(end).getTime();
  let lo = Infinity,
    hi = -Infinity;
  for (const [, v] of values) {
    lo = Math.min(lo, v);
    hi = Math.max(hi, v);
  }
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const x = (t: number) => L + ((t - t0) / Math.max(t1 - t0, 1)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (height - T - B);
  // a gap in the values is a gap in the line
  const gaps = values.slice(1).map((v, i) => utc(v[0]).getTime() - utc(values[i][0]).getTime()).sort((a, b) => a - b);
  const usual = gaps.length ? gaps[Math.floor(gaps.length / 2)] : Infinity;
  let d = "";
  let last = -Infinity;
  for (const [ts, v] of values) {
    const t = utc(ts).getTime();
    d += (t - last > usual * 2.5 ? "M" : "L") + x(t).toFixed(1) + " " + y(v).toFixed(1);
    last = t;
  }
  return (
    <div className="vp-line">
      <div className="vp-line-name">
        {label}
        {unit ? <span className="muted"> · {unit}</span> : null}
      </div>
      <svg className="q-graph" viewBox={`0 0 ${W} ${height}`} role="img" aria-label={label}>
        <line className="q-axis" x1={L} x2={W - R} y1={height - B} y2={height - B} />
        <line className="q-axis" x1={L} x2={L} y1={T} y2={height - B} />
        <path className="q-line" d={"M" + d.slice(1)} />
        {values.filter((v) => v[2]).map(([ts, v]) => (
          <circle key={ts} className="q-fill-dot" cx={x(utc(ts).getTime())} cy={y(v)} r={2}>
            <title>worked out from an estimated value</title>
          </circle>
        ))}
        <text className="q-tick" x={L - 6} y={T + 8} textAnchor="end">
          {num(hi)}
        </text>
        <text className="q-tick" x={L - 6} y={height - B} textAnchor="end">
          {num(lo)}
        </text>
        {B > 10 ? (
          <>
            <text className="q-tick" x={L} y={height - 6}>
              {when(start)}
            </text>
            <text className="q-tick" x={W - R} y={height - 6} textAnchor="end">
              {when(end)}
            </text>
          </>
        ) : null}
      </svg>
    </div>
  );
}

// The meter a virtual point belongs to, with the meter above it and the
// meters under it, so a sum is written without going to Utilities (0.42.0).
function MeterAround({ ctx, canAdd, onAdd, hasTotals }: { ctx: VirtualMeter; canAdd: boolean; onAdd: (formula: string) => void; hasTotals: boolean }) {
  const where = (m: { building: string | null; meter_id: string | null }) => [m.building, m.meter_id ? `meter ID ${m.meter_id}` : ""].filter(Boolean).join(" · ");
  const m = ctx.meter!;
  const subs = ctx.submeters ?? [];
  return (
    <div className="vp-meter" data-testid="vp-meter">
      <div className="muted">
        {m.name}
        {where(m) ? ` (${where(m)})` : ""}
        {ctx.parent ? (
          <>
            {" "}is under <b>{ctx.parent.name}</b>
            {where(ctx.parent) ? ` (${where(ctx.parent)})` : ""}.
          </>
        ) : (
          " is under no other meter."
        )}
      </div>
      {subs.length ? (
        <>
          <div className="muted">Meters under it:</div>
          <ul className="vp-subs">
            {subs.map((s) => (
              <li key={s.id}>
                <b>{s.name}</b>
                {where(s) ? <span className="muted"> · {where(s)}</span> : null}
                {s.measures.length ? <span className="muted"> · measures {s.measures.join(", ")}</span> : null}
                <div className="muted">
                  {s.points.length
                    ? s.points.map((p) => `${p.name}${p.unit ? ` (${p.unit})` : ""}`).join(", ")
                    : "no points yet"}
                </div>
              </li>
            ))}
          </ul>
          {ctx.usage ? (
            <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
              <button
                type="button"
                className="small"
                disabled={!canAdd || !ctx.usage.formula}
                data-tip="writes the sum of the submeters' points of the kind chosen in What it is (or the one kind they all have) where the cursor is"
                onClick={() => ctx.usage?.formula && onAdd(ctx.usage.formula)}
              >
                Add the submeters' usage points
              </button>
              {ctx.usage.note ? <span className="muted">{ctx.usage.note[0].toUpperCase() + ctx.usage.note.slice(1)}.</span> : null}
            </div>
          ) : null}
        </>
      ) : (
        <div className="muted">No meters are under it on Utilities.</div>
      )}
      {m.virtual ? (
        <div className="muted">
          It is marked virtual: {hasTotals ? "see Suggested totals on the left for the sums Plenum offers." : "Suggested totals on the left has nothing for it"}
          {!hasTotals && ctx.why_no_total ? `, because ${ctx.why_no_total}.` : !hasTotals ? "." : ""}
        </div>
      ) : null}
    </div>
  );
}

export default function VirtualPoints({ building, buildingName, owners, canEdit }: { building: string; buildingName?: string; owners: Owner[]; canEdit: boolean }) {
  const [templates, setTemplates] = useState<VirtualTemplate[]>([]);
  // the template open on the right: its id, "new", or null
  const [topen, setTopen] = useState<string | null>(null);
  const [list, setList] = useState<VirtualPoint[] | null>(null);
  const [offers, setOffers] = useState<{ proposals: VirtualProposal[]; notes: string[] }>({ proposals: [], notes: [] });
  const [points, setPoints] = useState<PointRow[]>([]);
  const [form, setForm] = useState<Form | null>(null);
  const [check, setCheck] = useState<VirtualCheck | null>(null);
  const [drawn, setDrawn] = useState<VirtualPreview | null>(null);
  const [drawing, setDrawing] = useState(false);
  const [meters, setMeters] = useState<Meter[]>([]);
  const [meterCtx, setMeterCtx] = useState<VirtualMeter | null>(null); // the meter it belongs to, above and below (0.42.0)
  const [wide, setWide] = useState(false); // the point list: the whole building, not the owner's own
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const caret = useRef<[number, number] | null>(null); // where in the formula the next point goes

  useEffect(() => {
    let live = true;
    const load = () => {
      api.virtualPoints(building).then((r) => live && setList(r.points)).catch((e) => live && setErr((e as Error).message));
      api.virtualTemplates().then((r) => live && setTemplates(r.templates)).catch(() => undefined);
      api.virtualProposals(building).then((r) => live && setOffers(r)).catch(() => undefined);
      // every meter can own one, marked virtual or not (0.25.1)
      api.utilities(building || null).then((r) => live && setMeters(r.meters)).catch(() => undefined);
      api.points(building).then((r) => live && setPoints(r.points.filter((p) => p.kind === "number" || p.kind === "bool"))).catch(() => undefined);
    };
    load();
    window.addEventListener(CHANGED, load);
    return () => {
      live = false;
      window.removeEventListener(CHANGED, load);
    };
  }, [building]);
  useEffect(() => {
    setForm(null);
    setTopen(null);
  }, [building]);

  // what it can belong to, by kind. Meters are Utilities', not among the
  // page's equipment; one marked virtual with a sum offered is added even
  // when Utilities could not be read.
  const all = useMemo(() => {
    const out = new Map<string, Owner>();
    for (const m of meters) out.set(m.id, { id: m.id, name: m.name, kind: "meter", label: m.utility_label || m.label });
    for (const o of offers.proposals) if (!out.has(o.owner)) out.set(o.owner, { id: o.owner, name: o.owner_name, kind: "meter", label: "meter" });
    for (const o of owners) if (!out.has(o.id)) out.set(o.id, o);
    return [...out.values()];
  }, [owners, offers, meters]);
  // a meter says its building and meter ID, so two meters of one name can be told apart (0.42.0)
  const meterById = useMemo(() => new Map(meters.map((m) => [m.id, m])), [meters]);
  const ownerRows = useMemo<FindRow[]>(
    () =>
      all.map((o) => {
        const m = meterById.get(o.id);
        if (!m) return { id: o.id, name: o.name, group: o.kind, detail: o.label };
        return {
          id: o.id,
          name: o.name,
          group: o.kind,
          detail: [o.label, m.building?.name, m.meter_id ? `meter ID ${m.meter_id}` : ""].filter(Boolean).join(" · "),
          hay: [m.meter_id, ...(m.aliases ?? [])].filter(Boolean).join(" "),
        };
      }),
    [all, meterById],
  );
  const ownerById = useMemo(() => new Map(all.map((o) => [o.id, o])), [all]);
  const editing = form?.id ? (list ?? []).find((p) => p.id === form.id) : undefined;

  // the formula is checked as it is typed
  const asked = form ? JSON.stringify([form.owner, form.formula, form.step, form.id, form.missing, form.cls?.curie]) : "";
  useEffect(() => {
    setDrawn(null);
    if (!form || !form.owner || !form.formula.trim()) return setCheck(null);
    let live = true;
    const t = setTimeout(() => {
      api
        .checkVirtual({ owner: form.owner, formula: form.formula, step_s: form.step ? Number(form.step) : null, point: form.id, missing: form.missing || null, brick_class: form.cls?.curie ?? null })
        .then((r) => live && setCheck(r))
        .catch((e) => live && setCheck({ ok: false, formula: "", step_s: 0, inputs: [], notes: [], problems: [(e as Error).message] }));
    }, 300);
    return () => {
      live = false;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked]);

  // when it belongs to a meter: the meter above it and the meters under it
  const ctxAsk = form?.owner ? `${form.owner}|${form.cls?.curie ?? ""}` : "";
  useEffect(() => {
    setMeterCtx(null);
    if (!form?.owner || !meterById.has(form.owner)) return;
    let live = true;
    api
      .virtualMeter(form.owner, form.cls?.curie)
      .then((r) => live && setMeterCtx(r.meter ? r : null))
      .catch(() => undefined);
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ctxAsk, meterById]);

  function open(p: VirtualPoint) {
    caret.current = null;
    setWide(false);
    setErr(null);
    setTopen(null);
    setForm({ id: p.id, owner: p.owner_id, cls: { curie: p.curie, label: p.class_label, parent: null }, name: p.name, unit: p.unit ?? "", formula: p.formula, step: String(p.step_s), missing: p.missing ?? "carry" });
  }
  function fresh(from?: VirtualProposal) {
    caret.current = null;
    setWide(false);
    setErr(null);
    setTopen(null);
    setForm({
      id: null,
      owner: from?.owner ?? "",
      cls: from ? { curie: from.brick_class, label: from.class_label, parent: null } : null,
      name: from?.name ?? "",
      unit: from?.unit ?? "",
      formula: from?.formula ?? "",
      step: "",
      missing: "",
    });
  }
  // a point chosen from the list goes into the formula where the cursor was
  function insert(ref: string) {
    setForm((f) => {
      if (!f) return f;
      const [at, end] = caret.current ?? [f.formula.length, f.formula.length];
      caret.current = [at + ref.length, at + ref.length];
      return { ...f, formula: f.formula.slice(0, at) + ref + f.formula.slice(end) };
    });
  }
  // Plenum says how the point is written: by its owner's meter ID or building
  // when the owner's name is shared (0.42.0)
  function put(id: string) {
    if (!form) return;
    const p = points.find((x) => x.id === id);
    if (!p) return;
    const plain = p.owner_id === form.owner ? `[${p.name}]` : `[${p.owner}: ${p.name}]`;
    if (p.owner_id === form.owner) return insert(plain);
    api
      .virtualRef(form.owner, id)
      .then((r) => insert(r.ref))
      .catch(() => insert(`[${id}]`));
  }
  const mark = () => {
    const el = box.current;
    if (el) caret.current = [el.selectionStart, el.selectionEnd];
  };
  // the points a formula can read: the owner's own first, the building's on asking
  const own = useMemo(() => (form?.owner ? points.filter((p) => p.owner_id === form.owner && p.id !== form.id) : []), [points, form?.owner, form?.id]);
  const everyPoint = wide || own.length === 0;
  const sharedName = useMemo(() => {
    const seen = new Map<string, Set<string>>();
    for (const p of points) {
      const k = p.owner.toLowerCase();
      if (!seen.has(k)) seen.set(k, new Set());
      seen.get(k)!.add(p.owner_id);
    }
    for (const o of all) {
      const k = o.name.toLowerCase();
      if (!seen.has(k)) seen.set(k, new Set());
      seen.get(k)!.add(o.id);
    }
    return new Set([...seen].filter(([, ids]) => ids.size > 1).map(([k]) => k));
  }, [points, all]);
  const ownerSaid = (p: PointRow) => {
    if (!sharedName.has(p.owner.toLowerCase())) return p.owner;
    const m = meterById.get(p.owner_id);
    return `${p.owner} (${[p.building, m?.meter_id ? `meter ID ${m.meter_id}` : ""].filter(Boolean).join(", ")})`;
  };
  const pointRows = useMemo<FindRow[]>(
    () =>
      (everyPoint ? points.filter((p) => p.id !== form?.id) : own).map((p) => ({
        id: p.id,
        name: p.name,
        group: p.owner_id === form?.owner ? "own" : p.owner_kind === "room" ? "location" : p.owner_kind === "loop" || p.owner_kind === "system" ? "collection" : p.owner_kind,
        detail: [p.owner_id === form?.owner ? "" : ownerSaid(p), p.class_label !== p.name ? p.class_label : ""].filter(Boolean).join(" · "),
        end: [p.unit ?? "no unit", p.store === "flowing" ? "" : p.store].filter(Boolean).join(" · "),
        dim: p.store !== "flowing",
        hay: `${p.owner} ${p.building} ${meterById.get(p.owner_id)?.meter_id ?? ""} ${p.class_label} ${p.unit ?? ""} ${p.device_name ?? ""}`,
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [points, own, everyPoint, form?.owner, form?.id, sharedName, meterById],
  );
  // chosen, or the point's own, or what its class suggests (0.45.2)
  const missing: Missing = form?.missing || check?.missing || check?.suggested_missing || "carry";
  async function draw() {
    if (!form) return;
    setDrawing(true);
    try {
      setDrawn(await api.previewVirtual({ owner: form.owner, formula: form.formula, step_s: form.step ? Number(form.step) : null, point: form.id, missing: missing, brick_class: form.cls?.curie ?? null }));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setDrawing(false);
    }
  }
  async function go(fn: () => Promise<{ problems: string[] }>, then: () => void) {
    setBusy(true);
    setErr(null);
    try {
      const r = await fn();
      if (r.problems.length) return setErr(r.problems.join("; "));
      then();
      notifyChanged();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function save() {
    if (!form || !form.cls) return;
    const body = { brick_class: form.cls.curie, name: form.name.trim() || form.cls.label, unit: form.unit, formula: form.formula, step_s: form.step ? Number(form.step) : null, missing };
    if (form.id) {
      const was = editing;
      const again = was && (was.formula !== check?.formula || String(was.step_s) !== (form.step || String(check?.step_s)) || (was.unit ?? "") !== form.unit || (was.missing ?? "carry") !== missing);
      if (again && was.state !== "not published" && !window.confirm("Save this change? The point is held until the building's points are published again, and its whole history is then worked out again.")) return;
      const id = form.id;
      void go(
        () => api.setVirtual(id, body),
        () => setForm(null),
      );
    } else {
      if (!window.confirm(`Make the virtual point ${body.name}? It is worked out once the building's points are published.`)) return;
      void go(
        () => api.makeVirtual({ owner: form.owner, ...body }),
        () => setForm(null),
      );
    }
  }
  function remove() {
    if (!form?.id) return;
    if (!window.confirm("Remove this virtual point? Its samples stay in the store.")) return;
    const id = form.id;
    void go(
      () => api.removeVirtual(id),
      () => setForm(null),
    );
  }

  const pill = (p: VirtualPoint) => (
    <span className={"pill " + (p.state === "up to date" ? "ok" : p.state === "stopped" ? "bad" : p.state === "held" || p.state === "not published" ? "advisory" : "")} data-tip={p.words}>
      {p.state}
    </span>
  );
  const usable = !!form && !!form.owner && !!form.cls && !!check?.ok;
  // a point a template made is changed through its template, or once detached
  const made = editing?.template ?? null;
  const mayEdit = canEdit && !made;
  const tsel = topen && topen !== "new" ? templates.find((t) => t.id === topen) ?? null : null;
  function openTemplate(id: string | null) {
    setForm(null);
    setDrawn(null);
    setErr(null);
    setTopen(id);
  }
  function detach() {
    if (!form?.id || !made) return;
    if (!window.confirm(`Detach this point from the template ${made}? The template no longer changes it, and may make its point on this equipment again.`)) return;
    const id = form.id;
    void go(
      () => api.detachVirtual(id),
      () => undefined,
    );
  }
  async function drawFor(owner: string, formula: string, point: string | null) {
    setDrawing(true);
    setErr(null);
    try {
      setDrawn(await api.previewVirtual({ owner, formula, point }));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setDrawing(false);
    }
  }
  const [tdrawn, setTdrawn] = useState<{ label: string; unit: string } | null>(null);

  if (!list) return <Loading />;
  return (
    <SplitPanes id={"integration.virtual." + (form || topen ? "open" : "list")} className="tree-layout" sizes={form || topen ? [1, 1.3] : [1]}>
      <div className="panel pts-table vp-list">
        <TemplateList templates={templates} selected={tsel?.id ?? null} canEdit={canEdit} open={(t) => openTemplate(t.id)} onNew={() => openTemplate("new")} />
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h3 style={{ margin: 0 }}>Virtual points</h3>
          {canEdit ? (
            <button className="small primary" data-tip="a point worked out from other points by a formula" onClick={() => fresh()}>
              New virtual point
            </button>
          ) : null}
        </div>
        {list.length ? (
          <table className="thin points-all">
            <thead>
              <tr>
                <th>Point</th>
                <th>Belongs to</th>
                <th>Formula</th>
                <th>Every</th>
                <th>Calculation</th>
              </tr>
            </thead>
            <tbody>
              {list.map((p) => (
                <tr key={p.id} className={form?.id === p.id ? "sel" : ""} onClick={() => open(p)}>
                  <td>
                    <a className="link">{p.name}</a>
                    {p.unit ? <span className="muted"> · {p.unit}</span> : null}
                  </td>
                  <td>
                    {p.owner}
                    {meterById.get(p.owner_id) && sharedName.has(p.owner.toLowerCase()) ? (
                      <div className="muted">{[meterById.get(p.owner_id)!.building?.name, meterById.get(p.owner_id)!.meter_id].filter(Boolean).join(" · ")}</div>
                    ) : null}
                  </td>
                  <td className="mono vp-formula">
                    {p.formula}
                    {p.template ? (
                      <div className="muted vt-from" data-tip="made by this template: it is changed through the template">
                        template: {p.template}
                      </div>
                    ) : null}
                  </td>
                  <td>{every(p.step_s)}</td>
                  <td>{pill(p)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty>
            No virtual points in this building yet. A virtual point is a value Plenum works out from other points: a total of several meters, a difference, an average.
          </Empty>
        )}
        {offers.proposals.length || offers.notes.length ? (
          <>
            <h3 data-tip="for each meter marked virtual on Utilities: the sum of the meters under it">Suggested totals</h3>
            <ul className="plain vp-offers">
              {offers.proposals.map((o) => (
                <li key={o.owner + o.brick_class}>
                  <span>
                    <b>{o.owner_name}</b>: {o.name}
                    {o.unit ? <span className="muted"> · {o.unit}</span> : null}
                    <div className="mono vp-formula">{o.formula}</div>
                  </span>
                  {canEdit ? (
                    <button className="small" data-tip="open it to check, change and save" onClick={() => fresh(o)}>
                      Review…
                    </button>
                  ) : null}
                </li>
              ))}
              {offers.notes.map((n) => (
                <li key={n} className="muted">
                  {n}
                </li>
              ))}
            </ul>
          </>
        ) : null}
      </div>

      {form ? (
        <div className="panel vp-edit">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h3 style={{ margin: 0 }}>{form.id ? (editing?.name ?? "Virtual point") : "New virtual point"}</h3>
            <button className="small" onClick={() => setForm(null)}>
              Close
            </button>
          </div>
          {editing ? <div className="muted">{editing.words}</div> : null}
          {made ? (
            <div className="adjust-seen">
              Made by the template{" "}
              <a className="link" onClick={() => openTemplate(editing?.template_id ?? null)}>
                {made}
              </a>
              . Change the template to change every point it made, or detach this one to change it by hand.{" "}
              {canEdit ? (
                <button className="small" disabled={busy} onClick={detach}>
                  Detach
                </button>
              ) : null}
            </div>
          ) : null}
          <div className="editform vp-form">
            <label htmlFor="vp-owner">Belongs to</label>
            {form.id ? (
              <span>{ownerById.get(form.owner)?.name ?? editing?.owner}</span>
            ) : (
              <FindPicker
                id="vp-owner"
                rows={ownerRows}
                groups={OWNER_KINDS}
                value={form.owner || null}
                label="what the virtual point belongs to"
                placeholder="type to find an equipment, meter, loop or space"
                none="nothing in this building matches"
                onChoose={(o) => setForm({ ...form, owner: o.id })}
              />
            )}
            {meterCtx?.meter ? (
              <>
                <span />
                <MeterAround ctx={meterCtx} canAdd={mayEdit} onAdd={(f) => insert(f)} hasTotals={offers.proposals.some((o) => o.owner === meterCtx.meter!.id)} />
              </>
            ) : null}
            <label>What it is</label>
            <ClassPicker kind="Point" value={form.cls} placeholder="type to find a Brick point name" onChange={(c) => setForm({ ...form, cls: c, name: form.name || c?.label || "" })} />
            <label htmlFor="vp-name">Name</label>
            <input id="vp-name" value={form.name} placeholder={form.cls?.label ?? "its name"} disabled={!mayEdit} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <label>Unit</label>
            <span data-tip="the unit of the result. Plenum does not convert inside a formula">
              <UnitPicker value={form.unit} placeholder="the unit of the result" onChange={(u) => setForm({ ...form, unit: u })} />
            </span>
            <label htmlFor="vp-step" data-tip="left as it is: the longest interval among the points it reads; for points from a sync source, how far apart their samples are. Each point counts at a step if its latest sample is within three steps, unless the point leaves a step empty when an input has no reading in it">
              One value every
            </label>
            <select id="vp-step" value={form.step} disabled={!mayEdit} onChange={(e) => setForm({ ...form, step: e.target.value })}>
              {STEPS.map(([v, words]) => (
                <option key={v} value={v}>
                  {words}
                </option>
              ))}
              {form.step && !STEPS.some(([v]) => v === form.step) ? <option value={form.step}>{every(Number(form.step))}</option> : null}
            </select>
            <label
              htmlFor="vp-missing"
              data-tip="a usage quantity (energy, water, gas used in an interval) should leave the step empty: a reading carried from the step before counts use nobody measured. A level (a temperature, a power) can use its last reading for a while. Chosen for a new point by its class: under Energy Sensor or Usage Sensor, leave it empty"
            >
              When an input has no reading for a step
            </label>
            <select id="vp-missing" value={missing} disabled={!mayEdit} onChange={(e) => setForm({ ...form, missing: e.target.value as Missing })}>
              {MISSING.map(([v, words]) => (
                <option key={v} value={v}>
                  {words}
                </option>
              ))}
            </select>
            <label htmlFor="vp-formula">Formula</label>
            <div>
              <textarea
                id="vp-formula"
                ref={box}
                className="mono"
                rows={3}
                value={form.formula}
                disabled={!mayEdit}
                placeholder="[Meter A: Electric Power Sensor] + [Meter B: Electric Power Sensor]"
                onChange={(e) => {
                  setForm({ ...form, formula: e.target.value });
                  mark();
                }}
                onSelect={mark}
                onBlur={mark}
              />
              <div className="row" style={{ gap: 8 }}>
                <FindPicker
                  rows={pointRows}
                  groups={POINT_KINDS}
                  stay
                  disabled={!mayEdit || !form.owner}
                  label="add a point to the formula"
                  placeholder={form.owner ? "Add a point: type its name, its owner, what it is or its unit" : "Add a point: choose what it belongs to first"}
                  none={everyPoint ? "no point in this building matches" : `no point of ${ownerById.get(form.owner)?.name ?? "this owner"} matches: look in the whole building`}
                  onChoose={(p) => put(p.id)}
                  scope={
                    <>
                      <button type="button" className={"chip" + (everyPoint ? "" : " on")} disabled={own.length === 0} onMouseDown={(e) => e.preventDefault()} onClick={() => setWide(false)}>
                        Points of {ownerById.get(form.owner)?.name ?? "this owner"} <span className="muted">{own.length}</span>
                      </button>
                      <button type="button" className={"chip" + (everyPoint ? " on" : "")} onMouseDown={(e) => e.preventDefault()} onClick={() => setWide(true)}>
                        Whole building <span className="muted">{points.filter((p) => p.id !== form.id).length}</span>
                      </button>
                    </>
                  }
                />
              </div>
              <details className="vp-syntax">
                <summary className="muted">What a formula can use</summary>
                <ul>
                  <li>
                    Points in square brackets: <code>[Point name]</code> for one of its own, <code>[Owner: Point name]</code> for another's. The owner can be its name, its meter ID, or{" "}
                    <code>Name (Building)</code> when several share the name.
                  </li>
                  <li>
                    Numbers, <code>+ - * /</code> and parentheses; <code>abs(x)</code>, <code>min(a, b)</code>, <code>max(a, b)</code>.
                  </li>
                  <li>
                    <code>true</code>/<code>false</code> and <code>on</code>/<code>off</code> read as 1/0, and so does a true/false point.
                  </li>
                  <li>At most 12 points, however long their names; virtual points reading virtual points at most 5 deep. Nothing else: no comparisons, no if.</li>
                  <li>
                    Examples: <code>[Meter A: Energy] + [Meter B: Energy] - [Meter C: Energy]</code>, <code>max([Pump 1: Speed], [Pump 2: Speed]) / 100</code>
                  </li>
                </ul>
              </details>
            </div>
          </div>

          <div className="adjust-seen" aria-live="polite">
            {!form.owner ? (
              <span className="muted">Choose what it belongs to first: a point of the same owner is named by its name alone.</span>
            ) : !form.formula.trim() ? (
              <span className="muted">Name each point the value is made of in [square brackets], with arithmetic between them.</span>
            ) : !check ? (
              <span className="muted">Checking…</span>
            ) : check.problems.length ? (
              <span className="bad">{check.problems.map((p) => p[0].toUpperCase() + p.slice(1)).join(". ")}</span>
            ) : (
              <>
                <div>
                  Reads {check.inputs.map((i) => `${i.written && i.written.includes(":") ? i.written : `${i.owner}: ${i.name}`}${i.unit ? ` (${i.unit})` : ""}`).join(", ")}; one value every {every(check.step_s)}.
                </div>
                {check.inputs.some((i) => i.synced_every_s) ? (
                  <div className="muted" data-testid="vp-synced">
                    From a sync source:{" "}
                    {check.inputs
                      .filter((i) => i.synced_every_s)
                      .map((i) => `${i.name}, a sample about every ${every(i.synced_every_s!)}`)
                      .join("; ")}
                    . Suggested: one value every {every(check.suggested_step_s ?? check.step_s)}, to match the source.
                    {form.step && check.suggested_step_s && Number(form.step) !== check.suggested_step_s ? " A shorter step repeats values; a longer one skips samples." : ""} Steps worked out before late samples arrive are gaps at first, and are worked out again when the samples come.
                  </div>
                ) : null}
                {check.notes.map((n) => (
                  <div key={n} className="warn">
                    {n[0].toUpperCase() + n.slice(1)}.
                  </div>
                ))}
              </>
            )}
          </div>

          <div className="row" style={{ gap: 8 }}>
            <button className="small" disabled={!check?.ok || drawing} data-tip="work the formula out over the last day in the store and draw it, with its inputs beneath. Nothing is saved" onClick={() => void draw()}>
              {drawing ? "Drawing…" : "Draw it"}
            </button>
            {mayEdit ? (
              <button className="small primary" disabled={!usable || busy} onClick={save}>
                {form.id ? "Save" : "Make virtual point"}
              </button>
            ) : null}
            {canEdit && form.id ? (
              <button className="small danger" disabled={busy} onClick={remove}>
                Remove
              </button>
            ) : null}
          </div>
          {err ? <div className="err">{err}</div> : null}

          {drawn ? (
            drawn.ok && drawn.start && drawn.end ? (
              <div className="vp-drawn">
                <div className="muted">
                  {drawn.samples.toLocaleString()} values from {when(drawn.start)} to {when(drawn.end)}
                  {drawn.estimated ? `, ${drawn.estimated.toLocaleString()} of them from an estimated input` : ""}. Where an input has no value there is none.
                </div>
                <Line values={drawn.values} start={drawn.start} end={drawn.end} height={220} label={form.name || form.cls?.label || "The result"} unit={form.unit} />
                {drawn.inputs.map((i) => (
                  <Line key={i.id} values={i.values ?? []} start={drawn.start!} end={drawn.end!} height={90} label={`${i.owner}: ${i.name}`} unit={i.unit} />
                ))}
              </div>
            ) : (
              <div className="bad">{drawn.problems.map((p) => p[0].toUpperCase() + p.slice(1)).join(". ")}</div>
            )
          ) : null}
        </div>
      ) : topen ? (
        <div className="vt-side">
          <TemplateEdit
            key={topen}
            template={tsel}
            building={building}
            buildingName={buildingName ?? "this building"}
            canEdit={canEdit}
            onClose={() => setTopen(null)}
            onSaved={(id) => {
              setDrawn(null);
              if (id) setTopen(id);
            }}
            onDraw={(place, label, unit) => {
              setTdrawn({ label, unit });
              void drawFor(place.equipment_id, place.formula ?? "", place.point_id);
            }}
          />
          {drawing ? <div className="muted">Drawing…</div> : null}
          {err ? <div className="err">{err}</div> : null}
          {drawn && tdrawn ? (
            drawn.ok && drawn.start && drawn.end ? (
              <div className="panel vp-drawn">
                <div className="muted">
                  {drawn.samples.toLocaleString()} values from {when(drawn.start)} to {when(drawn.end)}. Where an input has no value there is none.
                </div>
                <Line values={drawn.values} start={drawn.start} end={drawn.end} height={220} label={tdrawn.label} unit={tdrawn.unit} />
                {drawn.inputs.map((i) => (
                  <Line key={i.id} values={i.values ?? []} start={drawn.start!} end={drawn.end!} height={90} label={`${i.owner}: ${i.name}`} unit={i.unit} />
                ))}
              </div>
            ) : (
              <div className="bad">{drawn.problems.map((p) => p[0].toUpperCase() + p.slice(1)).join(". ")}</div>
            )
          ) : null}
        </div>
      ) : null}
    </SplitPanes>
  );
}
