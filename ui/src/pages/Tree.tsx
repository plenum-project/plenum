import { Fragment, useEffect, useRef, useState } from "react";
import { SplitPanes } from "../Split";
import {
  CHANGED,
  api,
  notifyChanged,
  type EditIn,
  type EditResult,
  settingsApi,
  type AttributeDef,
  type Connection,
  type Node,
  type StatusResult,
  type TreeResult,
  type Vocabulary,
} from "../api";
import { ChevronDown, ChevronRight, EyeOff, Landmark, Plug } from "lucide-react";
import { Link } from "react-router-dom";
import { ClassIcon } from "../icons";
import { Empty, Loading } from "../States";

// The spatial model with provenance on every attribute. Loads two levels
// at a time; expanding a node fetches its subtree from the API.
//
// Editing: the tree stays a tree. Select a node, read it in the detail
// pane, act on it from the bar above the pane (decisions 2026-11-05).
//
// The root is the owner (Settings → Owner): one Plenum is one owner. It is
// not a location in the model; it is the instance. Highlight it to add a
// site, a site to add a building, and so on down (2026-11-06).

export const OWNER_ID = "__owner__";

function short(curie: string) {
  return curie.replace(/^rec:|^brick:/, "");
}

// The tier a class sits at, for picking parents and child classes.
function tier(curie: string): "site" | "building" | "level" | "room" {
  if (curie === "rec:Site") return "site";
  if (curie === "rec:Building" || curie === "rec:Hospital") return "building";
  if (curie === "rec:Level") return "level";
  return "room";
}

const PARENT_TIER = { site: null, building: "site", level: "building", room: "level" } as const;
const CHILD_CLASSES: Record<string, string[]> = {
  site: ["rec:Building", "rec:Hospital"],
  building: ["rec:Level"],
  level: [], // the room classes come from the vocabulary
  room: [],
};

const OPEN_IDS = new Set<string>();

// Hidden buildings (0.13.1): out of the tree until the switch above it is on.
// The setting is the browser's, like which nodes are open; every fetch reads it.
const SHOW_HIDDEN_KEY = "plenum.tree.showHidden";
let SHOW_HIDDEN = localStorage.getItem(SHOW_HIDDEN_KEY) === "1";


function TreeNode({
  node,
  depth,
  selected,
  onSelect,
  expand,
}: {
  node: Node;
  depth: number;
  selected: Node | null;
  onSelect: (n: Node) => void;
  expand: string | null; // a node to open (after a drop into it)
}) {
  // open/closed survives a reload (which remounts anything below depth 2)
  const [open, setOpenState] = useState(depth <= 1 || OPEN_IDS.has(node.id));
  const setOpen = (v: boolean) => {
    if (v) OPEN_IDS.add(node.id);
    else OPEN_IDS.delete(node.id);
    setOpenState(v);
  };
  const [children, setChildren] = useState<Node[]>(node.children);
  const [seen, setSeen] = useState(node);
  const [loading, setLoading] = useState(false);
  if (seen !== node) {
    // a reload replaced the subtree: show the new children, keep open/closed
    setSeen(node);
    setChildren(node.children);
  }
  const hasMore = node.child_count > children.length;
  const wantOpen = open || expand === node.id;
  useEffect(() => {
    // open, but the reload came back shallower than what was showing (or a
    // drop landed in a closed node): fetch its children again
    if (wantOpen && node.child_count > node.children.length) {
      api
        .tree(node.id, 1, false, false, SHOW_HIDDEN)
        .then((r) => setChildren(r.roots[0]?.children ?? []))
        .catch(() => {});
    }
    if (expand === node.id && !open) setOpen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node, expand]);

  async function toggle() {
    if (!open && hasMore && !loading) {
      setLoading(true);
      try {
        const r = await api.tree(node.id, 1, false, false, SHOW_HIDDEN);
        setChildren(r.roots[0]?.children ?? []);
      } finally {
        setLoading(false);
      }
    }
    setOpen(!open);
  }

  return (
    <div>
      <div
        className={"tnode" + (selected?.id === node.id ? " sel" : "") + (node.hidden ? " hid" : "")}
        style={{ paddingLeft: 8 + depth * 16 }}
        onClick={() => onSelect(node)}
      >
        <span
          className="tw"
          onClick={(e) => {
            e.stopPropagation();
            if (node.child_count) void toggle();
          }}
        >
          {node.child_count ? (
            open ? (
              <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" />
            ) : (
              <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />
            )
          ) : null}
        </span>
        <span title={node.curie}>
          <ClassIcon curie={node.curie} kind={node.kind} />
        </span>
        <span>{node.name}</span>
        <span className="cls">
          {node.kind === "point" && node.point
            ? `${node.point.last_value ?? "—"}${node.point.unit ? " " + node.point.unit : ""}`
            : short(node.curie)}
        </span>
        {node.kind === "equipment" && node.connection ? (
          <span className="pill" title={`${node.connection.address} · ${node.connection.node}`}>
            <Plug size={11} strokeWidth={2} aria-hidden="true" /> {node.connection.label}
          </span>
        ) : null}
        {node.hidden_set ? (
          <span className="pill" data-tip="hidden: out of the tree and the pickers until it is shown">
            <EyeOff size={11} strokeWidth={2} aria-hidden="true" /> hidden
          </span>
        ) : null}
        {loading ? <Loading inline /> : null}
      </div>
      {open &&
        children.map((c) => (
          <TreeNode
            key={c.id}
            node={c}
            depth={depth + 1}
            selected={selected}
            onSelect={onSelect}
            expand={expand}
          />
        ))}
    </div>
  );
}

