import { useEffect, useState } from "react";
import { trendsLink } from "./trendsLink";
import PointHistory from "./PointHistory";
import HistorianId from "./HistorianId";
import { Link } from "react-router-dom";
import { CHANGED, api, notifyChanged, type ClassOption, type EditResult, type MechRef, type Node } from "./api";
import ClassPicker from "./ClassPicker";
import UnitPicker from "./UnitPicker";
import { ClassIcon } from "./icons";

// A model point and everything it has (0.21.0: moved here from Mechanical,
// for the Data integration page). What it is, its qualifier, its unit, where
// it is and how its number is made from what the device sends can be
// changed; where it is read from cannot: that is the device's.

type AdjustForm = { how: "none" | "multiply" | "divide"; by: string; add: string; convert: boolean; from: string; to: string };

const num = (s: string) => (s.trim() === "" || !isFinite(Number(s)) ? null : Number(s));

function formOf(n: Node): AdjustForm {
  const a = n.point?.adjust;
  return {
    how: a?.divide != null ? "divide" : a?.multiply != null ? "multiply" : "none",
    by: String(a?.divide ?? a?.multiply ?? ""),
    add: a?.add != null ? String(a.add) : "",
    convert: a?.convert_from != null,
    from: a?.convert_from ?? n.point?.source_unit ?? "",
    to: n.point?.unit ?? "",
  };
}

// the form as the adjust call wants it: every part said, so one that was
// taken away is taken away
function bodyOf(f: AdjustForm) {
  const by = num(f.by);
  return {
    multiply: f.how === "multiply" && by != null ? by : 1,
    divide: f.how === "divide" && by != null ? by : 1,
    add: num(f.add) ?? 0,
    convert_from: f.convert ? f.from : "",
    ...(f.convert && f.to ? { convert_to: f.to } : {}),
  };
}

