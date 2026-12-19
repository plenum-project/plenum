import { useEffect, useMemo, useRef, useState } from "react";
import FindPicker, { type FindRow } from "./FindPicker";
import ClassPicker from "./ClassPicker";
import UnitPicker from "./UnitPicker";
import { api, notifyChanged, type ClassOption, type Missing, type TemplateCheck, type TemplatePlace, type TemplatePoints, type TemplateResult, type VirtualTemplate } from "./api";

// Virtual point templates (0.22.1): a virtual point written once for a kind
// of equipment and made on every equipment of that kind. The list sits above
// the building's virtual points; the editor takes the right of the tab, where
// a template is written, read on the model as it is typed, and applied.
// Plenum makes no point by itself: Apply shows what each equipment would get
// and a person confirms.

// what a template's formula names a point by: its Brick class first, since a name can differ between equipment
const NAME_KINDS: [string, string][] = [
  ["class", "By what it is (Brick class)"],
  ["name", "By its name"],
];

const STEPS: [string, string][] = [
  ["", "as each point's inputs are sampled"],
  ["60", "1 minute"],
  ["300", "5 minutes"],
  ["900", "15 minutes"],
  ["1800", "30 minutes"],
  ["3600", "1 hour"],
  ["86400", "1 day"],
];
const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const plural = (n: number, one: string, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;
const where = (p: TemplatePlace, all: boolean) => (all && p.building ? `${p.building} / ${p.equipment}` : p.equipment);

export function TemplateList({ templates, open, selected, canEdit, onNew }: { templates: VirtualTemplate[]; open: (t: VirtualTemplate) => void; selected: string | null; canEdit: boolean; onNew: () => void }) {
  return (
    <>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }} data-tip="a virtual point written once for a kind of equipment, and made on every equipment of that kind. A template serves every building">
          Templates
        </h3>
        {canEdit ? (
          <button className="small" data-tip="one formula for every equipment of a kind: the temperature difference across every air handler" onClick={onNew}>
            New template
          </button>
        ) : null}
      </div>
      {templates.length ? (
        <table className="thin points-all vp-templates">
          <thead>
            <tr>
              <th>Template</th>
              <th>For every</th>
              <th>Formula</th>
              <th data-tip="points it has made, in every building, and how many more equipment can have its point now: open the template and Apply">Points</th>
            </tr>
          </thead>
          <tbody>
            {templates.map((t) => (
              <tr key={t.id} className={selected === t.id ? "sel" : ""} onClick={() => open(t)}>
                <td>
                  <a className="link">{t.name}</a>
                </td>
                <td>{t.for_label}</td>
                <td className="mono vp-formula">{t.formula}</td>
                <td>
                  {t.made} made
                  {t.could ? (
                    <div>
                      <span className="pill advisory">{t.could} more can</span>
                    </div>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="muted" style={{ margin: "6px 0 14px" }}>
          No templates yet. A template makes the same virtual point on every equipment of a kind, from one formula.
        </div>
      )}
    </>
  );
}

type Form = { name: string; forCls: ClassOption | null; cls: ClassOption | null; pointName: string; unit: string; step: string; formula: string; missing: Missing | "" };

// what each point does when an input has no reading for a step (0.45.2); "": as its class suggests
const MISSING: [Missing | "", string][] = [
  ["", "as the point's class suggests (usage and energy: leave it empty)"],
  ["carry", "use its last reading (levels such as temperature or power)"],
  ["gap", "leave the step empty (usage such as energy, water, gas)"],
];

export function TemplateEdit({
  template,
  building,
  buildingName,
  canEdit,
  onClose,
  onSaved,
  onDraw,
}: {
  template: VirtualTemplate | null; // null: a new one
  building: string;
  buildingName: string;
  canEdit: boolean;
  onClose: () => void;
  onSaved: (id: string | null) => void;
  onDraw?: (place: TemplatePlace, label: string, unit: string) => void;
}) {
  const start = (): Form => ({
    name: template?.name ?? "",
    forCls: template ? { curie: template.for_class, label: template.for_label, parent: null } : null,
    cls: template ? { curie: template.brick_class, label: template.class_label, parent: null } : null,
    pointName: template?.point_name ?? "",
    unit: template?.unit ?? "",
    step: template?.step_s ? String(template.step_s) : "",
    formula: template?.formula ?? "",
    missing: template?.missing ?? "",
  });
  const [form, setForm] = useState<Form>(start);
  const [check, setCheck] = useState<TemplateCheck | null>(null);
  const [plan, setPlan] = useState<TemplateResult | null>(null);
  const [everywhere, setEverywhere] = useState(!building); // no building chosen: all of them
  const [off, setOff] = useState<Set<string>>(new Set());
  const [said, setSaid] = useState<TemplateResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // what the formula can name: the classes and names of the points this kind of equipment has
  const [names, setNames] = useState<TemplatePoints | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const caret = useRef<[number, number] | null>(null);
  const forCurie = form.forCls?.curie;
  useEffect(() => {
    setNames(null);
    if (!forCurie) return;
    let live = true;
    api
      .templatePoints(forCurie)
      .then((r) => live && setNames(r))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [forCurie]);
  const nameRows = useMemo<FindRow[]>(
    () =>
      (names?.points ?? []).map((p) => ({
        id: `${p.what}:${p.text}`,
        name: p.text,
        group: p.what,
        detail: p.several ? `${p.several} have more than one` : "",
        end: [p.units.join(", "), `on ${p.on} of ${names?.equipment ?? 0}`].filter(Boolean).join(" · "),
        dim: p.on === 0,
        hay: p.units.join(" "),
      })),
    [names],
  );
  const mark = () => {
    const el = box.current;
    if (el) caret.current = [el.selectionStart, el.selectionEnd];
  };
  function put(text: string) {
    const ref = `[${text}]`;
    const [at, end] = caret.current ?? [form.formula.length, form.formula.length];
    setForm({ ...form, formula: form.formula.slice(0, at) + ref + form.formula.slice(end) });
    caret.current = [at + ref.length, at + ref.length];
  }

  useEffect(() => {
    setForm(start());
    caret.current = null;
    setPlan(null);
    setSaid(null);
    setErr(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [template?.id]);

  // the formula is read on the model as it is typed
  const asked = JSON.stringify([form.forCls?.curie, form.formula, form.pointName, form.cls?.label, template?.id]);
  useEffect(() => {
    if (!form.forCls || !form.formula.trim()) return setCheck(null);
    let live = true;
    const t = setTimeout(() => {
      api
        .checkTemplate({ for_class: form.forCls!.curie, formula: form.formula, point_name: form.pointName.trim() || form.cls?.label || "", template: template?.id ?? null })
        .then((r) => live && setCheck(r))
        .catch((e) => live && setCheck({ ok: false, problems: [(e as Error).message], places: [], formula: null }));
    }, 300);
    return () => {
      live = false;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked]);

  const body = () => ({
    name: form.name.trim(),
    for_class: form.forCls!.curie,
    brick_class: form.cls!.curie,
    point_name: form.pointName.trim(),
    unit: form.unit,
    formula: form.formula,
    step_s: form.step ? Number(form.step) : 0,
    ...(form.missing ? { missing: form.missing } : {}),
  });
  const changed =
    !template ||
    form.name.trim() !== template.name ||
    form.forCls?.curie !== template.for_class ||
    form.cls?.curie !== template.brick_class ||
    (form.pointName.trim() || form.cls?.label) !== template.point_name ||
    form.unit !== (template.unit ?? "") ||
    form.step !== (template.step_s ? String(template.step_s) : "") ||
    (form.missing || "carry") !== (template.missing ?? "carry") ||
    (check?.formula ?? form.formula) !== template.formula;
  const usable = !!form.name.trim() && !!form.forCls && !!form.cls && !!check?.ok;

  async function run(fn: () => Promise<TemplateResult>, then: (r: TemplateResult) => void) {
    setBusy(true);
    setErr(null);
    try {
      const r = await fn();
      if (r.problems.length) return setErr(r.problems.map(cap).join(". "));
      then(r);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!usable) return;
    if (!template) {
      await run(
        () => api.makeTemplate(body()),
        (r) => {
          notifyChanged();
          onSaved(r.template?.id ?? null);
        },
      );
      return;
    }
    // what it does to the points it made is seen before it is done
    setBusy(true);
    setErr(null);
    try {
      const dry = await api.setTemplate(template.id, body(), false);
      if (dry.problems.length) return setErr(dry.problems.map(cap).join(". "));
      const n = dry.counts.changed ?? 0;
      const kept = dry.counts.kept ?? 0;
      if (n || kept) {
        const words =
          `Save this change? ${n ? `It changes ${plural(n, "point")} the template made. Each that is published is held until its building's points are published again, and its whole history is then worked out again.` : ""}` +
          (kept ? ` ${plural(kept, "point")} cannot follow the new formula and ${kept === 1 ? "stays" : "stay"} as before.` : "");
        if (!window.confirm(words)) return;
      }
      const r = await api.setTemplate(template.id, body());
      if (r.problems.length) return setErr(r.problems.map(cap).join(". "));
      setSaid(r);
      notifyChanged();
      onSaved(template.id);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function look(all = everywhere) {
    if (!template) return;
    setSaid(null);
    void run(
      () => api.applyTemplate(template.id, { building: all ? null : building || null, commit: false }),
      (r) => {
        setPlan(r);
        setOff(new Set());
      },
    );
  }
  function make() {
    if (!template || !plan) return;
    const only = plan.places.filter((p) => p.state === "will" && !off.has(p.equipment_id)).map((p) => p.equipment_id);
    if (!only.length) return;
    if (!window.confirm(`Make ${template.point_name} on ${plural(only.length, "equipment", "equipment")}? The points are worked out once their building's points are published.`)) return;
    void run(
      () => api.applyTemplate(template.id, { building: everywhere ? null : building || null, only, commit: true }),
      (r) => {
        setPlan(null);
        setSaid(r);
        notifyChanged();
        onSaved(template.id);
      },
    );
  }
  function remove() {
    if (!template) return;
    if (!window.confirm(`Remove the template ${template.name}?${template.made ? ` The ${plural(template.made, "point")} it made stay as ordinary virtual points unless you choose otherwise next.` : ""}`)) return;
    const too = template.made > 0 && window.confirm(`Also remove the ${plural(template.made, "point")} it made? OK removes them from the model (their samples stay in the store). Cancel keeps them as ordinary virtual points.`);
    void run(
      () => api.removeTemplate(template.id, too),
      () => {
        notifyChanged();
        onSaved(null);
        onClose();
      },
    );
  }

  const places = check?.places ?? [];
  const can = places.filter((p) => p.state !== "cannot");
  const cannot = places.filter((p) => p.state === "cannot");
  const first = can.find((p) => p.formula && p.building_id === building) ?? can.find((p) => p.formula);
  const will = plan?.places.filter((p) => p.state === "will") ?? [];
  const planCannot = plan?.places.filter((p) => p.state === "cannot") ?? [];

  return (
    <div className="panel vp-edit">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>{template ? `Template: ${template.name}` : "New template"}</h3>
        <button className="small" onClick={onClose}>
          Close
        </button>
      </div>
      {template ? (
        <div className="muted">
          {plural(template.made, "point")} made{template.could ? `, ${template.could} more equipment can have it` : ""}
          {template.cannot ? `, ${template.cannot} cannot` : ""}. In every building.
        </div>
      ) : (
        <div className="muted">One formula for every equipment of a kind. Saving a template makes no point: Apply does, after you have seen where.</div>
      )}
      <div className="editform vp-form">
        <label htmlFor="vt-name">Template name</label>
        <input id="vt-name" value={form.name} disabled={!canEdit} placeholder="Air handler temperature difference" onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <label data-tip="the kind of equipment it is for. Kinds under it are taken in: Air Handling Unit takes in every kind of air handler. A meter is equipment too">For every</label>
        <ClassPicker kind="Equipment" value={form.forCls} placeholder="type to find a kind of equipment" onChange={(c) => setForm({ ...form, forCls: c })} />
        <label>It makes a</label>
        <ClassPicker kind="Point" value={form.cls} placeholder="type to find a Brick point name" onChange={(c) => setForm({ ...form, cls: c })} />
        <label htmlFor="vt-pname">Named</label>
        <input id="vt-pname" value={form.pointName} disabled={!canEdit} placeholder={form.cls?.label ?? "the point's name on each equipment"} onChange={(e) => setForm({ ...form, pointName: e.target.value })} />
        <label>Unit</label>
        <span data-tip="the unit of the result. Plenum does not convert inside a formula">
          <UnitPicker value={form.unit} placeholder="the unit of the result" onChange={(u) => setForm({ ...form, unit: u })} />
        </span>
        <label htmlFor="vt-step">One value every</label>
        <select id="vt-step" value={form.step} disabled={!canEdit} onChange={(e) => setForm({ ...form, step: e.target.value })}>
          {STEPS.map(([v, words]) => (
            <option key={v} value={v}>
              {words}
            </option>
          ))}
          {form.step && !STEPS.some(([v]) => v === form.step) ? <option value={form.step}>{form.step} s</option> : null}
        </select>
        <label htmlFor="vt-missing" data-tip="a usage quantity (energy, water, gas used in an interval) should leave the step empty: a reading carried from the step before counts use nobody measured">
          When an input has no reading for a step
        </label>
        <select id="vt-missing" value={form.missing} disabled={!canEdit} onChange={(e) => setForm({ ...form, missing: e.target.value as Missing | "" })}>
          {MISSING.filter(([v]) => v || !template).map(([v, words]) => (
            <option key={v} value={v}>
              {words}
            </option>
          ))}
        </select>
        <label htmlFor="vt-formula">Formula</label>
        <div>
          <textarea
            id="vt-formula"
            className="mono"
            rows={3}
            value={form.formula}
            disabled={!canEdit}
            placeholder="[Return Air Temperature Sensor] - [Supply Air Temperature Sensor]"
            ref={box}
            onChange={(e) => {
              setForm({ ...form, formula: e.target.value });
              mark();
            }}
            onSelect={mark}
            onBlur={mark}
          />
          <FindPicker
            rows={nameRows}
            groups={NAME_KINDS}
            stay
            disabled={!canEdit || !form.forCls}
            label="add a point to the formula"
            placeholder={form.forCls ? `Add a point: type what it is, its name or its unit` : "Add a point: choose what the template is for first"}
            none={names && !names.equipment ? `there is no ${form.forCls?.label ?? "equipment of this kind"} in the model yet: write the names by hand` : names ? "no point of this kind of equipment matches" : "…"}
            onChoose={(r) => put(r.name)}
          />
          <div className="muted">
            Name each point by what it is, in [square brackets]: a point's name, or its Brick class. It is read on each equipment's own points. + - * / ( ) abs( ) min( , ) max( , )
          </div>
        </div>
      </div>

      <div className="adjust-seen" aria-live="polite">
        {!form.forCls ? (
          <span className="muted">Choose the kind of equipment first.</span>
        ) : !form.formula.trim() ? (
          <span className="muted">Write the formula: it is read on every {form.forCls.label} as you type.</span>
        ) : !check ? (
          <span className="muted">Checking…</span>
        ) : check.problems.length ? (
          <span className="bad">{check.problems.map(cap).join(". ")}</span>
        ) : !places.length ? (
          <span className="warn">There is no {check.for_label} in the model yet. The template can be saved and applied later.</span>
        ) : (
          <>
            <div>
              {can.length} of {plural(places.length, check.for_label ?? "equipment", check.for_label ?? "equipment")} can have it{cannot.length ? `; ${cannot.length} cannot:` : "."}
            </div>
            {cannot.length ? (
              <ul className="plain vt-cannot">
                {cannot.slice(0, 8).map((p) => (
                  <li key={p.equipment_id}>
                    <b>{where(p, true)}</b>: {p.why}
                  </li>
                ))}
                {cannot.length > 8 ? <li className="muted">and {cannot.length - 8} more: Apply lists them all</li> : null}
              </ul>
            ) : null}
          </>
        )}
      </div>

      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        {onDraw && first ? (
          <button className="small" disabled={!check?.ok} data-tip={`work the formula out for ${first.equipment} over the last day in the store and draw it, with its inputs beneath. Nothing is saved`} onClick={() => onDraw(first, `${first.equipment}: ${form.pointName.trim() || form.cls?.label || "the result"}`, form.unit)}>
            Draw it for {first.equipment}
          </button>
        ) : null}
        {canEdit ? (
          <button className="small primary" disabled={!usable || !changed || busy} onClick={() => void save()}>
            {template ? "Save" : "Save template"}
          </button>
        ) : null}
        {canEdit && template ? (
          <button className="small" disabled={busy || changed} data-tip={changed ? "save the change first" : "see which equipment would get the point, then make them"} onClick={() => look()}>
            Apply…
          </button>
        ) : null}
        {canEdit && template ? (
          <button className="small danger" disabled={busy} onClick={remove}>
            Remove
          </button>
        ) : null}
      </div>
      {err ? <div className="err">{err}</div> : null}

      {said ? (
        <div className="vt-plan">
          <b>
            {said.counts.will ? `${plural(said.counts.will, "point")} made. ` : ""}
            {said.counts.changed ? `${plural(said.counts.changed, "point")} changed. ` : ""}
            {said.counts.kept ? `${plural(said.counts.kept, "point")} kept as before. ` : ""}
            {!said.counts.will && !said.counts.changed && !said.counts.kept ? "Saved. " : ""}
          </b>
          {said.counts.will ? <span>Publish the building's points to have them worked out.</span> : null}
          {said.places.filter((p) => p.state === "kept").length ? (
            <ul className="plain vt-cannot">
              {said.places
                .filter((p) => p.state === "kept")
                .map((p) => (
                  <li key={p.equipment_id}>
                    <b>{where(p, true)}</b>: {p.why}
                  </li>
                ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {plan && template ? (
        <div className="vt-plan">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <b>
              Apply {template.name} in {everywhere ? "every building" : buildingName}
            </b>
            {building ? (
              <label className="muted">
                <input
                  type="checkbox"
                  checked={everywhere}
                  onChange={(e) => {
                    setEverywhere(e.target.checked);
                    look(e.target.checked);
                  }}
                />{" "}
                every building
              </label>
            ) : null}
          </div>
          {plan.notes.map((n) => (
            <div key={n} className="muted">
              {cap(n)}.
            </div>
          ))}
          {will.length ? (
            <>
              <div>Will get {template.point_name} ({plural(will.length - will.filter((p) => off.has(p.equipment_id)).length, "equipment", "equipment")}):</div>
              <ul className="plain vt-will">
                {will.map((p) => (
                  <li key={p.equipment_id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={!off.has(p.equipment_id)}
                        onChange={(e) => {
                          const next = new Set(off);
                          if (e.target.checked) next.delete(p.equipment_id);
                          else next.add(p.equipment_id);
                          setOff(next);
                        }}
                      />{" "}
                      <b>{where(p, everywhere)}</b> <span className="mono vp-formula">{p.formula}</span>
                    </label>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
          {plan.counts.has ? <div className="muted">{plural(plan.counts.has, "equipment", "equipment")} already {plan.counts.has === 1 ? "has" : "have"} it.</div> : null}
          {planCannot.length ? (
            <>
              <div>Cannot have it ({planCannot.length}). Fix these in the model, then apply again:</div>
              <ul className="plain vt-cannot">
                {planCannot.map((p) => (
                  <li key={p.equipment_id}>
                    <b>{where(p, everywhere)}</b>: {p.why}
                  </li>
                ))}
              </ul>
            </>
          ) : null}
          <div className="row" style={{ gap: 8 }}>
            <button className="small primary" disabled={busy || will.every((p) => off.has(p.equipment_id))} onClick={make}>
              Make {plural(will.filter((p) => !off.has(p.equipment_id)).length, "point")}
            </button>
            <button className="small" onClick={() => setPlan(null)}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