// --- the edit bar ------------------------------------------------------------

type Form =
  | { kind: "rename"; name: string }
  | { kind: "move"; parent: string; options: { id: string; name: string; curie: string }[] }
  | { kind: "child"; name: string; cls: string; space_type: string; classes: string[] }
  | { kind: "site"; name: string }
  | { kind: "remove"; preview: EditResult | null }
  | { kind: "removed"; items: { id: string; name: string; curie: string }[] }
  | { kind: "equipment"; name: string; cls: string }
  | { kind: "bindconn"; connection: string; options: Connection[] };

// A few Brick equipment classes to start from; anything brick-load knows is accepted.
const EQUIPMENT_CLASSES = [
  "brick:Equipment",
  "brick:VAV",
  "brick:AHU",
  "brick:Fan",
  "brick:Pump",
  "brick:Chiller",
  "brick:Boiler",
  "brick:Terminal_Unit",
  "brick:Fan_Coil_Unit",
  "brick:Variable_Frequency_Drive",
  "brick:Meter",
  "brick:Lighting_Equipment",
];

function EditBar({
  node,
  vocab,
  onDone,
}: {
  node: Node | null;
  vocab: Vocabulary | null;
  onDone: (changed: EditResult | null, targetId: string | null) => void;
}) {
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [removedCount, setRemovedCount] = useState(0);
  const [forId, setForId] = useState(node?.id ?? null);
  if (forId !== (node?.id ?? null)) {
    // the selection changed: whatever form was open was about the old node
    setForId(node?.id ?? null);
    setForm(null);
    setErr(null);
  }
  useEffect(() => {
    const load = () => api.removed().then((r) => setRemovedCount(r.removed.length)).catch(() => {});
    void load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, []);

  async function commit(body: EditIn, keepId: string | null) {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.edit({ ...body, commit: true });
      if (r.problems.length) {
        setErr(r.problems.join("; "));
        return;
      }
      setForm(null);
      notifyChanged();
      onDone(r, keepId);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function openMove() {
    if (!node) return;
    const want = PARENT_TIER[tier(node.curie)];
    const t = await api.tree(undefined, 3, false, false);
    const options: { id: string; name: string; curie: string }[] = [];
    const walk = (n: Node) => {
      if (n.id !== node.id && want && tier(n.curie) === want) options.push(n);
      n.children.forEach(walk);
    };
    t.roots.forEach(walk);
    setForm({ kind: "move", parent: want ? (options[0]?.id ?? "") : "", options });
  }

  function openChild() {
    if (!node) return;
    const t = tier(node.curie);
    const classes =
      t === "level" || t === "room"
        ? (vocab?.location_classes.map((c) => c.curie).filter((c) => tier(c) === "room") ?? ["rec:Room"])
        : CHILD_CLASSES[t];
    setForm({ kind: "child", name: "", cls: classes[0] ?? "rec:Room", space_type: "", classes });
  }

  async function openRemove() {
    if (!node) return;
    setForm({ kind: "remove", preview: null });
    const preview = await api.edit({ action: "remove", target: node.id });
    setForm((f) => (f?.kind === "remove" ? { kind: "remove", preview } : f));
  }

  async function openRemoved() {
    const r = await api.removed();
    setForm({ kind: "removed", items: r.removed });
  }

  async function openBindConn() {
    const r = await api.connections();
    const options = r.connections.filter((c) => !c.equipment_id);
    setForm({ kind: "bindconn", connection: options[0]?.id ?? "", options });
  }

  const isOwner = node?.id === OWNER_ID;
  const kind = node && !isOwner ? node.kind : "location";
  const childTier = node && !isOwner && kind === "location" ? tier(node.curie) : null;
  return (
    <div className="panel editbar">
      <div className="row">
        {isOwner ? (
          <button onClick={() => setForm({ kind: "site", name: "" })} disabled={busy}>
            New site
          </button>
        ) : node && kind === "equipment" ? (
          <>
            <button onClick={() => setForm({ kind: "rename", name: node.name })} disabled={busy}>
              Rename
            </button>
            {!node.connection ? (
              <button onClick={() => void openBindConn()} disabled={busy} title="this equipment is a device: bind its points">
                Bind a controller…
              </button>
            ) : null}
            <button onClick={() => void openRemove()} disabled={busy}>
              Remove
            </button>
            <span className="muted small">drag points from the Devices pane onto it</span>
          </>
        ) : node && kind === "point" ? null : node ? (
          <>
            <button onClick={() => setForm({ kind: "rename", name: node.name })} disabled={busy}>
              Rename
            </button>
            <button onClick={() => void openMove()} disabled={busy}>
              Move to…
            </button>
            {childTier !== "room" ? (
              <button onClick={openChild} disabled={busy}>
                New {childTier === "site" ? "building" : childTier === "building" ? "level" : "room"}
              </button>
            ) : null}
            {childTier === "building" ? (
              <button
                onClick={() => void commit({ action: node.hidden_set ? "show" : "hide", target: node.id }, node.id)}
                disabled={busy}
                data-tip={
                  node.hidden_set
                    ? "bring it back into the tree and the pickers"
                    : "keep it in the model, out of the tree and the pickers"
                }
              >
                {node.hidden_set ? "Show" : "Hide"}
              </button>
            ) : null}
            <button onClick={() => void openRemove()} disabled={busy}>
              Remove
            </button>
          </>
        ) : (
          <span className="muted">Select something in the tree to act on it.</span>
        )}
        <span className="spacer" />
        {removedCount ? (
          <button onClick={() => void openRemoved()} disabled={busy}>
            Removed ({removedCount})
          </button>
        ) : null}
      </div>

      {form?.kind === "rename" && node ? (
        <form
          className="row editform"
          onSubmit={(e) => {
            e.preventDefault();
            void commit({ action: "rename", target: node.id, name: form.name }, node.id);
          }}
        >
          <input
            autoFocus
            value={form.name}
            onChange={(e) => setForm({ kind: "rename", name: e.target.value })}
          />
          <button className="primary" type="submit" disabled={busy || !form.name.trim()}>
            Rename
          </button>
          <button type="button" onClick={() => setForm(null)}>
            Cancel
          </button>
          {node.sources && Object.keys(node.sources).length ? (
            <span className="muted">
              The source identifier stays {Object.values(node.identifiers).join(", ")}.
            </span>
          ) : null}
        </form>
      ) : null}

      {form?.kind === "move" && node ? (
        <form
          className="row editform"
          onSubmit={(e) => {
            e.preventDefault();
            void commit({ action: "move", target: node.id, parent: form.parent || null }, node.id);
          }}
        >
          <span>Move under</span>
          {PARENT_TIER[tier(node.curie)] === null ? (
            <span className="muted">a site is already at the top; move its buildings instead</span>
          ) : (
            <select
              autoFocus
              value={form.parent}
              onChange={(e) => setForm({ ...form, parent: e.target.value })}
            >
              {form.options.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name} · {short(o.curie)}
                </option>
              ))}
            </select>
          )}
          <button className="primary" type="submit" disabled={busy || !form.parent}>
            Move
          </button>
          <button type="button" onClick={() => setForm(null)}>
            Cancel
          </button>
        </form>
      ) : null}

      {(form?.kind === "child" && node) || form?.kind === "site" ? (
        <form
          className="row editform"
          onSubmit={(e) => {
            e.preventDefault();
            if (form.kind === "site") {
              void commit({ action: "create", name: form.name, brick_class: "rec:Site" }, null);
            } else if (node) {
              void commit(
                {
                  action: "create",
                  name: form.name,
                  brick_class: form.cls,
                  parent: node.id,
                  space_type: form.space_type || null,
                },
                node.id,
              );
            }
          }}
        >
          <span>{form.kind === "site" ? "New site" : `New under ${node?.name}`}</span>
          <input
            autoFocus
            placeholder="name"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          {form.kind === "child" && form.classes.length > 1 ? (
            <select value={form.cls} onChange={(e) => setForm({ ...form, cls: e.target.value })}>
              {form.classes.map((c) => (
                <option key={c} value={c}>
                  {short(c)}
                </option>
              ))}
            </select>
          ) : null}
          {form.kind === "child" && tier(form.cls) === "room" ? (
            <select
              value={form.space_type}
              onChange={(e) => setForm({ ...form, space_type: e.target.value })}
            >
              <option value="">space type: none</option>
              {vocab?.space_types.map((s) => (
                <option key={s.code} value={s.code}>
                  {s.label}
                </option>
              ))}
            </select>
          ) : null}
          <button className="primary" type="submit" disabled={busy || !form.name.trim()}>
            Create
          </button>
          <button type="button" onClick={() => setForm(null)}>
            Cancel
          </button>
        </form>
      ) : null}

      {form?.kind === "equipment" && node ? (
        <form
          className="row editform"
          onSubmit={(e) => {
            e.preventDefault();
            void commit(
              { action: "create_equipment", name: form.name, brick_class: form.cls, location: node.id },
              node.id,
            );
          }}
        >
          <span>New equipment in {node.name}</span>
          <input
            autoFocus
            placeholder="name, e.g. VAV-201"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <input
            list="equipment-classes"
            value={form.cls}
            style={{ width: 200 }}
            onChange={(e) => setForm({ ...form, cls: e.target.value })}
            title="a Brick equipment class"
          />
          <datalist id="equipment-classes">
            {EQUIPMENT_CLASSES.map((c) => (
              <option key={c} value={c} />
            ))}
          </datalist>
          <button className="primary" type="submit" disabled={busy || !form.name.trim()}>
            Create
          </button>
          <button type="button" onClick={() => setForm(null)}>
            Cancel
          </button>
          <span className="muted small">then drag its controller or points onto it</span>
        </form>
      ) : null}

      {form?.kind === "bindconn" && node ? (
        <form
          className="row editform"
          onSubmit={(e) => {
            e.preventDefault();
            void commit(
              { action: "bind_connection", connection: form.connection, target: node.id },
              node.id,
            );
          }}
        >
          <span>Bind every point of</span>
          {form.options.length ? (
            <select value={form.connection} onChange={(e) => setForm({ ...form, connection: e.target.value })}>
              {form.options.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label} · {c.learned_points} point{c.learned_points === 1 ? "" : "s"}
                </option>
              ))}
            </select>
          ) : (
            <span className="muted">no unplaced connections with learned points</span>
          )}
          <span>to {node.name}</span>
          <button className="primary" type="submit" disabled={busy || !form.connection}>
            Bind
          </button>
          <button type="button" onClick={() => setForm(null)}>
            Cancel
          </button>
        </form>
      ) : null}

      {form?.kind === "remove" && node ? (
        <div className="row editform">
          {form.preview === null ? (
            <Loading inline />
          ) : form.preview.problems.length ? (
            <span className="err-inline">{form.preview.problems.join("; ")}</span>
          ) : (
            <span>
              Remove <b>{node.name}</b>
              {form.preview.descendants
                ? ` and the ${form.preview.descendants} ${node.kind === "equipment" ? "point" : "location"}${form.preview.descendants === 1 ? "" : "s"} under it`
                : ""}
              ?{" "}
              <span className="muted">
                {node.kind !== "location"
                  ? "It was made here, so it is deleted; the device and its history stay."
                  : form.preview.after.deleted
                  ? "It was added by hand and has no source, so it is deleted."
                  : "It stays in the database, hidden; the source cannot bring it back, you can."}
              </span>
            </span>
          )}
          <button
            className="primary"
            disabled={busy || !form.preview || form.preview.problems.length > 0}
            onClick={() => void commit({ action: "remove", target: node.id }, null)}
          >
            Remove
          </button>
          <button onClick={() => setForm(null)}>Cancel</button>
        </div>
      ) : null}

      {form?.kind === "removed" ? (
        <div className="editform">
          {form.items.length === 0 ? <span className="muted">Nothing removed.</span> : null}
          {form.items.map((it) => (
            <div className="row" key={it.id}>
              <ClassIcon curie={it.curie} /> {it.name} <span className="cls">{short(it.curie)}</span>
              <button
                disabled={busy}
                onClick={() => void commit({ action: "restore", target: it.id }, it.id)}
              >
                Restore
              </button>
            </div>
          ))}
          <div className="row">
            <button onClick={() => setForm(null)}>Close</button>
          </div>
        </div>
      ) : null}

      {err ? <div className="err">{err}</div> : null}
    </div>
  );
}

