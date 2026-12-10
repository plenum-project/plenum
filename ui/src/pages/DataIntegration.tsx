import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { SplitPanes } from "../Split";
import { BuildingScope } from "../BuildingScope";
import { Empty, Loading } from "../States";
import { useMe, can } from "../auth";
import {
  CHANGED,
  api,
  notifyChanged,
  setScreenContext,
  type ClassOption,
  type EditResult,
  type MechPoint,
  type Meter,
  type MechRef,
  type MechanicalResult,
  type Node,
  type PointRow,
  type PointsResult,
} from "../api";
import ConnectionsPane, { DRAG_MIME, readDrag } from "./ConnectionsPane";
import NamePoints from "../NamePoints";
import PointDetail from "../PointDetail";
import VirtualPoints from "./VirtualPoints";
import ClassPicker from "../ClassPicker";
import UnitPicker from "../UnitPicker";
import { ClassIcon } from "../icons";

// Data integration (0.21.0, docs/data-integration.md): where a device's
// points are joined to the model, so that Mechanical is only for building
// the model. Two tabs:
//
//   Bind    the model on the left (equipment, meters, loops and systems,
//           spaces; one kind or all of them, 0.30.3),
//           the devices on the right. Points are dragged from a device onto
//           what they belong to and named from Brick as they land.
//   Points  every point of the building in one table, to find the ones with
//           no unit and to give several the same class or unit.
//
// A point's own panel (name, unit, how its value is adjusted or converted,
// where it is read from) opens in either.

const SCOPE_KEY = "plenum.integration.building";
const TAB_KEY = "plenum.integration.tab";
type Tab = "bind" | "points" | "virtual";
const TABS: Record<Tab, [string, string]> = {
  bind: ["Bind", "drag a device's points onto the equipment or space they belong to"],
  points: ["Points", "every point of the building in one table"],
  virtual: ["Virtual points", "points Plenum works out from other points by a formula"],
};
type Target = { id: string; name: string; kind: "equipment" | "meter" | "location" | "collection"; curie: string; label: string; depth: number };

// the kinds a point can be put on, as Virtual points names them (0.30.3)
const TARGET_KINDS: [Target["kind"], string][] = [
  ["equipment", "Equipment"],
  ["meter", "Meters"],
  ["collection", "Loops and systems"],
  ["location", "Spaces"],
];
// a point of a meter as the Points list of what is selected shows it
type OwnedPoint = Pick<MechPoint, "id" | "name" | "source_name" | "connection" | "unit">;

// a building's spaces as one indented list
function flatten(nodes: Node[], depth = 0, out: Target[] = []): Target[] {
  for (const n of nodes) {
    if (n.kind !== "location") continue;
    out.push({ id: n.id, name: n.name, kind: "location", curie: n.curie, label: n.space_type ?? "", depth });
    flatten(n.children, depth + 1, out);
  }
  return out;
}