export default function PointDetail({
  id,
  canEdit,
  rooms,
  onClose,
  changeAt,
}: {
  id: string;
  canEdit: boolean;
  changeAt?: string; // where it can be changed, when not here (Mechanical shows it to read)
  rooms: MechRef[]; // the rooms its equipment serves: where its sensor may be
  onClose: () => void; // back to what owns it; also when the point is gone
}) {
  const [n, setN] = useState<Node | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [naming, setNaming] = useState<null | { cls: ClassOption | null; qualifier: string }>(null);
  const [adj, setAdj] = useState<AdjustForm | null>(null); // the Adjust form, when open
  const [seen, setSeen] = useState<null | { reads: unknown; was: unknown; sent: unknown; unit: unknown; problem: string | null }>(null);

  useEffect(() => {
    let live = true;
    const load = () =>
      api
        .tree(id, 0, false, false)
        .then((r) => {
          if (!live) return;
          const node = r.roots[0];
          if (node?.kind === "point") setN(node);
          else onClose(); // it was removed
        })
        .catch(() => live && onClose());
    void load();
    window.addEventListener(CHANGED, load);
    return () => {
      live = false;
      window.removeEventListener(CHANGED, load);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  useEffect(() => {
    setNaming(null);
    setAdj(null);
    setErr(null);
  }, [id]);

  // what the latest sample would read under the form as it stands
  const asked = adj ? JSON.stringify(bodyOf(adj)) : "";
  useEffect(() => {
    if (!adj) return setSeen(null);
    let live = true;
    const t = setTimeout(() => {
      api
        .adjustPoint(id, bodyOf(adj), false)
        .then((r) => {
          if (!live) return;
          const nothing = r.problems.length === 1 && r.problems[0] === "nothing to change";
          setSeen({
            reads: r.after.reads,
            was: r.before.reads,
            sent: r.after.device_sent,
            unit: r.after.unit,
            problem: r.problems.length && !nothing ? r.problems.join("; ") : null,
          });
        })
        .catch((e) => live && setSeen({ reads: null, was: null, sent: null, unit: null, problem: (e as Error).message }));
    }, 250);
    return () => {
      live = false;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, asked]);

  async function run(fn: () => Promise<EditResult>, then?: () => void) {
    setBusy(true);
    setErr(null);
    try {
      const r = await fn();
      if (r.problems.length) return setErr(r.problems.join("; "));
      then?.();
      notifyChanged();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const p = n?.point;
  if (!n || !p) return null;
  const label = p.class_label ?? n.name;
  const qualifier = n.name.toLowerCase().startsWith(label.toLowerCase() + " ") ? n.name.slice(label.length).trim() : "";
  const owner = p.owner ?? "";
  const at = p.located_in_id ?? "";
  const newName = naming?.cls ? `${naming.cls.label} ${naming.qualifier.trim()}`.trim() : "";
  const changed = adj ? asked !== JSON.stringify(bodyOf(formOf(n))) : false;
  return (
    <div className="panel">
      <div className="detail point-detail">
        <h2>
          <ClassIcon curie="brick:Point" kind="point" size={18} /> {n.name}
        </h2>
        <div className="muted">
          point of{" "}
          <a
            href="#"
            data-tip={`back to ${owner}`}
            onClick={(e) => {
              e.preventDefault();
              onClose();
            }}
          >
            {owner}
          </a>
        </div>
        <div>
          <Link className="small" to={trendsLink(id)} data-tip="its samples over the last 7 days, as a chart or a table">
            Open in Trends
          </Link>
        </div>
        {changeAt ? (
          <div>
            <Link className="small" to={changeAt} data-tip="its name, unit and value are changed there">
              Change it on Data integration
            </Link>
          </div>
        ) : null}
        {err ? <div className="error">{err}</div> : null}

        <h3>Name</h3>
        {naming ? (
          <form
            className="editform row"
            onSubmit={(e) => {
              e.preventDefault();
              if (!naming.cls || newName === n.name) return;
              void run(
                () =>
                  api.setPoint(n.id, {
                    ...(naming.cls!.curie !== n.curie ? { brick_class: naming.cls!.curie } : {}),
                    ...(naming.qualifier.trim() !== qualifier ? { qualifier: naming.qualifier.trim() } : {}),
                  }),
                () => setNaming(null),
              );
            }}
          >
            <ClassPicker kind="Point" value={naming.cls} placeholder="type to find a name" autoFocus onChange={(cls) => setNaming({ ...naming, cls })} />
            <input
              className="qualifier"
              value={naming.qualifier}
              placeholder="qualifier"
              aria-label="qualifier"
              data-tip="only to tell two of the same apart: North, 2"
              onChange={(e) => setNaming({ ...naming, qualifier: e.target.value })}
            />
            <button className="primary" disabled={busy || !naming.cls || newName === n.name}>Save</button>
            <button type="button" onClick={() => setNaming(null)}>Cancel</button>
          </form>
        ) : (
          <div className="row" style={{ gap: 8 }}>
            <span data-tip={n.curie}>{label}</span>
            {qualifier ? <span className="pill" data-tip="qualifier">{qualifier}</span> : null}
            {canEdit ? (
              <button
                className="small"
                disabled={busy}
                data-tip="what it is, from Brick's list, and its qualifier"
                onClick={() => setNaming({ cls: { curie: n.curie, label, parent: null }, qualifier })}
              >
                Change name…
              </button>
            ) : null}
          </div>
        )}

        <h3>Unit</h3>
        <div className="row" style={{ gap: 8 }}>
          {canEdit ? (
            <span data-tip="a label only: it does not convert the value. To convert, use Adjust value below">
              <UnitPicker
                key={n.id}
                value={p.unit ?? ""}
                onChange={(u) => {
                  if (u === (p.unit ?? "") || (u === "" && p.unit_origin === "source")) return;
                  void run(() => api.setPoint(n.id, { unit: u }));
                }}
              />
            </span>
          ) : (
            <span>{p.unit ?? <span className="muted">none</span>}</span>
          )}
          <span className="muted small">{p.unit_origin === "operator" ? "set here" : p.unit ? (p.synced ? "from the source" : "from the device") : p.synced ? "the source reports none" : "the device reports none"}</span>
          {canEdit && p.unit_origin === "operator" && !p.adjust?.convert_from ? (
            <button
              className="small"
              disabled={busy}
              data-tip={`go back to what the device reports: ${p.source_unit ?? "no unit"}`}
              onClick={() => void run(() => api.setPoint(n.id, { unit: "" }))}
            >
              Use the device's
            </button>
          ) : null}
        </div>

        {p.kind === "number" ? (
          <>
            <h3>Totalized</h3>
            <div className="row" style={{ gap: 8 }}>
              <label className="row" style={{ gap: 6 }}>
                <input
                  type="checkbox"
                  checked={p.totalized === true}
                  disabled={busy || !canEdit}
                  onChange={(e) => {
                    const on = e.target.checked;
                    void run(() => api.setPoint(n.id, { totalized: on }));
                  }}
                />
                Running total
              </label>
              <span
                className="muted small"
                data-tip={p.totalized === null ? "an energy or usage point that no device sends can be either: say which" : p.totalized_from === "point" ? undefined : "an energy or usage point read from a device is a running total; a point of any other kind is not, until you tick it"}
              >
                {p.totalized === null ? "Not decided yet" : p.totalized_from === "point" ? "set here" : "the default"}
              </span>
              {canEdit && p.totalized === null ? (
                <button
                  className="small"
                  disabled={busy}
                  data-tip="each sample is an amount for its interval"
                  onClick={() => void run(() => api.setPoint(n.id, { totalized: false }))}
                >
                  Not a running total
                </button>
              ) : null}
              {canEdit && p.totalized_from === "point" ? (
                <button
                  className="small"
                  disabled={busy}
                  data-tip="let its class and where it comes from decide"
                  onClick={() => void run(() => api.setPoint(n.id, { totalized: "default" }))}
                >
                  Use the default
                </button>
              ) : null}
            </div>
            <div className="muted small">A running total, like a meter's dial. Readers subtract to get usage.</div>
          </>
        ) : null}

        {p.formula ? (
          <>
            <h3 data-tip="a virtual point: Plenum works its value out from other points">Worked out from</h3>
            <div className="mono">{p.formula}</div>
            <div className="muted">A virtual point. Its formula is changed on Data integration, Virtual points.</div>
          </>
        ) : p.kind === "number" ? (
          <>
            <h3 data-tip="how its number is made from what the device sends">Value</h3>
            {adj ? (
              <form
                className="editform adjust-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!changed || seen?.problem) return;
                  void run(
                    () => api.adjustPoint(n.id, bodyOf(adj), true),
                    () => setAdj(null),
                  );
                }}
              >
                <div className="row" style={{ gap: 8 }}>
                  <select value={adj.how} aria-label="multiply or divide" onChange={(e) => setAdj({ ...adj, how: e.target.value as AdjustForm["how"] })}>
                    <option value="none">As the device sends it</option>
                    <option value="divide">Divide by</option>
                    <option value="multiply">Multiply by</option>
                  </select>
                  {adj.how !== "none" ? (
                    <input
                      className="qualifier"
                      inputMode="decimal"
                      value={adj.by}
                      placeholder="10"
                      aria-label={adj.how === "divide" ? "divide by" : "multiply by"}
                      autoFocus
                      onChange={(e) => setAdj({ ...adj, by: e.target.value })}
                    />
                  ) : null}
                  <span className="muted">then add</span>
                  <input
                    className="qualifier"
                    inputMode="decimal"
                    value={adj.add}
                    placeholder="0"
                    aria-label="then add"
                    data-tip="a number added after; a minus sign takes it away"
                    onChange={(e) => setAdj({ ...adj, add: e.target.value })}
                  />
                </div>
                <div className="row" style={{ gap: 8 }}>
                  <label className="row" style={{ gap: 6 }} data-tip="the device's value is in one unit and is to be kept in another">
                    <input type="checkbox" checked={adj.convert} onChange={(e) => setAdj({ ...adj, convert: e.target.checked })} />
                    Convert from
                  </label>
                  {adj.convert ? (
                    <>
                      <UnitPicker value={adj.from} placeholder="the device's unit" onChange={(u) => setAdj({ ...adj, from: u })} />
                      <span className="muted">to</span>
                      <span data-tip="the unit to keep it in: it becomes the point's unit">
                        <UnitPicker value={adj.to} placeholder="the unit to keep" onChange={(u) => setAdj({ ...adj, to: u })} />
                      </span>
                    </>
                  ) : null}
                </div>
                <div className="adjust-seen" aria-live="polite">
                  {seen?.problem ? (
                    <span className="error">{seen.problem}</span>
                  ) : seen && seen.sent != null ? (
                    <>
                      The device last sent <b>{String(seen.sent)}</b>. It reads{" "}
                      <b>
                        {String(seen.was)} {p.unit ?? ""}
                      </b>{" "}
                      now
                      {changed ? (
                        <>
                          {" "}
                          and would read{" "}
                          <b>
                            {String(seen.reads)} {String(seen.unit ?? "")}
                          </b>
                        </>
                      ) : null}
                      .
                    </>
                  ) : (
                    <span className="muted">No sample yet to show it on.</span>
                  )}
                </div>
                <div className="row" style={{ gap: 8 }}>
                  <button className="primary" disabled={busy || !changed || !!seen?.problem}>
                    Save
                  </button>
                  <button type="button" onClick={() => setAdj(null)}>
                    Cancel
                  </button>
                </div>
                {p.topic ? (
                  <div className="muted small">
                    If this building is streaming, the point is held from the data foundation until its points are published again. Samples already there stay as
                    they were sent.
                  </div>
                ) : null}
              </form>
            ) : (
              <div className="row" style={{ gap: 8 }}>
                <span>{p.adjust ? p.adjust.words : <span className="muted">{p.synced ? "as the source sends it" : "as the device sends it"}</span>}</span>
                {canEdit ? (
                  <button className="small" disabled={busy} data-tip="divide by 10, add an offset, or convert °F to °C" onClick={() => setAdj(formOf(n))}>
                    Adjust value…
                  </button>
                ) : null}
              </div>
            )}
            <PointHistory id={n.id} canEdit={canEdit} />
          </>
        ) : null}

        {p.equipment ? (
          <>
            <h3>Located in</h3>
            <div className="row" style={{ gap: 8 }}>
              {rooms.length || at ? (
                <select
                  className="small"
                  value={at}
                  disabled={busy || !canEdit}
                  aria-label={`where ${n.name} is`}
                  data-tip={`where it physically is: the room the sensor is in. ${owner} still owns it`}
                  onChange={(e) => void run(() => api.setPointLocation(n.id, e.target.value || null))}
                >
                  <option value="">Located in…</option>
                  {at && !rooms.some((r) => r.id === at) ? <option value={at}>{p.located_in}</option> : null}
                  {rooms.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="muted">not set</span>
              )}
            </div>
          </>
        ) : null}

        <h3>Read from</h3>
        <table>
          <tbody>
            {p.data_source ? (
              <tr>
                <th data-tip={p.synced ? "the sync source that sends its samples" : "the node that reads its device"}>Data source</th>
                <td>
                  {p.data_source}
                  {p.synced ? <span className="muted"> · sync source</span> : null}
                </td>
              </tr>
            ) : null}
            <tr>
              <th>{p.synced ? "Site" : "Device"}</th>
              <td>{p.connection ?? <span className="muted">none</span>}</td>
            </tr>
            <tr>
              <th>{p.synced ? "Name at the source" : "Name on the device"}</th>
              <td>
                {p.source_name ?? ""}
                {p.object ? (
                  <span className="pill obj" data-tip={`the object on the device: ${p.external_id ?? ""}`}>
                    {p.object}
                  </span>
                ) : null}
              </td>
            </tr>
            <tr>
              <th>{p.synced ? "Unit at the source" : "Unit on the device"}</th>
              <td>
                {p.source_unit ?? <span className="muted">none</span>}
                {p.source_unit_raw && p.source_unit_raw !== p.source_unit ? <span className="muted"> ({p.source_unit_raw})</span> : null}
              </td>
            </tr>
            <tr>
              <th>Kind</th>
              <td>
                {p.kind}
                {p.writable ? " · writable" : ""}
              </td>
            </tr>
            <tr>
              <th>Topic</th>
              <td className="mono">{p.topic ?? ""}</td>
            </tr>
            <tr>
              <th>Sampling</th>
              <td>
                <span className={"pill " + (p.sampling === "ok" ? "ok" : p.sampling === "stale" ? "bad" : "")}>
                  {p.sampling === "ok" ? "sampling" : p.sampling === "synced" ? "synced" : p.sampling === "stale" ? "not sampling" : p.sampling === "never" ? "no samples yet" : p.sampling === "disabled" ? "device disabled" : p.formula ? "worked out" : "not bound"}
                </span>{" "}
                <span className="muted">{p.sampling_why.replace(/^(sampling, |not sampling: |no samples yet |not bound to a device$|sent by its source; (?=no samples yet$))/, "")}</span>
              </td>
            </tr>
            {p.kept ? (
              <tr>
                <th data-tip="which of its samples go to the data foundation, by the sampling rules (Settings). Plenum itself holds every sample">Kept in the store</th>
                <td>
                  {p.kept}
                  {p.kept_by ? (
                    <span className="muted">
                      {" "}
                      · {p.kept_default ? "the default for" : "the rule for"} {p.kept_by}
                    </span>
                  ) : null}
                </td>
              </tr>
            ) : null}
            <tr>
              <th data-tip="the oldest sample Plenum still keeps for it">History from</th>
              <td>{p.first_ts ? new Date(p.first_ts).toLocaleString() : <span className="muted">no samples yet</span>}</td>
            </tr>
            <tr>
              <th>Last sample</th>
              <td>
                {p.last_value ?? <span className="muted">no samples yet</span>}
                {p.last_value != null && p.unit ? ` ${p.unit}` : ""}
                {p.adjust && p.last_raw != null ? <span className="muted" data-tip="as the device sent it, before the adjustment"> · sent as {p.last_raw}</span> : null}
                {p.last_ts ? <span className="muted"> · {new Date(p.last_ts).toLocaleString()}</span> : null}
              </td>
            </tr>
          </tbody>
        </table>

        {/* what a row of imported history finds the point by (0.30.8) */}
        <HistorianId id={n.id} value={p.historian_id ?? null} canEdit={canEdit} busy={busy} run={(fn) => run(fn)} what="point" />

        {canEdit ? (
          <div className="row" style={{ marginTop: 12 }}>
            <button
              className="small"
              disabled={busy}
              data-tip={`take it off ${owner}; it stays on its device`}
              onClick={() => void run(() => api.bindEdit({ action: "unbind", point: n.id, commit: true }) as unknown as Promise<EditResult>, onClose)}
            >
              Unbind
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