// --- the detail pane --------------------------------------------------------

function Provenance({ node }: { node: Node }) {
  const lines: React.ReactNode[] = [];
  const srcs = Object.entries(node.sources);
  if (node.origin === "operator") {
    lines.push(<span key="o">Added by the operator; no source has it.</span>);
  }
  if (node.name_origin === "operator") {
    const says = srcs.filter(([, v]) => v.name && v.name !== node.name);
    lines.push(
      <span key="n">
        Named by the operator
        {says.length ? <>; {says.map(([s, v]) => `${s} says ${v.name}`).join(", ")}</> : null}.
      </span>,
    );
  }
  if (node.parent_origin === "operator" && node.origin !== "operator") {
    const says = srcs.filter(([, v]) => v.parent_external_id);
    lines.push(
      <span key="p">
        Placed here by the operator
        {says.length ? (
          <>; {says.map(([s, v]) => `${s} puts it under ${v.parent_external_id}`).join(", ")}</>
        ) : null}
        .
      </span>,
    );
  }
  if (!lines.length) return null;
  return <div className="prov">{lines}</div>;
}

function describe(e: Node["edits"][number]) {
  const b = e.before as Record<string, string | null>;
  const a = e.after as Record<string, string | null | boolean>;
  switch (e.action) {
    case "rename":
      return `renamed ${JSON.stringify(b.name)} → ${JSON.stringify(a.name)}`;
    case "move":
      return `moved from ${b.parent ?? (b.parent_id ? "…" : "top level")} to ${a.parent ?? (a.parent_id ? "…" : "top level")}`;
    case "create":
      return `created as ${a.class ?? ""}${a.parent ? ` under ${a.parent}` : ""}`;
    case "remove":
      return "removed";
    case "restore":
      return "restored";
    case "link":
      return `linked to ${a.source} ${a.external_id}`;
    case "unlink":
      return `unlinked from ${b.source} ${b.external_id}`;
    case "set_attribute": {
      const [k, v] = Object.entries(a)[0] ?? ["", {}];
      const nv = v as { value?: unknown; unit?: string | null };
      return `set ${k} = ${String(nv.value)}${nv.unit ? " " + nv.unit : ""}`;
    }
    case "clear_attribute":
      return `cleared ${Object.keys(b)[0] ?? ""}`;
    case "define_attribute":
      return `defined ${String(a.key)}`;
  }
}