function TargetRow({
  t,
  count,
  selected,
  droppable,
  onSelect,
  onDrop,
}: {
  t: Target;
  count: number;
  selected: boolean;
  droppable: boolean;
  onSelect: () => void;
  onDrop: (ids: string[]) => void;
}) {
  const [over, setOver] = useState(false);
  return (
    <div
      className={"tnode" + (selected ? " sel" : "") + (over ? " over" : "")}
      style={{ paddingLeft: 8 + t.depth * 16 }}
      onClick={onSelect}
      onDragOver={(ev) => {
        if (droppable && ev.dataTransfer.types.includes(DRAG_MIME)) {
          ev.preventDefault();
          ev.dataTransfer.dropEffect = "link";
          setOver(true);
        }
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(ev) => {
        setOver(false);
        const p = droppable ? readDrag(ev) : null;
        if (p) {
          ev.preventDefault();
          onDrop(p.ids);
        }
      }}
    >
      <ClassIcon curie={t.curie} kind={t.kind === "location" ? "location" : "equipment"} />
      <span>{t.name}</span>
      {t.label ? <span className="cls">{t.label}</span> : null}
      {count ? (
        <span className="pill" data-tip={`${count} point${count === 1 ? "" : "s"} bound to it`}>
          {count}
        </span>
      ) : null}
    </div>
  );
}

export default function DataIntegration() {
  const me = useMe();
  const canEdit = can(me, "operator");
  const [params, setParams] = useSearchParams();
  const [scope, setScope] = useState<string>(() => localStorage.getItem(SCOPE_KEY) ?? "");
  const [buildings, setBuildings] = useState<{ id: string; name: string; site: string }[]>([]);
  const [tab, setTab] = useState<Tab>(() => {
    const was = localStorage.getItem(TAB_KEY);
    return was === "points" || was === "virtual" ? was : "bind";
  });
  const [data, setData] = useState<MechanicalResult | null>(null);
  const [spaces, setSpaces] = useState<Target[]>([]);
  const [meters, setMeters] = useState<Meter[]>([]);
  const [only, setOnly] = useState<Target["kind"] | null>(null); // the one kind listed on Bind; null is all
  const [list, setList] = useState<PointsResult | null>(null);
  const [target, setTarget] = useState<string | null>(null); // the equipment, meter, loop or space selected on Bind
  const [pt, setPt] = useState<string | null>(() => params.get("point")); // the point whose panel is open
  const [naming, setNaming] = useState<null | { target: { id: string; name: string }; ids: string[] }>(null);
  const [find, setFind] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // the Points tab
  const [q, setQ] = useState("");
  const [noUnit, setNoUnit] = useState(false);
  const [device, setDevice] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [bulkCls, setBulkCls] = useState<ClassOption | null>(null);
  const [bulkUnit, setBulkUnit] = useState("");
  const [said, setSaid] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [m, p] = await Promise.all([api.mechanical(scope || null), api.points(scope || null)]);
      setData(m);
      setList(p);
      // meters are Utilities', not among Mechanical's equipment: read apart, and
      // the page still works when they cannot be read
      api
        .utilities(scope || null)
        .then((u) => setMeters(u.meters))
        .catch(() => setMeters([]));
    } catch (e) {
      // a remembered building that is gone: fall back to everything
      if (scope) {
        localStorage.removeItem(SCOPE_KEY);
        setScope("");
      } else setErr((e as Error).message);
    }
  }, [scope]);
  useEffect(() => {
    void load();
    const again = () => void load();
    window.addEventListener(CHANGED, again);
    return () => window.removeEventListener(CHANGED, again);
  }, [load]);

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
  useEffect(() => {
    localStorage.setItem(SCOPE_KEY, scope);
    // a building's floors and rooms; with no building chosen, sites and buildings only
    api
      .tree(scope || undefined, scope ? 4 : 1, false, false)
      .then((r) => setSpaces(flatten(scope ? (r.roots[0]?.children ?? []) : r.roots)))
      .catch(() => setSpaces([]));
  }, [scope]);
  useEffect(() => localStorage.setItem(TAB_KEY, tab), [tab]);
  // the point in the address, so a link from Mechanical opens it
  useEffect(() => {
    const now = params.get("point");
    if ((now ?? null) === pt) return;
    const next = new URLSearchParams(params);
    if (pt) next.set("point", pt);
    else next.delete("point");
    setParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pt]);

  const pointsOf = useMemo(() => {
    const m = new Map<string, OwnedPoint[]>();
    const seen = new Set<string>();
    for (const p of data?.points ?? []) {
      seen.add(p.id);
      m.set(p.owner, [...(m.get(p.owner) ?? []), p]);
    }
    // a meter's points are not in Mechanical's list: they come from the table
    for (const p of list?.points ?? [])
      if (p.owner_kind === "meter" && !seen.has(p.id))
        m.set(p.owner_id, [...(m.get(p.owner_id) ?? []), { id: p.id, name: p.name, source_name: p.device_name, connection: p.device, unit: p.unit }]);
    return m;
  }, [data, list]);
  const byId = useMemo(() => new Map((data?.equipment ?? []).map((e) => [e.id, e])), [data]);
  const zoneRooms = useMemo(() => new Map((data?.zones ?? []).map((z) => [z.id, z.rooms])), [data]);
  const rowById = useMemo(() => new Map((list?.points ?? []).map((p) => [p.id, p])), [list]);

  // what a point can be dropped on, in three groups
  const groups = useMemo(() => {
    const f = find.trim().toLowerCase();
    const has = (t: Target) => !f || t.name.toLowerCase().includes(f) || t.label.toLowerCase().includes(f);
    const byName = (a: Target, b: Target) => a.name.localeCompare(b.name, undefined, { numeric: true });
    const equipment: Target[] = (data?.equipment ?? []).map((e) => ({ id: e.id, name: e.name, kind: "equipment" as const, curie: e.curie, label: e.label, depth: 0 }));
    const loops: Target[] = (data?.collections ?? []).map((c) => ({ id: c.id, name: c.name, kind: "collection" as const, curie: c.curie, label: c.label, depth: 0 }));
    const metered: Target[] = meters.map((m) => ({ id: m.id, name: m.name, kind: "meter" as const, curie: m.curie, label: m.utility_label || m.label, depth: 0 }));
    const rows: Record<Target["kind"], Target[]> = {
      equipment: equipment.filter(has).sort(byName),
      meter: metered.filter(has).sort(byName),
      collection: loops.filter(has).sort(byName),
      // a search flattens the spaces: an indent under a row that is not shown says nothing
      location: f ? spaces.filter(has).map((s) => ({ ...s, depth: 0 })) : spaces,
    };
    return TARGET_KINDS.map(([kind, title]) => ({ kind, title, rows: rows[kind] }));
  }, [data, spaces, meters, find]);
  const targets = useMemo(() => new Map(groups.flatMap((g) => g.rows).map((t) => [t.id, t])), [groups]);
  // what a virtual point can belong to: the same, whatever the find box says
  const owners = useMemo(() => {
    const eq = (data?.equipment ?? []).map((e) => ({ id: e.id, name: e.name, kind: "equipment", label: e.label }));
    const loops = (data?.collections ?? []).map((c) => ({ id: c.id, name: c.name, kind: "collection", label: c.label }));
    const byName = (a: { name: string }, b: { name: string }) => a.name.localeCompare(b.name, undefined, { numeric: true });
    return [...eq.sort(byName), ...loops.sort(byName), ...spaces.map((s) => ({ id: s.id, name: s.name, kind: "location", label: s.label }))];
  }, [data, spaces]);
  const chosen = target ? (targets.get(target) ?? null) : null;

  // the rooms an equipment serves: where one of its sensors may be
  const roomsOf = (ownerId: string | null | undefined): MechRef[] => {
    const e = ownerId ? byId.get(ownerId) : undefined;
    return e ? [...e.feeds, ...e.fed_by].filter((r) => r.kind === "location").flatMap((r) => zoneRooms.get(r.id) ?? [r]) : [];
  };
  const ptRow = pt ? rowById.get(pt) : undefined;

  useEffect(() => {
    setScreenContext({
      workflow: "Data integration",
      building: data?.scope?.name,
      tab: TABS[tab][0],
      selected: chosen ? `${chosen.name} (${chosen.label || chosen.kind})` : undefined,
      selected_point: ptRow ? `${ptRow.name} of ${ptRow.owner} (id ${ptRow.id})` : undefined,
      points_picked: tab === "points" && picked.size ? String(picked.size) : undefined,
    });
  }, [data, tab, chosen, ptRow, picked]);

  async function run(fn: () => Promise<{ problems: string[] }>, then?: () => void) {
    setBusy(true);
    setErr(null);
    setSaid(null);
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
  const drop = (t: Target, ids: string[]) => {
    if (!canEdit || !ids.length) return;
    setTarget(t.id);
    setPt(null);
    setNaming({ target: { id: t.id, name: t.name }, ids });
  };

  // --- Bind: what is selected, and its points -----------------------------------
  function ownerPanel(t: Target) {
    const points = pointsOf.get(t.id) ?? [];
    return (
      <div className="panel">
        <div className="detail">
          <h2>
            <ClassIcon curie={t.curie} kind={t.kind === "location" ? "location" : "equipment"} size={18} /> {t.name}
          </h2>
          <div className="muted">{t.label}</div>
          <div
            className={"points-list" + (canEdit ? " droppable" : "")}
            onDragOver={(ev) => {
              if (canEdit && ev.dataTransfer.types.includes(DRAG_MIME)) {
                ev.preventDefault();
                ev.dataTransfer.dropEffect = "link";
              }
            }}
            onDrop={(ev) => {
              const p = canEdit ? readDrag(ev) : null;
              if (p) {
                ev.preventDefault();
                drop(t, p.ids);
              }
            }}
          >
            <h3 data-tip="drag them here from a device on the right">Points</h3>
            {points.length === 0 ? <div className="muted small">none yet: drag them here from a device</div> : null}
            {points.map((p) => (
              <div key={p.id} className="row link-row">
                <ClassIcon curie="brick:Point" kind="point" />
                <a
                  href="#"
                  data-tip="what it has: name, unit, how its value is adjusted, where it is read from"
                  onClick={(e) => {
                    e.preventDefault();
                    setPt(p.id);
                  }}
                >
                  {p.name}
                </a>
                <span className="cls" data-tip="the device it is read from, and its name there">
                  {p.connection ?? ""}
                  {p.source_name ? ` · ${p.source_name}` : ""}
                  {p.unit ? ` · ${p.unit}` : ""}
                </span>
                {rowById.get(p.id)?.adjustment ? (
                  <span className="pill" data-tip="how its number is made from what the device sends">
                    {rowById.get(p.id)!.adjustment}
                  </span>
                ) : null}
                {canEdit ? (
                  <button
                    className="small"
                    disabled={busy}
                    data-tip={`take it off ${t.name}; it stays on its device`}
                    onClick={() => void run(() => api.bindEdit({ action: "unbind", point: p.id, commit: true }) as unknown as Promise<EditResult>)}
                  >
                    Remove
                  </button>
                ) : null}
              </div>
            ))}
          </div>
        </div>
      </div>
    );
  }

  function bindTab() {
    return (
      <SplitPanes id="integration.bind" className="tree-layout three" sizes={[1, 1.1, 0.9]}>
        <div className="panel conn-pane">
          <input
            type="search"
            value={find}
            placeholder="Find equipment, a meter, a loop or a space"
            aria-label="find what to bind to"
            onChange={(e) => setFind(e.target.value)}
          />
          <div className="find-kinds bind-kinds" role="group" aria-label="narrow by kind">
            <button type="button" className={"chip" + (only ? "" : " on")} data-tip="everything a point can be put on" onClick={() => setOnly(null)}>
              All <span className="muted">{groups.reduce((n, g) => n + g.rows.length, 0)}</span>
            </button>
            {groups.map((g) => (
              <button type="button" key={g.kind} className={"chip" + (only === g.kind ? " on" : "")} onClick={() => setOnly(only === g.kind ? null : g.kind)}>
                {g.title} <span className="muted">{g.rows.length}</span>
              </button>
            ))}
          </div>
          <div className="conn-list bind-targets">
            {groups.filter((g) => !only || g.kind === only).map((g) => (
              <div key={g.title}>
                <div className="tnode root group-head">
                  {g.title} <span className="cls">{g.rows.length}</span>
                </div>
                {g.rows.length === 0 ? <div className="muted small group-empty">{find.trim() ? "none match" : "none yet"}</div> : null}
                {g.rows.map((t) => (
                  <TargetRow
                    key={t.id}
                    t={t}
                    count={(pointsOf.get(t.id) ?? []).length}
                    selected={t.id === target && !pt}
                    droppable={canEdit}
                    onSelect={() => {
                      setTarget(t.id);
                      setPt(null);
                      setErr(null);
                    }}
                    onDrop={(ids) => drop(t, ids)}
                  />
                ))}
              </div>
            ))}
          </div>
        </div>
        <div className="tree-side">
          {pt ? (
            <PointDetail id={pt} canEdit={canEdit} rooms={roomsOf(ptRow?.owner_id)} onClose={() => setPt(null)} />
          ) : chosen ? (
            ownerPanel(chosen)
          ) : (
            <div className="panel">
              <Empty>
                Choose an equipment, a meter, a loop or a space on the left to see its points. To bind points, open a device on the right and drag its points onto what they
                belong to.
              </Empty>
            </div>
          )}
        </div>
        <ConnectionsPane />
      </SplitPanes>
    );
  }

  // --- Points: every point in one table ---------------------------------------
  const devices = useMemo(() => [...new Set((list?.points ?? []).map((p) => p.device ?? "").filter(Boolean))].sort(), [list]);
  const shown = useMemo(() => {
    const f = q.trim().toLowerCase();
    return (list?.points ?? []).filter(
      (p) =>
        (!noUnit || !p.unit) &&
        (!device || p.device === device) &&
        (!f || [p.name, p.owner, p.device, p.device_name, p.class_label].some((v) => (v ?? "").toLowerCase().includes(f))),
    );
  }, [list, q, noUnit, device]);
  const pickedShown = shown.filter((p) => picked.has(p.id));

  function setMany(body: { brick_class?: string; unit?: string }, what: string) {
    const ids = pickedShown.map((p) => p.id);
    void run(async () => {
      const r = await api.setPoints(ids, body);
      if (!r.problems.length)
        setSaid(`${r.changed.length} point${r.changed.length === 1 ? "" : "s"} now ${what}` + (r.unchanged ? `; ${r.unchanged} already were` : ""));
      return r;
    });
  }

  function storePill(p: PointRow) {
    const tip =
      p.store === "flowing"
        ? "its samples are going to the analytics store"
        : p.store === "held"
          ? "changed since it was published: its samples wait until the building's points are published again (Publish)"
          : "its building's point data has not been started (Publish)";
    return (
      <span className={"pill " + (p.store === "flowing" ? "ok" : p.store === "held" ? "advisory" : "")} data-tip={tip}>
        {p.store}
      </span>
    );
  }

  function pointsTab() {
    const all = shown.length > 0 && pickedShown.length === shown.length;
    return (
      <SplitPanes id={"integration.points." + (pt ? "open" : "list")} className="tree-layout" sizes={pt ? [1.6, 1] : [1]}>
        <div className="panel pts-table">
          <div className="row q-filters">
            <input type="search" value={q} placeholder="Find by name, owner or device" aria-label="find points" onChange={(e) => setQ(e.target.value)} />
            <select className="small" value={device} aria-label="device" onChange={(e) => setDevice(e.target.value)}>
              <option value="">Every device</option>
              {devices.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
            <label className="row" style={{ gap: 6 }} data-tip="only the points with no unit">
              <input type="checkbox" checked={noUnit} onChange={(e) => setNoUnit(e.target.checked)} />
              No unit{list?.no_unit ? ` (${list.no_unit})` : ""}
            </label>
            <span className="muted small">
              {shown.length} of {list?.total ?? 0} points
              {list?.held ? ` · ${list.held} held` : ""}
            </span>
          </div>
          {canEdit && pickedShown.length ? (
            <div className="row bulk-bar">
              <b>{pickedShown.length} chosen</b>
              <ClassPicker kind="Point" value={bulkCls} placeholder="a class for them" onChange={setBulkCls} />
              <button className="small" disabled={busy || !bulkCls} data-tip="give every chosen point this class; each keeps its qualifier" onClick={() => bulkCls && setMany({ brick_class: bulkCls.curie }, bulkCls.label)}>
                Set class
              </button>
              <span data-tip="a label only: it does not convert the value">
                <UnitPicker value={bulkUnit} placeholder="a unit for them" onChange={setBulkUnit} />
              </span>
              <button className="small" disabled={busy || !bulkUnit} data-tip="give every chosen point this unit. A label: nothing is converted" onClick={() => setMany({ unit: bulkUnit }, `in ${bulkUnit}`)}>
                Set unit
              </button>
              <button className="small" onClick={() => setPicked(new Set())}>
                Clear
              </button>
            </div>
          ) : null}
          {said ? <div className="muted small">{said}</div> : null}
          <div className="pts-scroll">
            {!list ? (
              <Loading />
            ) : shown.length === 0 ? (
              <Empty>{list.total === 0 ? "No points are bound yet. Bind them on the Bind tab." : "No point matches."}</Empty>
            ) : (
              <table className="thin points-all">
                <thead>
                  <tr>
                    {canEdit ? (
                      <th>
                        <input
                          type="checkbox"
                          checked={all}
                          aria-label="choose every point shown"
                          onChange={(e) => setPicked(e.target.checked ? new Set(shown.map((p) => p.id)) : new Set())}
                        />
                      </th>
                    ) : null}
                    <th>Point</th>
                    <th>Belongs to</th>
                    {scope ? null : <th>Building</th>}
                    <th>Unit</th>
                    <th data-tip="how its number is made from what the device sends">Value</th>
                    <th>Device</th>
                    <th>Name on the device</th>
                    <th data-tip="whether its samples are going to the analytics store">Store</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((p) => (
                    <tr key={p.id} className={p.id === pt ? "sel" : ""}>
                      {canEdit ? (
                        <td>
                          <input
                            type="checkbox"
                            checked={picked.has(p.id)}
                            aria-label={`choose ${p.name} of ${p.owner}`}
                            onChange={(e) => {
                              const next = new Set(picked);
                              if (e.target.checked) next.add(p.id);
                              else next.delete(p.id);
                              setPicked(next);
                            }}
                          />
                        </td>
                      ) : null}
                      <td>
                        <a
                          href="#"
                          data-tip={p.curie}
                          onClick={(e) => {
                            e.preventDefault();
                            setPt(p.id === pt ? null : p.id);
                          }}
                        >
                          {p.name}
                        </a>
                      </td>
                      <td>
                        {p.owner} <span className="cls">{p.owner_kind}</span>
                      </td>
                      {scope ? null : <td>{p.building}</td>}
                      <td>{p.unit ?? (p.kind === "number" ? <span className="pill advisory">no unit</span> : <span className="muted">{p.kind}</span>)}</td>
                      <td>{p.adjustment ?? <span className="muted">as sent</span>}</td>
                      <td>{p.device ?? ""}</td>
                      <td>{p.device_name ?? ""}</td>
                      <td>{storePill(p)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
        {pt ? (
          <div className="tree-side">
            <PointDetail id={pt} canEdit={canEdit} rooms={roomsOf(ptRow?.owner_id)} onClose={() => setPt(null)} />
          </div>
        ) : null}
      </SplitPanes>
    );
  }

  return (
    <div className="page-fill">
      <BuildingScope
        title="Data integration"
        value={scope}
        buildings={buildings}
        onChange={(id) => {
          setScope(id);
          setTarget(null);
          setPt(null);
          setPicked(new Set());
        }}
      >
        <div className="seg" role="group" aria-label="tab">
          {(["bind", "points", "virtual"] as const).map((t) => (
            <button key={t} className={tab === t ? "active" : ""} data-tip={TABS[t][1]} onClick={() => setTab(t)}>
              {TABS[t][0]}
            </button>
          ))}
        </div>
      </BuildingScope>
      {err ? <div className="err">{err}</div> : null}
      {!data ? (
        <Loading />
      ) : tab === "bind" ? (
        bindTab()
      ) : tab === "points" ? (
        pointsTab()
      ) : (
        <VirtualPoints building={scope} buildingName={data?.scope?.name} owners={owners} canEdit={canEdit} />
      )}
      {naming ? <NamePoints target={naming.target} ids={naming.ids} onClose={() => setNaming(null)} /> : null}
    </div>
  );
}
