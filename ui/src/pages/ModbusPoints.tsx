import { useEffect, useRef, useState } from "react";
import UnitPicker from "../UnitPicker";
import { api, notifyChanged, type Connection, type ModbusPoint, type ModbusReadResult, type ModbusReading, type ModbusTemplate } from "../api";
import { Empty, Loading } from "../States";

// Modbus points (decisions 2026-11-09, 0.7.0). A Modbus device cannot list
// its registers, so its points are built here, one at a time — and every
// change to a point's parameters reads the device again, so the value on
// screen says at once whether the setup is right. The same registers are
// also shown read every common way, to pick the right one by eye instead of
// guessing one parameter at a time.

const TABLES: [string, string][] = [
  ["holding_register", "holding register"],
  ["input_register", "input register"],
  ["coil", "coil"],
  ["discrete_input", "discrete input"],
];
// int32m10k / int64m10k: Schneider MOD10000, four decimal digits a register (big byte order only)
const TYPES = ["uint16", "int16", "uint32", "int32", "float", "uint64", "int64", "int32m10k", "int64m10k"];
const WIDE = new Set(["uint32", "int32", "float", "uint64", "int64", "int32m10k", "int64m10k"]);
const isBit = (table: string) => table === "coil" || table === "discrete_input";
const orderLabel = (byte_order: string, word_swap: boolean, wide: boolean) =>
  (byte_order === "big" ? "big" : "little") + (wide && word_swap ? " · words swapped" : "");

// How an address is typed. A register list (and Niagara's "Modbus" format)
// writes 43060: the leading digit names the table and the count starts at 1,
// so it is holding register 3059 on the wire. Plenum stores the wire number;
// this is only how it is typed and shown.
export type AddressFormat = "modbus" | "register" | "wire";
const PREFIX: Record<string, number> = { coil: 0, discrete_input: 1, input_register: 3, holding_register: 4 };
const BY_PREFIX: Record<number, string> = { 0: "coil", 1: "discrete_input", 3: "input_register", 4: "holding_register" };

// what was typed -> the table and the wire address, or null when it is neither yet
export function parseAddress(text: string, table: string, format: AddressFormat): { table: string; wire: number } | null {
  const t = text.trim();
  if (!/^\d+$/.test(t)) return null;
  const n = Number(t);
  if (format === "wire") return n <= 65535 ? { table, wire: n } : null;
  // a register number as most lists print it: counts from 1, in the table chosen, whatever its digits
  if (format === "register") return n >= 1 && n <= 65536 ? { table, wire: n - 1 } : null;
  // 43060 / 30001 / 10001 (five digits) and 400001 … (six): the table is in the first digit
  if (t.length === 5 || t.length === 6) {
    const unit = t.length === 5 ? 10000 : 100000;
    const lead = Math.floor(n / unit);
    const offset = n % unit;
    if (lead in BY_PREFIX && lead !== 0 && offset >= 1 && offset <= 65536) return { table: BY_PREFIX[lead], wire: offset - 1 };
    return null;
  }
  // a bare number in this notation counts from 1 in the table already chosen
  return n >= 1 && n <= 9999 ? { table, wire: n - 1 } : null;
}
export function showAddress(table: string, wire: number, format: AddressFormat): string {
  if (format === "wire") return String(wire);
  if (format === "register") return String(wire + 1);
  const n = wire + 1;
  if (table === "coil") return n <= 9999 ? String(n) : String(wire); // 0xxxx is written without the 0
  return n <= 9999 ? `${PREFIX[table]}${String(n).padStart(4, "0")}` : `${PREFIX[table]}${String(n).padStart(5, "0")}`;
}
const savedFormat = (): AddressFormat => {
  const f = localStorage.getItem("draft.mbaddr");
  return f === "wire" || f === "register" ? f : "modbus";
};