function OwnerDetail({ name, status }: { name: string | null; status: StatusResult | null }) {
  const by = (c: string) => status?.by_class.find((x) => x.curie === c)?.entities ?? 0;
  return (
    <div className="detail">
      <h2>
        <Landmark className="ico" size={18} strokeWidth={1.75} aria-hidden="true" />{" "}
        {name ?? "Owner"}
      </h2>
      {name ? (
        <div className="muted">
          the top of the tree · {by("rec:Site")} sites · {by("rec:Building") + by("rec:Hospital")}{" "}
          buildings · {by("rec:Level")} levels · {by("rec:Room")} rooms
        </div>
      ) : (
        <div className="muted">
          No owner name yet. <Link to="/settings">Set it in Settings</Link> — it becomes the top of
          the tree.
        </div>
      )}
      <p className="muted" style={{ marginTop: 10 }}>
        Highlight the owner to add a site; a site to add a building; a building to add a level; a
        level to add a room.
      </p>
    </div>
  );
}

// One row of the facts table: the current value, editable, with what the
// other sources say underneath. A standard key is a blank field until
// filled; a bespoke key appears once it has a value.
function FactRow({
  node,
  def,
  label,
  onEdit,
  busy,
}: {
  node: Node;
  def: AttributeDef | null;
  label: string;
  onEdit: (body: EditIn) => Promise<void>;
  busy: boolean;
}) {
  const key = def?.key ?? label;
  const rows = node.all_attributes.filter((a) => a.key === key);
  const current = node.attributes.find((a) => a.key === key) ?? null;
  const mine = rows.find((a) => a.source_system === "operator") ?? null;
  const others = rows.filter((a) => a.source_system !== "operator");
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const unit = mine?.unit ?? current?.unit ?? def?.unit ?? null;

  function start() {
    setText(current ? String(current.value) : "");
    setEditing(true);
  }
  async function save() {
    await onEdit({ action: "set_attribute", target: node.id, key, value: text, unit });
    setEditing(false);
  }

  return (
    <tr className={current ? "" : "empty"}>
      <td>
        {def?.label ?? key}
        {def?.origin === "operator" ? <span className="cls ml">yours</span> : null}
        {!def ? <span className="cls ml">bespoke</span> : null}
      </td>
      <td>
        {editing ? (
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            {def?.choices && def.choices.length <= 120 ? (
              <select autoFocus value={text} onChange={(e) => setText(e.target.value)}>
                <option value="">—</option>
                {def.choices.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            ) : (
              <>
                <input
                  autoFocus
                  list={def?.choices ? `choices-${def.key}` : undefined}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") setEditing(false);
                  }}
                  placeholder={
                    def?.choices
                      ? `type to filter ${def.choices.length} values`
                      : def?.datatype === "number" || def?.datatype === "integer"
                        ? "number"
                        : ""
                  }
                  style={{ minWidth: 200 }}
                />
                {def?.choices ? (
                  <datalist id={`choices-${def.key}`}>
                    {def.choices.map((c) => (
                      <option key={c} value={c} />
                    ))}
                  </datalist>
                ) : null}
              </>
            )}
            {unit ? <span className="muted">{unit}</span> : null}
            <button className="primary" type="submit" disabled={busy}>
              Save
            </button>
            <button type="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </form>
        ) : (
          <span className="fact" onClick={start} title="click to edit">
            {current ? (
              <>
                {String(current.value)}
                {current.unit ? <span className="muted"> {current.unit}</span> : null}
              </>
            ) : (
              <span className="muted">—</span>
            )}
          </span>
        )}
        {others.length && (mine || editing) ? (
          <div className="muted small">
            {others.map((o) => `${o.source_system} says ${String(o.value)}${o.unit ? " " + o.unit : ""}`).join(" · ")}
          </div>
        ) : null}
      </td>
      <td className="muted">
        {current ? (
          <>
            {current.source_system === "operator" ? "you" : current.source_system}
            {current.source_system !== "operator" && current.confidence < 1
              ? ` · ${current.confidence.toFixed(2)}`
              : ""}
          </>
        ) : null}
      </td>
      <td>
        {mine && !editing ? (
          <button
            className="small"
            disabled={busy}
            title={others.length ? "drop your value; the source's shows again" : "drop your value"}
            onClick={() => void onEdit({ action: "clear_attribute", target: node.id, key })}
          >
            Clear
          </button>
        ) : null}
      </td>
    </tr>
  );
}

// A building's other names: a construction name, an abbreviation, what it was
// called before. Matched wherever the building is given by name (0.13.1).
function Aliases({
  node,
  onEdit,
  busy,
}: {
  node: Node;
  onEdit: (body: EditIn) => Promise<void>;
  busy: boolean;
}) {
  const [adding, setAdding] = useState<string | null>(null);
  const [forId, setForId] = useState(node.id);
  if (forId !== node.id) {
    setForId(node.id);
    setAdding(null);
  }
  const have = node.aliases ?? [];
  return (
    <>
      <h3>
        Alias{" "}
        <button
          className="small"
          disabled={busy}
          onClick={() => setAdding("")}
          data-tip="another name this building goes by; it is found by it too"
        >
          Add
        </button>
      </h3>
      {have.length === 0 && adding === null ? <div className="muted small">No other names.</div> : null}
      {have.length ? (
        <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
          {have.map((a) => (
            <span className="pill alias" key={a}>
              {a}
              <button
                className="x"
                disabled={busy}
                aria-label={`remove the alias ${a}`}
                data-tip="remove this alias"
                onClick={() => void onEdit({ action: "remove_alias", target: node.id, alias: a })}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      ) : null}
      {adding !== null ? (
        <form
          className="row editform"
          onSubmit={(e) => {
            e.preventDefault();
            if (!adding.trim()) return;
            void onEdit({ action: "add_alias", target: node.id, alias: adding }).then(() => setAdding(null));
          }}
        >
          <input
            autoFocus
            value={adding}
            placeholder="another name it goes by"
            onChange={(e) => setAdding(e.target.value)}
          />
          <button className="primary" disabled={busy || !adding.trim()}>
            Add
          </button>
          <button type="button" onClick={() => setAdding(null)}>
            Cancel
          </button>
        </form>
      ) : null}
    </>
  );
}

function Detail({
  node,
  onEdit,
  busy,
}: {
  node: Node | null;
  onEdit: (body: EditIn) => Promise<void>;
  busy: boolean;
}) {
  const [adding, setAdding] = useState<null | { key: string; value: string; unit: string }>(null);
  const [promote, setPromote] = useState<null | { key: string; label: string }>(null);
  const [linking, setLinking] = useState<null | { source: string; external_id: string }>(null);
  if (!node) return <Empty>Select a location in the tree to see it here.</Empty>;
  if (node.kind === "point") return <PointDetail node={node} />;

  const defKeys = new Set(node.defs.map((d) => d.key));
  const bespoke = Array.from(
    new Set(node.all_attributes.map((a) => a.key).filter((k) => !defKeys.has(k))),
  ).sort();
  const groups = new Map<string, AttributeDef[]>();
  for (const d of node.defs) groups.set(d.grp, [...(groups.get(d.grp) ?? []), d]);

  return (
    <div className="detail">
      <h2>
        <ClassIcon curie={node.curie} size={18} kind={node.kind} /> {node.name}
      </h2>
      {node.kind === "equipment" ? (
        <div className="prov">
          {node.connection ? (
            <>
              <Plug size={12} strokeWidth={2} aria-hidden="true" /> is <b>{node.connection.label}</b>{" "}
              <span className="mono">{node.connection.address}</span> on node {node.connection.node} ·{" "}
              {node.connection.bound_points} of {node.connection.learned_points} points bound · last sample{" "}
              {node.connection.last_sample_at ? new Date(node.connection.last_sample_at).toLocaleString() : "never"}
            </>
          ) : (
            <span className="muted">
              Not a device itself. Drag points onto it from the Devices pane, or bind a controller from the bar.
            </span>
          )}
          {node.child_count ? (
            <div className="muted small">
              {node.child_count} point{node.child_count === 1 ? "" : "s"} — expand it in the tree.
            </div>
          ) : null}
        </div>
      ) : null}
      <div className="muted">
        class {node.curie}
        {node.space_type ? <> · space type <code>{node.space_type}</code></> : null}
        {node.child_count ? <> · {node.child_count} {node.child_count === 1 ? "child" : "children"}</> : null}
      </div>
      <Provenance node={node} />
      {node.hidden ? (
        <div className="prov">
          <EyeOff size={12} strokeWidth={2} aria-hidden="true" />{" "}
          {node.hidden_set
            ? "Hidden: in the model, out of the tree and the pickers. Show it from the bar."
            : tier(node.curie) === "site"
              ? "Hidden with its buildings: every building in it is hidden. Show one and it comes back."
              : "Hidden with its building."}
        </div>
      ) : null}
      {node.kind === "location" && tier(node.curie) === "building" ? (
        <Aliases node={node} onEdit={onEdit} busy={busy} />
      ) : null}

      <h3>
        Identifiers{" "}
        <button
          className="small"
          disabled={busy}
          onClick={() => setLinking({ source: "archibus", external_id: "" })}
          title="what a source calls this location; its loads then land here"
        >
          Add
        </button>
      </h3>
      <table>
        <tbody>
          {Object.entries(node.sources).map(([src, v]) => (
            <tr key={src}>
              <th>{src}</th>
              <td>
                <code>{v.external_id}</code>
                {v.name && v.name !== node.name ? (
                  <span className="muted"> · {src} calls it {v.name}</span>
                ) : null}
              </td>
              <td>
                <button
                  className="small"
                  disabled={busy}
                  onClick={() => void onEdit({ action: "unlink", target: node.id, source: src })}
                >
                  Unlink
                </button>
              </td>
            </tr>
          ))}
          {Object.keys(node.sources).length === 0 && !linking ? (
            <tr>
              <td colSpan={3} className="muted">
                No source knows this location yet. Add the code a source uses for it, and that
                source's export will land here.
              </td>
            </tr>
          ) : null}
          {linking ? (
            <tr>
              <td colSpan={3}>
                <form
                  className="row"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void onEdit({
                      action: "link",
                      target: node.id,
                      source: linking.source,
                      external_id: linking.external_id,
                    }).then(() => setLinking(null));
                  }}
                >
                  <input
                    placeholder="source, e.g. archibus"
                    style={{ minWidth: 130 }}
                    value={linking.source}
                    onChange={(e) => setLinking({ ...linking, source: e.target.value })}
                  />
                  <input
                    autoFocus
                    placeholder="its code there, e.g. 1001"
                    value={linking.external_id}
                    onChange={(e) => setLinking({ ...linking, external_id: e.target.value })}
                  />
                  <button
                    className="primary"
                    type="submit"
                    disabled={busy || !linking.source.trim() || !linking.external_id.trim()}
                  >
                    Link
                  </button>
                  <button type="button" onClick={() => setLinking(null)}>
                    Cancel
                  </button>
                </form>
              </td>
            </tr>
          ) : null}
        </tbody>
      </table>

      <h3>
        Facts{" "}
        <button
          className="small"
          disabled={busy}
          onClick={() => setAdding({ key: "", value: "", unit: "" })}
          title="a fact with a key of your own"
        >
          Add
        </button>
      </h3>
      <table className="facts">
        <thead>
          <tr>
            <th>fact</th>
            <th>value</th>
            <th>from</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {Array.from(groups.entries()).map(([grp, defs]) => (
            <Fragment key={grp}>
              <tr className="grp">
                <td colSpan={4}>{grp}</td>
              </tr>
              {defs.map((d) => (
                <FactRow key={d.key} node={node} def={d} label={d.label} onEdit={onEdit} busy={busy} />
              ))}
            </Fragment>
          ))}
          {bespoke.length ? (
            <tr className="grp">
              <td colSpan={4}>
                other{" "}
                <span className="muted">— keys no definition covers; promote one to make it a field everywhere</span>
              </td>
            </tr>
          ) : null}
          {bespoke.map((k) => (
            <Fragment key={k}>
              <FactRow node={node} def={null} label={k} onEdit={onEdit} busy={busy} />
              <tr className="sub">
                <td />
                <td colSpan={3}>
                  {promote?.key === k ? (
                    <form
                      className="row"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void onEdit({
                          action: "define_attribute",
                          key: k,
                          label: promote.label,
                          applies_to: [tierClass(node.curie)],
                        }).then(() => setPromote(null));
                      }}
                    >
                      <span className="muted">as</span>
                      <input
                        autoFocus
                        value={promote.label}
                        onChange={(e) => setPromote({ key: k, label: e.target.value })}
                        placeholder="label"
                      />
                      <span className="muted">on every {short(tierClass(node.curie)).toLowerCase()}</span>
                      <button className="primary" type="submit" disabled={busy}>
                        Promote
                      </button>
                      <button type="button" onClick={() => setPromote(null)}>
                        Cancel
                      </button>
                    </form>
                  ) : (
                    <button className="small" disabled={busy} onClick={() => setPromote({ key: k, label: k.replace(/_/g, " ") })}>
                      Promote to a standard field
                    </button>
                  )}
                </td>
              </tr>
            </Fragment>
          ))}
          {adding ? (
            <tr>
              <td colSpan={4}>
                <form
                  className="row"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void onEdit({
                      action: "set_attribute",
                      target: node.id,
                      key: adding.key,
                      value: adding.value,
                      unit: adding.unit || null,
                    }).then(() => setAdding(null));
                  }}
                >
                  <input
                    autoFocus
                    placeholder="key, e.g. seismic_rating"
                    value={adding.key}
                    onChange={(e) => setAdding({ ...adding, key: e.target.value })}
                  />
                  <input
                    placeholder="value"
                    value={adding.value}
                    onChange={(e) => setAdding({ ...adding, value: e.target.value })}
                  />
                  <input
                    placeholder="unit"
                    style={{ minWidth: 60, width: 70 }}
                    value={adding.unit}
                    onChange={(e) => setAdding({ ...adding, unit: e.target.value })}
                  />
                  <button
                    className="primary"
                    type="submit"
                    disabled={busy || !adding.key.trim() || !adding.value.trim()}
                  >
                    Save
                  </button>
                  <button type="button" onClick={() => setAdding(null)}>
                    Cancel
                  </button>
                </form>
              </td>
            </tr>
          ) : null}
        </tbody>
      </table>

      {node.edits.length ? (
        <>
          <h3>Operator edits</h3>
          <table>
            <tbody>
              {node.edits.map((e) => (
                <tr key={e.id}>
                  <td>
                    {describe(e)}
                    {e.note ? <div className="muted">{e.note}</div> : null}
                  </td>
                  <td>{e.edited_by ?? ""}</td>
                  <td className="muted">{e.created_at.slice(0, 16).replace("T", " ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
    </div>
  );
}

function PointDetail({ node }: { node: Node }) {
  const p = node.point;
  return (
    <div className="detail">
      <h2>
        <ClassIcon curie={node.curie} size={18} kind="point" /> {node.name}
      </h2>
      <div className="muted">class {node.curie}</div>
      {p ? (
        <table className="facts">
          <tbody>
            <tr>
              <th>last value</th>
              <td>
                {p.last_value ?? <span className="muted">no samples yet</span>}
                {p.unit ? ` ${p.unit}` : ""}
                {p.last_ts ? <span className="muted"> at {new Date(p.last_ts).toLocaleString()}</span> : null}
              </td>
            </tr>
            <tr>
              <th>kind</th>
              <td>
                {p.kind}
                {p.writable ? " · writable" : ""}
              </td>
            </tr>
            <tr>
              <th>read from</th>
              <td>
                {p.connection ?? <span className="muted">unbound</span>}
                {p.external_id ? (
                  <span className="muted">
                    {" "}
                    · its id there <span className="mono">{p.external_id}</span>
                  </span>
                ) : null}
                {p.source_name && p.source_name !== node.name ? (
                  <span className="muted"> (the device calls it {p.source_name})</span>
                ) : null}
              </td>
            </tr>
            <tr>
              <th>topic</th>
              <td className="mono">{p.topic ?? "—"}</td>
            </tr>
          </tbody>
        </table>
      ) : null}
      <Provenance node={node} />
    </div>
  );
}

// the class a bespoke key is promoted on: the tier, not the subtype
function tierClass(curie: string): string {
  return { site: "rec:Site", building: "rec:Building", level: "rec:Level", room: "rec:Room" }[
    tier(curie)
  ];
}

// --- the page ------------------------------------------------------------------

export default function Tree() {
  const [tree, setTree] = useState<TreeResult | null>(null);
  const [selected, setSelected] = useState<Node | null>(null);
  const [vocab, setVocab] = useState<Vocabulary | null>(null);
  const [owner, setOwner] = useState<string | null>(null);
  const [status, setStatus] = useState<StatusResult | null>(null);
  const [rootOpen, setRootOpen] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const expand: string | null = null; // nothing is dropped here since 0.8.5
  const [showHidden, setShowHiddenState] = useState(SHOW_HIDDEN);
  const [hiddenCount, setHiddenCount] = useState(0);
  const setShowHidden = (v: boolean) => {
    SHOW_HIDDEN = v;
    localStorage.setItem(SHOW_HIDDEN_KEY, v ? "1" : "0");
    setShowHiddenState(v);
  };
  useEffect(() => {
    const load = () => {
      // sites and buildings only, without their facts (0.17.8): floors come
      // when a building is opened, a node's facts when it is clicked
      api.tree(undefined, 1, false, false, SHOW_HIDDEN).then(setTree).catch((e) => setErr(e.message));
      api.hidden().then((h) => setHiddenCount(h.hidden.length)).catch(() => {});
      settingsApi.owner().then((o) => setOwner(o.owner_name)).catch(() => {});
      api.status().then(setStatus).catch(() => {});
    };
    load();
    api.vocabulary().then(setVocab).catch(() => {});
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, [showHidden]);

  // the owner root: not a location, so a Node-shaped stand-in for the bar and the pane
  const ownerNode: Node = {
    id: OWNER_ID,
    name: owner ?? "Owner",
    curie: "owner",
    space_type: null,
    identifiers: {},
    attributes: [],
    children: [],
    child_count: tree?.roots.length ?? 0,
    origin: "source",
    name_origin: "source",
    parent_origin: "source",
    sources: {},
    edits: [],
    defs: [],
    all_attributes: [],
    kind: "location",
    connection: null,
    point: null,
  };

  // edits made from the detail pane (facts, identifiers): commit, then refresh the node
  const [paneBusy, setPaneBusy] = useState(false);
  const [paneErr, setPaneErr] = useState<string | null>(null);
  async function paneEdit(body: EditIn) {
    setPaneBusy(true);
    setPaneErr(null);
    try {
      const r = await api.edit({ ...body, commit: true });
      if (r.problems.length) {
        setPaneErr(r.problems.join("; "));
        return;
      }
      notifyChanged();
      await afterEdit(r, body.target ?? selected?.id ?? null);
    } catch (e) {
      setPaneErr((e as Error).message);
    } finally {
      setPaneBusy(false);
    }
  }

  // A click shows the node at once, then its facts, edits and sources as
  // they arrive: the tree is loaded without them (0.17.8).
  const wanted = useRef<string | null>(null);
  function select(node: Node) {
    wanted.current = node.id;
    setSelected(node);
    api
      .tree(node.id, 0, true, false)
      .then((r) => {
        if (wanted.current === node.id && r.roots[0]) setSelected(r.roots[0]);
      })
      .catch(() => {});
  }

  // after an edit, show the node as it is now (or nothing, if it is gone)
  async function afterEdit(_r: EditResult | null, keepId: string | null) {
    wanted.current = keepId;
    if (!keepId) {
      setSelected(null);
      return;
    }
    try {
      const r = await api.tree(keepId, 0, true, false);
      setSelected(r.roots[0] ?? null);
    } catch {
      setSelected(null);
    }
  }

  return (
    <div className="page-fill">
      <h1>Spatial</h1>
      <p className="sub">Site › Building › Level › Room</p>
      {hiddenCount ? (
        <div className="row" style={{ marginTop: -10, marginBottom: 10 }}>
          <label
            className="switch"
            data-tip="hidden buildings stay in the model and are published; they are only kept out of view"
          >
            <input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} />
            Show hidden ({hiddenCount})
          </label>
        </div>
      ) : null}
      {err ? <div className="err">{err}</div> : null}
      <SplitPanes id="spatial" className="tree-layout" sizes={[1, 1]}>
        <div className="panel tree">
          <div
            className={"tnode root" + (selected?.id === OWNER_ID ? " sel" : "")}
            style={{ paddingLeft: 8 }}
            onClick={() => {
              wanted.current = OWNER_ID;
              setSelected(ownerNode);
            }}
          >
            <span
              className="tw"
              onClick={(e) => {
                e.stopPropagation();
                setRootOpen(!rootOpen);
              }}
            >
              {tree?.roots.length ? (
                rootOpen ? (
                  <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" />
                ) : (
                  <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />
                )
              ) : null}
            </span>
            <span title="the owner">
              <Landmark className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
            </span>
            <span>{owner ?? "Owner"}</span>
            {!owner ? <span className="cls">set in Settings</span> : null}
          </div>
          {tree?.roots.length === 0 ? (
            <div className="detail muted" style={{ paddingLeft: 32 }}>
              No sites yet. Highlight the owner and add one, or drop a file into the agent.
            </div>
          ) : null}
          {rootOpen
            ? tree?.roots.map((r) => (
                <TreeNode
                  key={r.id}
                  node={r}
                  depth={1}
                  selected={selected}
                  onSelect={select}
                  expand={expand}
                />
              ))
            : null}
        </div>
        <div className="tree-side">
          <EditBar node={selected} vocab={vocab} onDone={afterEdit} />
          <div className="panel">
            {selected?.id === OWNER_ID ? (
              <OwnerDetail name={owner} status={status} />
            ) : (
              <>
                {paneErr ? <div className="err">{paneErr}</div> : null}
                <Detail node={selected} onEdit={paneEdit} busy={paneBusy} />
              </>
            )}
          </div>
        </div>
      </SplitPanes>
    </div>
  );
}