type Draft = {
  point: string | null; // an existing point's id
  name: string;
  table: string;
  address: string;
  data_type: string;
  byte_order: string;
  word_swap: boolean;
  scale: string;
  unit: string;
  writable: boolean;
};
const BLANK: Draft = {
  point: null,
  name: "",
  table: "holding_register",
  address: "",
  data_type: "uint16",
  byte_order: "big",
  word_swap: false,
  scale: "1",
  unit: "",
  writable: false,
};

function show(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(9)));
  return String(v);
}
const hex = (raw: number[]) => raw.map((r) => r.toString(16).toUpperCase().padStart(4, "0")).join(" ");

function Editor({ c, start, onSaved, onCancel }: { c: Connection; start: Draft; onSaved: () => void; onCancel: () => void }) {
  const [d, setD] = useState<Draft>(start);
  const [read, setRead] = useState<ModbusReadResult | null>(null);
  const [reading, setReading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [format, setFormat] = useState<AddressFormat>(savedFormat);
  const seq = useRef(0);
  const set = (patch: Partial<Draft>) => setD((x) => ({ ...x, ...patch }));
  // the address as typed decides the table when it carries one (43060 -> holding)
  const parsed = parseAddress(d.address, d.table, format);
  const table = parsed?.table ?? d.table;
  const address = parsed ? parsed.wire : NaN;
  const bit = isBit(table);
  const dataType = bit ? "bool" : d.data_type;
  const wide = WIDE.has(dataType);
  const scale = Number(d.scale) || 1;
  useEffect(() => {
    if (parsed && parsed.table !== d.table) setD((x) => ({ ...x, table: parsed.table }));
  }, [parsed?.table]);
  function changeFormat(next: AddressFormat) {
    localStorage.setItem("draft.mbaddr", next);
    setFormat(next);
    if (parsed) set({ address: showAddress(parsed.table, parsed.wire, next) });
  }
  // choosing a table keeps the same register: 43060 becomes 33060
  function changeTable(next: string) {
    set({ table: next, ...(parsed ? { address: showAddress(next, parsed.wire, format) } : {}) });
  }

  // read the device whenever what the point is read with changes
  useEffect(() => {
    if (!Number.isInteger(address)) return setRead(null);
    const mine = ++seq.current;
    const t = setTimeout(() => {
      setReading(true);
      api
        .modbusRead(c.id, { table, address, data_type: dataType, byte_order: d.byte_order, word_swap: wide && d.word_swap, scale })
        .then((r) => {
          if (mine === seq.current) setRead(r);
        })
        .catch((ex) => {
          if (mine === seq.current) setRead({ connection: c.label, value: null, raw: [], interpretations: [], problems: [(ex as Error).message] });
        })
        .finally(() => {
          if (mine === seq.current) setReading(false);
        });
    }, 350);
    return () => clearTimeout(t);
  }, [c.id, c.label, table, address, dataType, d.byte_order, d.word_swap, wide, scale]);

  async function save() {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.setModbusPoint(c.id, {
        point: d.point,
        name: d.name.trim(),
        table,
        address,
        data_type: dataType,
        byte_order: d.byte_order,
        word_swap: wide && d.word_swap,
        scale: bit ? 1 : scale,
        unit: d.unit.trim() || null,
        writable: d.writable,
      });
      if (r.problems.length) return setErr(r.problems.join("; "));
      notifyChanged();
      onSaved();
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function use(i: ModbusReading) {
    set({ address: showAddress(table, i.address, format), data_type: i.data_type, byte_order: i.byte_order, word_swap: i.word_swap });
  }
  const isCurrent = (i: ModbusReading) =>
    i.address === address && i.data_type === dataType && i.byte_order === d.byte_order && i.word_swap === (wide && d.word_swap);
  const others = (read?.interpretations ?? []).filter((i) => showAll || i.plausible || isCurrent(i));
  const hidden = (read?.interpretations ?? []).length - others.length;

  return (
    <div className="panel" style={{ marginTop: 10 }}>
      <b>{d.point ? "Edit point" : "New point"}</b>
      <div className="settings" style={{ marginTop: 8 }}>
        <label className="field">
          <span>name</span>
          <input autoFocus value={d.name} onChange={(e) => set({ name: e.target.value })} placeholder="Volts A-B" />
        </label>
        <label className="field">
          <span>table</span>
          <select value={table} onChange={(e) => changeTable(e.target.value)}>
            {TABLES.map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>address</span>
          <span className="row" style={{ gap: 6 }}>
            <select value={format} onChange={(e) => changeFormat(e.target.value as AddressFormat)} title="how the address is typed">
              <option value="modbus">Modbus (43060)</option>
              <option value="register">register (from 1)</option>
              <option value="wire">wire (from 0)</option>
            </select>
            <input
              className="mono"
              style={{ flex: 1 }}
              inputMode="numeric"
              value={d.address}
              onChange={(e) => set({ address: e.target.value })}
              placeholder={format === "modbus" ? "43060" : format === "register" ? "3060" : "3059"}
            />
          </span>
          <small className="muted">
            {parsed
              ? `${table.replace("_", " ")} ${parsed.wire} on the wire`
              : d.address.trim() === ""
                ? format === "modbus"
                  ? "43060: the first digit is the table, the rest counts from 1"
                  : format === "register"
                    ? "the register number in the table chosen, counting from 1 (30886 is register 30886)"
                    : "the register number sent on the wire, counting from 0"
                : "not an address in this format"}
          </small>
        </label>
        {!bit ? (
          <label className="field">
            <span>data type</span>
            <select value={d.data_type} onChange={(e) => set({ data_type: e.target.value })}>
              {TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {!bit ? (
          <label className="field">
            <span>byte order</span>
            <span className="row" style={{ gap: 10 }}>
              <select value={d.byte_order} onChange={(e) => set({ byte_order: e.target.value })}>
                <option value="big">big-endian</option>
                <option value="little">little-endian</option>
              </select>
              {wide ? (
                <label className="row" style={{ gap: 4 }}>
                  <input type="checkbox" checked={d.word_swap} onChange={(e) => set({ word_swap: e.target.checked })} />
                  swap words
                </label>
              ) : null}
            </span>
          </label>
        ) : null}
        {!bit ? (
          <label className="field">
            <span>scale — the value is multiplied by this</span>
            <input className="mono" value={d.scale} onChange={(e) => set({ scale: e.target.value })} placeholder="1" />
          </label>
        ) : null}
        <label className="field">
          <span>unit — from the list</span>
          <UnitPicker value={d.unit} onChange={(u) => set({ unit: u })} placeholder="type kW, volt, °F …" />
        </label>
        {table === "coil" || table === "holding_register" ? (
          <label className="field">
            <span>writable</span>
            <input type="checkbox" checked={d.writable} onChange={(e) => set({ writable: e.target.checked })} />
          </label>
        ) : null}
      </div>

      <div className="mb-live">
        <span className="muted">reads now</span>
        {!parsed ? (
          <span className="muted">enter an address</span>
        ) : read && read.problems.length ? (
          <span className="err-inline">{read.problems.join("; ")}</span>
        ) : read ? (
          <>
            <b className="mb-value">
              {show(read.value)}
              {d.unit.trim() ? ` ${d.unit.trim()}` : ""}
            </b>
            {read.raw.length && !bit ? <span className="mono muted">registers {hex(read.raw)}</span> : null}
          </>
        ) : null}
        {reading ? <Loading inline label="Reading" /> : null}
      </div>

      {others.length ? (
        <>
          <div className="muted small" style={{ marginTop: 8 }}>
            The same registers, read other ways. Pick the one that looks right
            {scale !== 1 ? " (shown before the scale)" : ""}. The register one lower is here too, in case the address
            is off by one.
          </div>
          <table className="checks thin" style={{ marginTop: 4 }}>
            <thead>
              <tr>
                <th>address</th>
                <th>data type</th>
                <th>byte order</th>
                <th>value</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {others.map((i, k) => (
                <tr key={k} className={(isCurrent(i) ? "sel " : "") + (i.plausible ? "" : "off")}>
                  <td className="mono">{showAddress(table, i.address, format)}</td>
                  <td>{i.data_type}</td>
                  <td>{orderLabel(i.byte_order, i.word_swap, WIDE.has(i.data_type))}</td>
                  <td className="mono">{show(i.value)}</td>
                  <td>{isCurrent(i) ? <span className="pill ok">current</span> : <button className="small" onClick={() => use(i)}>Use</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {hidden > 0 || showAll ? (
            <button className="small" style={{ marginTop: 4 }} onClick={() => setShowAll(!showAll)}>
              {showAll ? "Hide the unlikely readings" : `Show ${hidden} unlikely reading${hidden === 1 ? "" : "s"}`}
            </button>
          ) : null}
        </>
      ) : null}

      <div className="row" style={{ marginTop: 10 }}>
        <button className="primary" disabled={busy || !d.name.trim() || !parsed} onClick={() => void save()}>
          {busy ? "…" : d.point ? "Save point" : "Add point"}
        </button>
        <button onClick={onCancel}>Cancel</button>
        {err ? <span className="err-inline">{err}</span> : null}
      </div>
    </div>
  );
}

export default function ModbusPoints({ c, onDone }: { c: Connection; onDone: () => void }) {
  const [points, setPoints] = useState<ModbusPoint[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [templates, setTemplates] = useState<ModbusTemplate[]>([]);
  const [saving, setSaving] = useState<string | null>(null); // the template name being typed
  const [note, setNote] = useState<string | null>(null);
  const format = savedFormat();
  const loadTemplates = () => api.modbusTemplates().then((r) => setTemplates(r.templates)).catch(() => {});
  useEffect(() => {
    void loadTemplates();
  }, []);
  async function saveTemplate() {
    const name = (saving ?? "").trim();
    if (!name) return;
    setErr(null);
    setNote(null);
    const exists = templates.some((t) => t.name === name);
    if (exists && !window.confirm(`Replace the template ${name} with this device's points?`)) return;
    const r = await api.saveModbusTemplate({ connection: c.id, name, replace: exists });
    if (r.problems.length) return setErr(r.problems.join("; "));
    setSaving(null);
    setNote(`Saved as template ${name}.`);
    void loadTemplates();
  }
  async function applyTemplate(id: string) {
    if (!id) return;
    setErr(null);
    setNote(null);
    const r = await api.applyModbusTemplate(id, [c.id]);
    if (r.problems.length) return setErr(r.problems.join("; "));
    const d = r.devices[0];
    setNote(
      `${r.template}: ${d?.created ?? 0} point(s) added` +
        (d?.skipped.length ? `, ${d.skipped.length} already here (${d.skipped.join(", ")})` : "") +
        ". Check what each reads.",
    );
    notifyChanged();
    onDone();
    load();
  }

  const load = () => {
    setLoading(true);
    setErr(null);
    api
      .modbusPoints(c.id, true)
      .then((r) => {
        setPoints(r.points);
        if (r.problems.length) setErr(r.problems.join("; "));
      })
      .catch((ex) => setErr((ex as Error).message))
      .finally(() => setLoading(false));
  };
  useEffect(() => {
    setDraft(null);
    setPoints(null);
    load();
  }, [c.id, c.address]);

  async function remove(p: ModbusPoint) {
    if (!window.confirm(`Remove the point ${p.name}?`)) return;
    const r = await api.removeModbusPoint(c.id, p.id);
    if (r.problems.length) return setErr(r.problems.join("; "));
    notifyChanged();
    onDone();
    load();
  }
  const edit = (p: ModbusPoint): Draft => ({
    point: p.id,
    name: p.name,
    table: p.table,
    address: showAddress(p.table, p.address, format),
    data_type: p.data_type === "bool" ? "uint16" : p.data_type,
    byte_order: p.byte_order,
    word_swap: p.word_swap,
    scale: String(p.scale),
    unit: p.unit ?? "",
    writable: p.writable,
  });

  return (
    <div>
      <div className="muted small">
        Modbus has no learn: add each point and check what it reads. Points wait here, unpolled, until they are bound
        in the Tree.
      </div>
      {err ? <div className="err">{err}</div> : null}
      {points && points.length ? (
        <table className="checks thin" style={{ marginTop: 6 }}>
          <thead>
            <tr>
              <th>point</th>
              <th>table</th>
              <th>address</th>
              <th>data type</th>
              <th>byte order</th>
              <th>scale</th>
              <th>reads now</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.id} className={draft?.point === p.id ? "sel" : ""}>
                <td>
                  {p.name} {p.bound_to ? <span className="pill ok">bound</span> : null}
                </td>
                <td className="muted">{p.table.replace("_", " ")}</td>
                <td className="mono" title={`${p.address} on the wire`}>
                  {showAddress(p.table, p.address, format)}
                </td>
                <td>{p.data_type}</td>
                <td className="muted">{p.data_type === "bool" ? "" : orderLabel(p.byte_order, p.word_swap, WIDE.has(p.data_type))}</td>
                <td className="mono">{p.scale === 1 ? "" : p.scale}</td>
                <td>
                  {p.problem ? (
                    <span className="pill blocking" title={p.problem}>
                      {p.problem.length > 40 ? p.problem.slice(0, 39) + "…" : p.problem}
                    </span>
                  ) : (
                    <b className="mono">
                      {show(p.value)}
                      {p.unit ? ` ${p.unit}` : ""}
                    </b>
                  )}
                </td>
                <td style={{ whiteSpace: "nowrap" }}>
                  <button className="small" onClick={() => setDraft(edit(p))}>
                    Edit
                  </button>{" "}
                  <button className="small" disabled={!!p.bound_to} title={p.bound_to ? "bound into the model: unbind it first" : ""} onClick={() => void remove(p)}>
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : points ? (
        <Empty>No points yet. Click Add point: its live reading shows as you set it up.</Empty>
      ) : (
        <Loading />
      )}
      {draft ? (
        <Editor
          key={draft.point ?? "new"}
          c={c}
          start={draft}
          onCancel={() => setDraft(null)}
          onSaved={() => {
            setDraft(null);
            onDone();
            load();
          }}
        />
      ) : (
        <div className="row" style={{ marginTop: 8 }}>
          <button className="primary" onClick={() => setDraft({ ...BLANK })}>
            Add point
          </button>
          <button onClick={load} disabled={loading} title="read every point from the device again">
            {loading ? "Reading…" : "Read all"}
          </button>
          <span className="muted">·</span>
          {templates.length ? (
            <select value="" onChange={(e) => void applyTemplate(e.target.value)} title="add a saved template's points to this device">
              <option value="">Apply template…</option>
              {templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} ({t.point_count})
                </option>
              ))}
            </select>
          ) : null}
          {saving === null ? (
            <button disabled={!points?.length} onClick={() => setSaving(c.model ?? "")} title="save these points for other devices of this model">
              Save as template…
            </button>
          ) : (
            <>
              <input autoFocus placeholder="template name, e.g. the meter's model" value={saving} onChange={(e) => setSaving(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void saveTemplate()} />
              <button className="primary" disabled={!saving.trim()} onClick={() => void saveTemplate()}>
                Save
              </button>
              <button onClick={() => setSaving(null)}>Cancel</button>
            </>
          )}
          {note ? <span className="muted">{note}</span> : null}
        </div>
      )}
    </div>
  );
}
