import { Suspense, lazy, useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { SplitPanes } from "../Split";
import { Link } from "react-router-dom";
import PointDetail from "../PointDetail";
import { ChevronDown, ChevronRight, Cog, CornerDownRight, CornerLeftUp, Layers, MapPin, Puzzle, Repeat, Workflow, X } from "lucide-react";
import {
  CHANGED,
  api,
  notifyChanged,
  setScreenContext,
  type ClassOption,
  type EditResult,
  type LoopDirection,
  type LoopJoin,
  type MechCollection,
  type MechEquipment,
  type MechPoint,
  type MechRef,
  type MechZone,
  type MechanicalResult,
  type Node,
} from "../api";
import { can, useMe } from "../auth";
import ClassPicker from "../ClassPicker";
import HistorianId from "../HistorianId";
import MediumSelect from "../MediumSelect";
import Connections from "../S223Connections";
import Aliases from "../Aliases";
import EquipmentFacts from "../EquipmentFacts";
import Service from "../Service";
import { withBuilding } from "../shown";
import { ClassIcon } from "../icons";
import { useUndo, type Undoable } from "../diagram";
import { Empty, Loading } from "../States";
import { BuildingScope } from "../BuildingScope";

// Mechanical (decisions 2026-11-09). Equipment is built here on its
// own, top-down: a plant, its parts, what it feeds, what those feed, down to
// the rooms. The tree on the left is mechanical, not spatial; the Spaces pane
// on the right is where an equipment is tied to the rooms it feeds. Links are
// made from the mechanical side: select the equipment, say what it feeds.
//
// An equipment fed by two others (an air handler by the chiller plant and the
// boiler plant) shows under both and is one equipment: same id, same detail.
//
// What an equipment is fed *with* is Brick's loops and systems (decisions
// 2026-11-10), listed under the equipment tree: a loop is the equipment on one
// circuit (chilled water, hot water, an air path), a system is what loops
// belong to. Nothing about the medium is put on a feeds link.
//
// Feeds runs both ways between equipment and spaces: a supply box feeds a room,
// a room feeds its exhaust box. The Spaces pane has both.
//
// A supply box and its exhaust partner serve the same rooms, and Brick says so
// with an HVAC zone (0.12.0): the supply box feeds the zone, the zone feeds the
// exhaust box, and the zone holds the rooms once. The Equipment tab lists the
// equipment by what feeds it, or by zone: floor, zone, its boxes and rooms.
//
// Points are listed in the tree under the equipment or the space whose they
// are (0.8.6), and a point selected there shows what it has and can be changed:
// what it is, its qualifier, its unit, where it is.

const ROOT = "__equipment__";
const LOOPS = "__loops__";
const SPACES = "__spaces__";
const OPEN = new Set<string>(); // open rows, by path, so a reload keeps them
const FIND_MAX = 200;
const OPEN_IDS = new Set<string>(); // equipment something was just added under: open wherever it shows
const FOLDED = new Set<string>(); // rows open at first (a system with its loops) that someone folded
const SCOPE_KEY = "draft.mechanical.scope";
const TAB_KEY = "draft.mechanical.tab";
const VIEW_KEY = "draft.mechanical.view";
const OUT_KEY = "draft.mechanical.show-out-of-service";

// The model without the equipment out of service (0.45.0), unless they are to
// be shown: gone from every list, loop and diagram, with their points. What
// they fed or held starts a tree of its own. `keep` stays (the one selected).
function withoutOut(m: MechanicalResult | null, show: boolean, keep: string | null): MechanicalResult | null {
  if (!m || show) return m;
  const out = new Set(m.equipment.filter((e) => e.in_service === false && e.id !== keep).map((e) => e.id));
  if (!out.size) return m;
  const equipment = m.equipment.filter((e) => !out.has(e.id));
  const orphan = (e: MechEquipment) =>
    (e.part_of && out.has(e.part_of.id)) ||
    (e.fed_by.some((f) => f.kind === "equipment") && e.fed_by.every((f) => f.kind !== "equipment" || out.has(f.id)));
  const roots = [...m.roots.filter((id) => !out.has(id)), ...equipment.filter((e) => !m.roots.includes(e.id) && orphan(e)).map((e) => e.id)];
  return {
    ...m,
    equipment,
    roots,
    collections: m.collections.map((c) => {
      const kept = c.members.map((x, i) => [x, i] as const).filter(([x]) => !out.has(x.id));
      return {
        ...c,
        members: kept.map(([x]) => x),
        member_names: c.member_names ? kept.map(([, i]) => c.member_names![i]) : c.member_names,
        sources: c.sources?.filter((id) => !out.has(id)),
      };
    }),
    points: m.points.filter((p) => !(p.owner_kind === "equipment" && out.has(p.owner))),
  };
}
const BY_KEY = "draft.mechanical.by";
const LOOP_KEY = "draft.mechanical.loop";

// `VAV-421` -> `Zone 421`: the box's own number, without its type
const zoneName = (box: string) => "Zone " + (box.trim().replace(/^[A-Za-z]+[\s\-_.]*/, "") || box.trim());

// the line diagram and its layout engine load only when the diagram is opened
const MechDiagram = lazy(() => import("../MechDiagram"));

type Via = "root" | "part" | "feeds" | "exhaust";

// a space feeds it: an exhaust or return box. That side is shown from the fan
// down, so a box sits under the fan it feeds.
const exhaustSide = (e: MechEquipment) => e.fed_by.some((f) => f.kind === "location");

// what every row of the tree needs to list points under itself
export type Pts = {
  of: Map<string, MechPoint[]>; // owner id -> its points
  selected: string | null; // the selected point
  onSelect: (p: MechPoint, space?: MechRef) => void; // `space`: the owner, when it is one
  rooms?: Map<string, MechRef[]>; // zone id -> its rooms, listed under the zone
  // Trends (0.22.0): the same lists with a tick box on each point, and nothing
  // else to select. `stored`: the points with samples in the analytics store.
  tick?: { on: Set<string>; stored: Set<string> | null; toggle: (p: MechPoint) => void };
};

export function PointRows({ points, depth, pts, space }: { points: MechPoint[]; depth: number; pts: Pts; space?: MechRef }) {
  return (
    <>
      {points.map((p) => (
        <div
          key={"pt" + p.id}
          className={
            "tnode pt-leaf" +
            (pts.selected === p.id ? " sel" : "") +
            (pts.tick?.stored && !pts.tick.stored.has(p.id) ? " not-stored" : "")
          }
          style={{ paddingLeft: 8 + depth * 16 }}
          data-tip={
            pts.tick?.stored && !pts.tick.stored.has(p.id)
              ? "no samples in the analytics store: its building's point data is not published yet"
              : [p.connection, p.source_name].filter(Boolean).join(" · ") || undefined
          }
          onClick={() => (pts.tick ? pts.tick.toggle(p) : pts.onSelect(p, space))}
        >
          {pts.tick ? (
            <span className="tw">
              <input type="checkbox" checked={pts.tick.on.has(p.id)} readOnly aria-label={`show ${p.name}`} />
            </span>
          ) : (
            <span className="tw" />
          )}
          <ClassIcon curie="brick:Point" kind="point" />
          <span>{p.name}</span>
          <span className="cls">
            {p.source_name ?? ""}
            {p.unit ? ` · ${p.unit}` : ""}
            {p.located_in ? ` · in ${p.located_in.name}` : ""}
          </span>
        </div>
      ))}
    </>
  );
}

// a row that opens to its own points and nothing else (0.18.10): a box in the
// by-zone list, equipment on no zone or no loop, a loop or a system. What the
// equipment feeds is the feeds list's to show.
export function OwnerRow({
  id,
  open0,
  depth,
  selected,
  tip,
  pts,
  onSelect,
  children,
  nested,
}: {
  id: string;
  open0: string; // which list it is in, so the same equipment opens separately in each
  depth: number;
  selected: boolean;
  tip?: string;
  pts: Pts;
  onSelect: (id: string) => void;
  children: ReactNode; // its icon, name and class
  nested?: ReactNode; // rows under it besides its points (a system's loops): open until folded
}) {
  const key = open0 + "/" + id;
  const own = pts.of.get(id) ?? [];
  const opens = own.length > 0 || !!nested;
  const [open, setOpenState] = useState(OPEN.has(key) || OPEN_IDS.has(id) || (!!nested && !FOLDED.has(key)));
  useEffect(() => {
    if ((OPEN.has(key) || OPEN_IDS.has(id)) && !open) setOpenState(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, pts.of]);
  const setOpen = (v: boolean) => {
    if (v) {
      OPEN.add(key);
      FOLDED.delete(key);
    } else {
      OPEN.delete(key);
      OPEN_IDS.delete(id);
      FOLDED.add(key);
    }
    setOpenState(v);
  };
  return (
    <div>
      <div
        className={"tnode" + (selected ? " sel" : "")}
        style={{ paddingLeft: 8 + depth * 16 }}
        data-tip={tip}
        onClick={() => (pts.tick ? opens && setOpen(!open) : onSelect(id))}
      >
        <span
          className="tw"
          onClick={(ev) => {
            ev.stopPropagation();
            if (opens) setOpen(!open);
          }}
        >
          {opens ? (
            open ? (
              <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" />
            ) : (
              <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />
            )
          ) : null}
        </span>
        {children}
      </div>
      {open ? <PointRows points={own} depth={depth + 1} pts={pts} /> : null}
      {open ? nested : null}
    </div>
  );
}

// a room under the equipment that feeds it: takes points, and lists its own
export function SpaceLeaf({
  s,
  feeder,
  depth,
  path,
  selected,
  pts,
  onSelect,
}: {
  s: MechRef;
  feeder: string;
  depth: number;
  path: string;
  selected: boolean;
  pts: Pts;
  onSelect: (space: MechRef) => void;
}) {
  const own = pts.of.get(s.id) ?? [];
  const rooms = pts.rooms?.get(s.id) ?? []; // a zone's rooms
  const kids = own.length + rooms.length;
  const [open, setOpenState] = useState(OPEN.has(path) || OPEN_IDS.has(s.id));
  useEffect(() => {
    if (OPEN_IDS.has(s.id) && !open) setOpenState(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pts.of]);
  const setOpen = (v: boolean) => {
    if (v) OPEN.add(path);
    else {
      OPEN.delete(path);
      OPEN_IDS.delete(s.id);
    }
    setOpenState(v);
  };
  return (
    <>
      <div
        className={"tnode space-leaf" + (selected ? " sel" : "")}
        style={{ paddingLeft: 8 + depth * 16 }}
        data-tip={feeder}
        onClick={() => onSelect(s)}
      >
        <span
          className="tw"
          onClick={(ev) => {
            ev.stopPropagation();
            if (kids) setOpen(!open);
          }}
        >
          {kids ? (
            open ? (
              <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" />
            ) : (
              <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />
            )
          ) : null}
        </span>
        <ClassIcon curie={s.curie} />
        <span>{s.name}</span>
        <span className="cls">{s.label}</span>
        {rooms.length ? (
          <span className="pill" data-tip={rooms.map((r) => r.name).join(", ")}>
            {rooms.length} room{rooms.length === 1 ? "" : "s"}
          </span>
        ) : null}
      </div>
      {open ? <PointRows points={own} depth={depth + 1} pts={pts} space={s} /> : null}
      {open
        ? rooms.map((r) => (
            <SpaceLeaf key={r.id} s={r} feeder={`${r.name} is in ${s.name}`} depth={depth + 1} path={path + "/" + r.id} selected={false} pts={pts} onSelect={onSelect} />
          ))
        : null}
    </>
  );
}

// a loop's joins to other loops, once each: where its water comes from, where
// it goes, and (0.45.0) both ways, as one line
function joinsOf(c: MechCollection): (LoopJoin & { side: "from" | "to" })[] {
  const out: (LoopJoin & { side: "from" | "to" })[] = [];
  for (const j of c.supplied_by ?? []) out.push({ ...j, side: "from" });
  for (const j of c.supplies ?? []) if (!(j.both && out.some((o) => o.loop.id === j.loop.id))) out.push({ ...j, side: "to" });
  return out;
}

// out of service (0.45.0): said beside the name, with the day it went out
export function OutOfService({ e }: { e: MechEquipment }) {
  if (e.in_service !== false) return null;
  return (
    <span className="pill" data-tip={"out of service: its points are not read" + (e.service_note ? `. ${e.service_note}` : "")}>
      out of service{e.service_changed_on ? ` since ${e.service_changed_on}` : ""}
    </span>
  );
}

export function EquipmentRow({
  id,
  via,
  depth,
  path,
  byId,
  scope,
  selected,
  onSelect,
  onSelectSpace,
  pts,
  closed = false,
}: {
  id: string;
  pts: Pts;
  closed?: boolean; // a search result: starts folded however deep it is
  onSelectSpace: (space: MechRef) => void; // a room under the equipment that feeds it
  scope: string; // the building being shown, "" for all
  via: Via;
  depth: number;
  path: string[]; // ids from the top down to (not including) this row
  byId: Map<string, MechEquipment>;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const e = byId.get(id);
  const key = [...path, id].join("/");
  const [open, setOpenState] = useState((depth <= 0 && !closed) || OPEN.has(key) || OPEN_IDS.has(id));
  useEffect(() => {
    if ((OPEN.has(key) || OPEN_IDS.has(id)) && !open) setOpenState(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, byId]);
  if (!e) return null;
  const loop = path.includes(id); // already shown on the way down: name it, do not open it again
  const parts = e.parts.filter((p) => byId.has(p.id));
  // an exhaust box does not repeat the fan it feeds: that is the row above it
  const fedEquipment = e.feeds.filter(
    (f) => f.kind === "equipment" && byId.has(f.id) && !(exhaustSide(e) && path.includes(f.id)),
  );
  const fedSpaces = e.feeds.filter((f) => f.kind === "location");
  // the exhaust boxes that feed it, under the fan
  const drawsFrom = e.fed_by.filter((f) => f.kind === "equipment" && byId.has(f.id) && exhaustSide(byId.get(f.id)!));
  const own = pts.of.get(id) ?? [];
  const kids = loop ? 0 : own.length + parts.length + fedEquipment.length + drawsFrom.length + fedSpaces.length;
  const setOpen = (v: boolean) => {
    if (v) OPEN.add(key);
    else {
      OPEN.delete(key);
      OPEN_IDS.delete(id);
    }
    setOpenState(v);
  };
  const next = [...path, id];
  return (
    <div>
      <div
        className={"tnode" + (selected === id && !pts.selected ? " sel" : "") + (e.edge ? " edge" : "") + (e.in_service === false ? " out" : "")}
        style={{ paddingLeft: 8 + depth * 16 }}
        onClick={() => onSelect(id)}
      >
        <span
          className="tw"
          onClick={(ev) => {
            ev.stopPropagation();
            if (kids) setOpen(!open);
          }}
        >
          {kids ? (
            open ? (
              <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" />
            ) : (
              <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />
            )
          ) : null}
        </span>
        <span data-tip={via === "part" ? "a part of the equipment above" : via === "feeds" ? "fed by the equipment above" : via === "exhaust" ? "feeds the equipment above" : e.curie}>
          {via === "part" ? (
            <Puzzle className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
          ) : via === "feeds" ? (
            <CornerDownRight className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
          ) : via === "exhaust" ? (
            <CornerLeftUp className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
          ) : (
            <Cog className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
          )}
        </span>
        {/* where buildings mix (another building at this one's edge, or the whole
            site at the top), the building goes in front of the name (0.45.0) */}
        {e.building && (e.edge || (scope ? e.building.id !== scope : via === "root")) ? (
          <span
            data-tip={
              e.edge
                ? `in ${e.building.name}, another building: shown where this building's links reach it, and not beyond`
                : `in ${e.building.name}`
            }
          >
            {withBuilding(e.name, e.building)}
          </span>
        ) : (
          <span>{e.name}</span>
        )}
        <span className="cls">{e.label}</span>
        <OutOfService e={e} />
        {via === "part" ? <span className="pill">part</span> : null}
        {e.fed_by.some((f) => f.kind === "location") ? (
          <span className="cls" data-tip="a space feeds it: the exhaust or return side">
            ← {e.fed_by.filter((f) => f.kind === "location").map((f) => f.name).join(", ")}
          </span>
        ) : null}
        {e.fed_by.length > 1 && drawsFrom.length < e.fed_by.length ? (
          <span className="pill" data-tip={"fed by " + e.fed_by.map((f) => f.name).join(", ")}>
            {e.fed_by.length} sources
          </span>
        ) : null}
        {loop ? <span className="pill" data-tip="it is already shown above in this chain">loop</span> : null}
      </div>
      {open && !loop ? (
        <>
          <PointRows points={own} depth={depth + 1} pts={pts} />
          {parts.map((p) => (
            <EquipmentRow key={"p" + p.id} id={p.id} via="part" depth={depth + 1} path={next} byId={byId} scope={scope} selected={selected} onSelect={onSelect} onSelectSpace={onSelectSpace} pts={pts} />
          ))}
          {fedEquipment.map((f) => (
            <EquipmentRow key={"f" + f.id} id={f.id} via="feeds" depth={depth + 1} path={next} byId={byId} scope={scope} selected={selected} onSelect={onSelect} onSelectSpace={onSelectSpace} pts={pts} />
          ))}
          {drawsFrom.map((f) => (
            <EquipmentRow key={"x" + f.id} id={f.id} via="exhaust" depth={depth + 1} path={next} byId={byId} scope={scope} selected={selected} onSelect={onSelect} onSelectSpace={onSelectSpace} pts={pts} />
          ))}
          {fedSpaces.map((sp) => (
            <SpaceLeaf
              key={"s" + sp.id}
              s={sp}
              feeder={`${e.name} feeds ${sp.name}`}
              depth={depth + 1}
              path={[...next, sp.id].join("/")}
              selected={selected === sp.id && !pts.selected}
              pts={pts}
              onSelect={onSelectSpace}
             
            />
          ))}
        </>
      ) : null}
    </div>
  );
}

// --- the Spaces pane: the spatial tree, to say what an equipment feeds ----------

function SpaceRow({
  node,
  depth,
  feeders,
  fedFrom,
  mode,
  equipment,
  zone,
  placing,
  busy,
  canEdit,
  onToggle,
  onPlace,
}: {
  zone: MechZone | null; // the zone whose rooms a tick says: the one selected, or the selected box's
  node: Node;
  depth: number;
  feeders: Map<string, MechRef[]>; // location id -> the equipment that feed it
  fedFrom: Map<string, MechRef[]>; // location id -> the equipment it feeds (exhaust, return)
  mode: "feeds" | "fedby"; // what a tick means: the equipment feeds the space, or the space feeds it
  equipment: MechEquipment | null; // the one selected in the tree
  placing: boolean; // choosing where the equipment physically is
  busy: boolean;
  canEdit: boolean;
  onToggle: (space: Node, on: boolean) => void;
  onPlace: (space: Node) => void;
}) {
  const [open, setOpen] = useState(depth < 1);
  const [children, setChildren] = useState<Node[] | null>(null);
  const spaces = (children ?? node.children).filter((c) => c.kind === "location");
  const mayHaveMore = children === null && node.child_count > node.children.length;
  useEffect(() => {
    if (open && mayHaveMore) {
      api
        .tree(node.id, 1, false)
        .then((r) => setChildren(r.roots[0]?.children ?? []))
        .catch(() => setChildren(node.children));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, node.id]);
  const fedBy = feeders.get(node.id) ?? [];
  const feedsTo = fedFrom.get(node.id) ?? [];
  const linked = mode === "feeds" ? fedBy : feedsTo;
  const fedByThis = zone ? zone.rooms.some((r) => r.id === node.id) : !!equipment && linked.some((f) => f.id === equipment.id);
  const says = (on: boolean) =>
    zone
      ? `${node.name} is in ${zone.name}` + (on ? " — untick to take it out" : "")
      : equipment
      ? (mode === "feeds" ? `${equipment.name} feeds ${node.name}` : `${node.name} feeds ${equipment.name}`) +
        (on ? " — untick to remove" : "")
      : "";
  const expandable = spaces.length > 0 || mayHaveMore;
  return (
    <div>
      <div
        className={"tnode space" + (fedByThis ? " fed-here" : "") + (placing ? " placing" : "")}
        style={{ paddingLeft: 8 + depth * 14 }}
        onClick={() => (placing ? onPlace(node) : expandable ? setOpen(!open) : undefined)}
        data-tip={placing && equipment ? `${equipment.name} is physically in ${node.name}` : undefined}
      >
        <span
          className="tw"
          onClick={(e) => {
            e.stopPropagation();
            if (expandable) setOpen(!open);
          }}
        >
          {expandable ? (
            open ? (
              <ChevronDown size={16} strokeWidth={2.25} aria-label="collapse" />
            ) : (
              <ChevronRight size={16} strokeWidth={2.25} aria-label="expand" />
            )
          ) : null}
        </span>
        {(equipment || zone) && canEdit && !placing ? (
          <input
            type="checkbox"
            checked={fedByThis}
            disabled={busy}
            data-tip={says(fedByThis)}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => onToggle(node, e.target.checked)}
          />
        ) : null}
        <ClassIcon curie={node.curie} />
        <span>{node.name}</span>
        {fedBy.length ? (
          <span className="cls fed" data-tip={"fed by " + fedBy.map((f) => f.name).join(", ")}>
            ● {fedBy.map((f) => f.name).join(", ")}
          </span>
        ) : null}
        {feedsTo.length ? (
          <span className="cls feedsto" data-tip={"feeds " + feedsTo.map((f) => f.name).join(", ")}>
            → {feedsTo.map((f) => f.name).join(", ")}
          </span>
        ) : null}
      </div>
      {open
        ? spaces.map((c) => (
            <SpaceRow key={c.id} node={c} depth={depth + 1} feeders={feeders} fedFrom={fedFrom} mode={mode} equipment={equipment} zone={zone} placing={placing} busy={busy} canEdit={canEdit} onToggle={onToggle} onPlace={onPlace} />
          ))
        : null}
    </div>
  );
}

// --- the Spaces tab: the spatial tree as somewhere to put points. A point that
// measures the space itself (building pressure), or a sensor that belongs to
// no equipment, goes on the space (decisions 2026-11-10) ----

export function PlaceRow({
  node,
  depth,
  selected,
  onSelect,
  pts,
}: {
  node: Node;
  depth: number;
  selected: string | null;
  onSelect: (space: MechRef) => void;
  pts: Pts;
}) {
  const [open, setOpen] = useState(depth < 1 || OPEN_IDS.has(node.id));
  const own = pts.of.get(node.id) ?? [];
  const me: MechRef = { id: node.id, name: node.name, curie: node.curie, kind: "location", label: "" };
  useEffect(() => {
    if (OPEN_IDS.has(node.id) && !open) setOpen(true); // points were just dropped on it
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pts.of]);
  const [children, setChildren] = useState<Node[] | null>(null);
  const spaces = (children ?? node.children).filter((c) => c.kind === "location");
  const mayHaveMore = children === null && node.child_count > node.children.length;
  useEffect(() => {
    if (open && mayHaveMore) {
      api
        .tree(node.id, 1, false, false)
        .then((r) => setChildren(r.roots[0]?.children ?? []))
        .catch(() => setChildren(node.children));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, node.id]);
  const expandable = spaces.length > 0 || mayHaveMore || own.length > 0;
  return (
    <div>
      <div
        className={"tnode" + (selected === node.id && !pts.selected ? " sel" : "")}
        style={{ paddingLeft: 8 + depth * 16 }}
        onClick={() => onSelect(me)}
      >
        <span
          className="tw"
          onClick={(ev) => {
            ev.stopPropagation();
            if (expandable) {
              if (open) OPEN_IDS.delete(node.id);
              setOpen(!open);
            }
          }}
        >
          {expandable ? (
            open ? (
              <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" />
            ) : (
              <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />
            )
          ) : null}
        </span>
        <ClassIcon curie={node.curie} />
        <span>{node.name}</span>
      </div>
      {open ? <PointRows points={own} depth={depth + 1} pts={pts} space={me} /> : null}
      {open
        ? spaces.map((c) => (
            <PlaceRow key={c.id} node={c} depth={depth + 1} selected={selected} onSelect={onSelect} pts={pts} />
          ))
        : null}
    </div>
  );
}

// --- pick something that already exists: an equipment (a second source for an
// air handler), a loop to put an equipment on, a system for a loop ----

type Pick = { id: string; name: string; label: string; where?: string };

// under Systems and loops: the equipment on no loop, folded until asked for
export function OffLoop({ count, children }: { count: number; children: ReactNode }) {
  const [open, setOpen] = useState(OPEN.has("offloop"));
  return (
    <div className="off-loop">
      <div
        className="tnode zone-floor"
        data-tip="equipment on no loop: the diagram does not draw it. Select one and Put on a loop…"
        onClick={() => {
          if (open) OPEN.delete("offloop");
          else OPEN.add("offloop");
          setOpen(!open);
        }}
      >
        <span className="tw">{open ? <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" /> : <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />}</span>
        <span>Not on any loop</span>
        <span className="pill">{count}</span>
      </div>
      {open ? children : null}
    </div>
  );
}

// a kind of equipment in the by-type list (0.18.11): folded, with its count
export function TypeGroup({ curie, label, count, open: startOpen, children }: { curie: string; label: string; count: number; open: boolean; children: ReactNode }) {
  const key = "t/" + curie;
  const [open, setOpenState] = useState(startOpen || OPEN.has(key));
  const setOpen = (v: boolean) => {
    if (v) OPEN.add(key);
    else OPEN.delete(key);
    setOpenState(v);
  };
  return (
    <div>
      <div className="tnode zone-floor" data-tip={curie} onClick={() => setOpen(!open)}>
        <span className="tw">{open ? <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" /> : <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />}</span>
        <span>{label}</span>
        <span className="pill">{count}</span>
      </div>
      {open ? children : null}
    </div>
  );
}

// a zone in the by-zone list: its boxes and rooms open under it
export function ZoneRow({ zone: z, open: startOpen, selected: sel, onSelect, children }: { zone: MechZone; open: boolean; selected: boolean; onSelect: (id: string) => void; children: ReactNode }) {
  const key = "z/" + z.id;
  const [open, setOpenState] = useState(startOpen || OPEN.has(key));
  const setOpen = (v: boolean) => {
    if (v) OPEN.add(key);
    else OPEN.delete(key);
    setOpenState(v);
  };
  return (
    <>
      <div className={"tnode" + (sel ? " sel" : "")} style={{ paddingLeft: 24 }} onClick={() => onSelect(z.id)}>
        <span
          className="tw"
          onClick={(ev) => {
            ev.stopPropagation();
            setOpen(!open);
          }}
        >
          {open ? <ChevronDown size={18} strokeWidth={2.25} aria-label="collapse" /> : <ChevronRight size={18} strokeWidth={2.25} aria-label="expand" />}
        </span>
        <Layers className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        <span>{z.name}</span>
        <span className="cls">
          {[...z.supply, ...z.exhaust].map((r) => r.name).join(" · ")}
          {z.rooms.length ? ` · ${z.rooms.length} room${z.rooms.length === 1 ? "" : "s"}` : ""}
        </span>
      </div>
      {open ? children : null}
    </>
  );
}

function EquipmentPicker({
  options,
  placeholder,
  none = "no equipment matches",
  onPick,
  onCancel,
}: {
  options: Pick[];
  placeholder: string;
  none?: string;
  onPick: (e: Pick) => void;
  onCancel: () => void;
}) {
  const [text, setText] = useState("");
  const t = text.trim().toLowerCase();
  const found = options
    .filter((o) => !t || `${o.name} ${o.label} ${o.where ?? ""}`.toLowerCase().includes(t))
    .slice(0, 12);
  return (
    <span className="unit-picker class-picker">
      <input
        autoFocus
        value={text}
        placeholder={placeholder}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => setTimeout(onCancel, 150)}
        onKeyDown={(e) => {
          if (e.key === "Escape") onCancel();
          if (e.key === "Enter" && found.length === 1) onPick(found[0]);
        }}
      />
      <div className="unit-list">
        {found.length === 0 ? (
          <div className="muted small" style={{ padding: "4px 8px" }}>
            {none}
          </div>
        ) : (
          found.map((o) => (
            <div
              key={o.id}
              className="unit-row class-row"
              onMouseDown={(e) => {
                e.preventDefault();
                onPick(o);
              }}
            >
              <b>{o.name}</b>
              <span className="muted">
                {o.label}
                {o.where ? ` · ${o.where}` : ""}
              </span>
            </div>
          ))
        )}
      </div>
    </span>
  );
}

type Form =
  // `at`: the building (or site) it is in — asked for on every add, because
  // names repeat across buildings (decisions 2026-11-10)
  | { kind: "add"; how: "top" | "part" | "feeds"; name: string; cls: ClassOption | null; on: string[]; at: string }
  | { kind: "addc"; what: "system" | "loop"; name: string; cls: ClassOption | null; at: string }
  | { kind: "rename"; name: string }
  | { kind: "type"; cls: ClassOption | null }
  | { kind: "remove" }
  // a zone from the selected box: its name, and the box on the other side
  | { kind: "zone"; name: string; partner: string };

export default function Mechanical() {
  const me = useMe();
  const canEdit = can(me, "operator");
  const [scope, setScope] = useState<string>(() => localStorage.getItem(SCOPE_KEY) ?? "");
  const [buildings, setBuildings] = useState<{ id: string; name: string; site: string }[]>([]);
  const [sites, setSites] = useState<{ id: string; name: string }[]>([]);
  const [raw, setData] = useState<MechanicalResult | null>(null);
  // equipment out of service is hidden unless asked for (0.45.0); shown, it is greyed
  const [showOut, setShowOut] = useState(() => localStorage.getItem(OUT_KEY) === "1");
  const [spaces, setSpaces] = useState<Node[]>([]);
  // opens on the first tab, Systems and loops (what equipment is put on), or
  // on the tab last used
  const [selected, setSelected] = useState<string | null>(() =>
    ({ equipment: ROOT, spaces: SPACES })[localStorage.getItem(TAB_KEY) ?? ""] ?? LOOPS,
  );
  // a selected space: from the Spaces tab, or a room under the equipment that feeds it
  const [space, setSpace] = useState<null | (MechRef & { from: "tab" | "tree" })>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [picking, setPicking] = useState<
    null | "source" | "feeds" | "part" | "loop" | "member" | "system" | "zsupply" | "zexhaust" | "supplier" | "joint"
  >(null);
  // Connect to a supplying loop (0.43.0): the loop chosen, while its joint is picked
  const [supplier, setSupplier] = useState<{ id: string; name: string } | null>(null);
  const [joinWay, setJoinWay] = useState<LoopDirection | "">(""); // stated on the join; "" worked out (0.45.0)
  // the Equipment tab: by what feeds what, or by HVAC zone
  const [by, setBy] = useState<"feeds" | "zones" | "types">(() => {
    const v = localStorage.getItem(BY_KEY);
    return v === "zones" || v === "types" ? v : "feeds";
  });
  const [spaceMode, setSpaceMode] = useState<"feeds" | "fedby">("feeds");
  const [points, setPoints] = useState<Node[]>([]);
  // the equipment as a tree, or as a line diagram drawn from the same links
  const [view, setView] = useState<"tree" | "diagram">(() => (localStorage.getItem(VIEW_KEY) === "diagram" ? "diagram" : "tree"));
  const [loopShown, setLoopShown] = useState(() => localStorage.getItem(LOOP_KEY) ?? ""); // the loop the diagram draws
  const undo = useUndo(canEdit && view === "diagram"); // moves and links on the diagram, newest first
  const forget = undo.clear;
  useEffect(() => forget(), [scope, loopShown, view, forget]); // what was done on one picture is not undone on another
  const [find, setFind] = useState(""); // the Equipment tab's name search
  const [pt, setPt] = useState<string | null>(null); // the selected point
  const [placing, setPlacing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const data = useMemo(() => withoutOut(raw, showOut, selected), [raw, showOut, selected]);
  const load = useCallback(async () => {
    try {
      setData(await api.mechanical(scope || null));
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
    // the buildings to scope by: sites at the top, their buildings one level down
    api
      .tree(undefined, 1, false)
      .then((r) => {
        const out: { id: string; name: string; site: string }[] = [];
        for (const site of r.roots)
          for (const b of site.children)
            if (b.kind === "location") out.push({ id: b.id, name: b.name, site: site.name });
        setBuildings(out);
        setSites(r.roots.map((x) => ({ id: x.id, name: x.name })));
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    localStorage.setItem(SCOPE_KEY, scope);
    api
      .tree(scope || undefined, 1, false)
      .then((r) => setSpaces(r.roots))
      .catch(() => setSpaces([]));
  }, [scope]);

  const byId = useMemo(() => new Map((data?.equipment ?? []).map((e) => [e.id, e])), [data]);
  const feeders = useMemo(() => {
    const m = new Map<string, MechRef[]>();
    for (const e of data?.equipment ?? [])
      for (const f of e.feeds)
        if (f.kind === "location")
          m.set(f.id, [...(m.get(f.id) ?? []), { id: e.id, name: e.name, curie: e.curie, kind: "equipment", label: e.label }]);
    // through its zone: the zone's supply boxes feed each of its rooms
    for (const z of data?.zones ?? []) for (const r of z.rooms) m.set(r.id, [...(m.get(r.id) ?? []), ...z.supply]);
    return m;
  }, [data]);
  // the other direction: the equipment each space feeds (its exhaust or return box)
  const fedFrom = useMemo(() => {
    const m = new Map<string, MechRef[]>();
    for (const e of data?.equipment ?? [])
      for (const f of e.fed_by)
        if (f.kind === "location")
          m.set(f.id, [...(m.get(f.id) ?? []), { id: e.id, name: e.name, curie: e.curie, kind: "equipment", label: e.label }]);
    for (const z of data?.zones ?? []) for (const r of z.rooms) m.set(r.id, [...(m.get(r.id) ?? []), ...z.exhaust]);
    return m;
  }, [data]);
  const zoneById = useMemo(() => new Map((data?.zones ?? []).map((z) => [z.id, z])), [data]);
  const zoneOfBox = useMemo(() => {
    const m = new Map<string, MechZone>();
    for (const z of data?.zones ?? []) for (const b of [...z.supply, ...z.exhaust]) m.set(b.id, z);
    return m;
  }, [data]);
  const zoneRooms = useMemo(() => new Map((data?.zones ?? []).map((z) => [z.id, z.rooms])), [data]);
  const collById = useMemo(() => new Map((data?.collections ?? []).map((c) => [c.id, c])), [data]);
  const eq = selected && selected !== ROOT ? (byId.get(selected) ?? null) : null;
  const coll = selected ? (collById.get(selected) ?? null) : null;
  const zone = selected ? (zoneById.get(selected) ?? null) : null;
  const thing = eq ?? coll ?? zone; // what Rename and Change type act on
  // the zone a tick on the right speaks of: the one selected, or the selected box's
  const tickZone = zone ?? (eq ? (zoneOfBox.get(eq.id) ?? null) : null);
  // a box linked to rooms itself, and which side of them it is on
  const ownRooms = (e: MechEquipment) => {
    const fed = e.feeds.filter((f) => f.kind === "location" && !zoneById.has(f.id));
    const from = e.fed_by.filter((f) => f.kind === "location" && !zoneById.has(f.id));
    return { rooms: fed.length ? fed : from, supplies: fed.length > 0 || from.length === 0 };
  };
  // the boxes on the other side that could share a zone with `e`: no zone yet,
  // linked to rooms. The one whose rooms are the same comes first (`match`).
  const partners = (e: MechEquipment) => {
    const mine = ownRooms(e);
    const key = (rooms: MechRef[]) => rooms.map((r) => r.id).sort().join(",");
    return (data?.equipment ?? [])
      .filter((o) => o.id !== e.id && !zoneOfBox.has(o.id))
      .map((o) => ({ o, own: ownRooms(o) }))
      .filter(({ own }) => own.rooms.length > 0 && own.supplies !== mine.supplies)
      .map(({ o, own }) => ({ id: o.id, name: o.name, match: key(own.rooms) === key(mine.rooms) }))
      .sort((a, b) => Number(b.match) - Number(a.match) || a.name.localeCompare(b.name, undefined, { numeric: true }));
  };
  // the selected equipment's points, under their standard names
  const eqId = eq?.id ?? space?.id ?? zone?.id ?? null;
  useEffect(() => {
    if (!eqId) return setPoints([]);
    let live = true;
    api
      .tree(eqId, 1, false, false)
      .then((r) => live && setPoints((r.roots[0]?.children ?? []).filter((c) => c.kind === "point")))
      .catch(() => live && setPoints([]));
    return () => {
      live = false;
    };
  }, [eqId, data]);
  // the tree lists each owner's points under it
  const pointsOf = useMemo(() => {
    const m = new Map<string, MechPoint[]>();
    for (const p of data?.points ?? []) m.set(p.owner, [...(m.get(p.owner) ?? []), p]);
    return m;
  }, [data]);
  // the selected point, as the lists know it (its panel reads the rest)
  const ptRef = pt ? ((data?.points ?? []).find((p) => p.id === pt) ?? null) : null;
  // the left panel shows one list at a time; it follows what is selected
  const tab: "equipment" | "loops" | "spaces" =
    selected === SPACES || space?.from === "tab" ? "spaces" : selected === LOOPS || coll ? "loops" : "equipment";
  useEffect(() => localStorage.setItem(TAB_KEY, tab), [tab]);
  // the diagram is of equipment: with a list's heading selected, it starts at the top
  useEffect(() => {
    if (view === "diagram" && (selected === LOOPS || selected === SPACES)) setSelected(ROOT);
  }, [view, selected]);
  const allLoops = (data?.collections ?? []).filter((c) => c.is_loop);
  // the diagram draws one loop: the one chosen, else the first
  const drawn = allLoops.find((l) => l.id === loopShown) ?? allLoops[0] ?? null;
  // what is on no loop (0.12.0: the diagram no longer draws everything, so
  // this says what it leaves out). A part of something on a loop is not listed.
  const offLoop = useMemo(() => {
    const onLoop = (e: MechEquipment | undefined, seen = new Set<string>()): boolean =>
      !!e && !seen.has(e.id) && (e.loops.length > 0 || (!!e.part_of && onLoop(byId.get(e.part_of.id), seen.add(e.id))));
    return (data?.equipment ?? []).filter((e) => !onLoop(e));
  }, [data, byId]);

  useEffect(() => {
    setScreenContext({
      workflow: "Mechanical",
      building: data?.scope?.name,
      selected_equipment: eq ? `${eq.name} (${eq.label})` : undefined,
      selected_loop_or_system: coll ? `${coll.name} (${coll.label})` : undefined,
      selected_space: space ? space.name : undefined,
      selected_zone: zone ? zone.name : undefined,
      selected_point: ptRef ? `${ptRef.name} (id ${ptRef.id})` : undefined,
    });
  }, [data, eq, coll, space, zone, ptRef]);

  // clicking what is already selected clears it, back to the list it is in
  function selectSpace(r: MechRef, from: "tab" | "tree") {
    if (space?.id === r.id && !pt) return select(from === "tab" ? SPACES : ROOT);
    if (zoneById.has(r.id)) return select(r.id); // a zone is Mechanical's own: its detail, not a space's
    select(r.id);
    setSpace({ ...r, from });
  }
  // a point in the tree: its owner stays the selection, the point is what shows
  function selectPoint(p: { id: string; owner: string }, owner?: MechRef, from: "tab" | "tree" = "tree") {
    if (pt === p.id) return setPt(null);
    if (owner) {
      select(owner.id, false);
      setSpace({ ...owner, from });
    } else select(p.owner, false);
    setPt(p.id);
  }
  function select(id: string, toggle = true) {
    if (toggle && id === selected && !pt && !space && id !== ROOT && id !== LOOPS && id !== SPACES)
      id = tab === "loops" ? LOOPS : ROOT;
    setSelected(id);
    setPt(null);
    setSpace(null);
    setForm(null);
    setPicking(null);
    setPlacing(false);
    setErr(null);
  }

  // one write: run it, show a refusal in words, reload on success
  async function run(fn: () => Promise<EditResult>, then?: (r: EditResult) => void, undoable?: Undoable) {
    setBusy(true);
    setErr(null);
    try {
      const r = await fn();
      if (r.problems.length) return setErr(r.problems.join("; "));
      then?.(r);
      if (undoable) undo.push(undoable); // a link drawn or removed on the diagram
      notifyChanged(); // reloads this page too
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  // a feeds link drawn or removed on the diagram, and how it is taken back
  function feedsOnDiagram(from: string, to: string, remove: boolean) {
    const name = (id: string) => data?.equipment.find((e) => e.id === id)?.name ?? "it";
    void run(() => api.link(from, to, "feeds", remove), undefined, {
      what: remove ? `removing the link from ${name(from)} to ${name(to)}` : `linking ${name(from)} to ${name(to)}`,
      undo: async () => {
        setErr(null);
        try {
          const r = await api.link(from, to, "feeds", !remove);
          if (r.problems.length) setErr("Undo: " + r.problems.join("; "));
        } catch (e) {
          setErr("Undo: " + (e as Error).message);
        }
        notifyChanged();
      },
    });
  }

  function submitAdd(f: Extract<Form, { kind: "add" }>) {
    if (!f.name.trim() || !f.cls || (hasPlaces && !f.at)) return;
    const parent = eq?.id ?? null;
    void run(
      () =>
        api.addEquipment({
          name: f.name.trim(),
          brick_class: f.cls!.curie,
          part_of: f.how === "part" ? parent : null,
          fed_by: f.how === "feeds" ? parent : null,
          located_in: f.at || null,
          on: f.on,
        }),
      (r) => {
        if (parent) OPEN_IDS.add(parent); // open it, wherever it shows, so the new one is visible
        setForm(null);
        if (r.target) setSelected(r.target.id);
      },
    );
  }

  function submitAddCollection(f: Extract<Form, { kind: "addc" }>) {
    if (!f.name.trim() || !f.cls || (hasPlaces && !f.at)) return;
    void run(
      () =>
        api.addCollection({
          name: f.name.trim(),
          brick_class: f.cls!.curie,
          part_of: f.what === "loop" && coll && !coll.is_loop ? coll.id : null,
          located_in: f.at || null,
        }),
      (r) => {
        setForm(null);
        if (r.target) setSelected(r.target.id);
      },
    );
  }

  // the building a new thing starts in: that of what it is added under, else the one showing
  const hasPlaces = buildings.length + sites.length > 0;
  const startAt = () => (eq ?? coll)?.building?.id ?? scope ?? "";
  const placeField = (at: string, set: (v: string) => void) =>
    hasPlaces ? (
      <select value={at} onChange={(e) => set(e.target.value)} data-tip="the building it is in" required>
        <option value="">building…</option>
        {buildings.map((b) => (
          <option key={b.id} value={b.id}>
            {b.name}
          </option>
        ))}
        {sites.map((x) => (
          <option key={x.id} value={x.id}>
            {x.name} (site)
          </option>
        ))}
      </select>
    ) : null;
  // a name with its building, where the same name may be in several
  const withWhere = <T extends { id: string; name: string; label: string; building: MechRef | null }>(xs: T[]) =>
    xs.map((x) => ({ id: x.id, name: x.name, label: x.label, where: x.building?.name }));

  // the loops offered when adding: the ones the equipment above is on, else all of them
  const loopsFor = (how: "top" | "part" | "feeds") =>
    how !== "top" && eq && eq.loops.length ? allLoops.filter((l) => eq.loops.some((x) => x.id === l.id)) : allLoops;

  const others = (exclude: (e: MechEquipment) => boolean) =>
    (data?.equipment ?? []).filter((e) => e.id !== eq?.id && !exclude(e));

  // a heading and its links; nothing at all when there are none
  // the points of the selected equipment or space, to read (0.21.0): they
  // are bound, named and changed on Data integration. A space also shows the
  // equipment points that are in it, which stay the equipment's.
  function pointsPanel(owner: { id: string; name: string }, of: MechEquipment | null) {
    return (
      <div className="points-list">
        <h3 data-tip="bound and changed on Data integration">Points</h3>
        {points.length === 0 ? <div className="muted small">none</div> : null}
        {points.map((p) => {
          const elsewhere = !of && p.point?.equipment; // an equipment's point that is in this space
          return (
            <div key={p.id} className="row link-row">
              <ClassIcon curie="brick:Point" kind="point" />
              <a
                href="#"
                data-tip="what it has: name, unit, where it is read from"
                onClick={(e) => {
                  e.preventDefault();
                  setForm(null);
                  setPt(p.id);
                }}
              >
                {p.name}
              </a>
              <span className="cls" data-tip="the device it is read from, and its name there">
                {p.point?.connection ?? ""}
                {p.point?.source_name ? ` · ${p.point.source_name}` : ""}
                {p.point?.unit ? ` · ${p.point.unit}` : ""}
              </span>
              {elsewhere ? (
                <span className="pill" data-tip={`it is ${p.point!.equipment}'s point, and it is in ${owner.name}`}>
                  {p.point!.equipment}
                </span>
              ) : null}
              {of && p.point?.located_in ? (
                <span className="pill" data-tip={`where it physically is: the room the sensor is in. ${of.name} still owns it`}>
                  in {p.point.located_in}
                </span>
              ) : null}
            </div>
          );
        })}
        <Link className="small" to={"/integration"} data-tip="bind, name and change points there">
          Bind or change points on Data integration
        </Link>
      </div>
    );
  }

  // a heading and its links; nothing at all when there are none
  // `flows`: for a list of feeds links, which way the link runs for one of
  // its rows, so the row can say what flows along it (0.36.0)
  function linkList(
    title: string,
    refs: MechRef[],
    unlink: ((r: MechRef) => void) | null,
    flows?: (r: MechRef) => { subject: string; object: string },
    shownAs?: (r: MechRef) => string, // its name as shown: with its building where buildings mix
  ) {
    if (refs.length === 0) return null;
    return (
      <>
        <h3>{title}</h3>
        <ul className="links">
            {refs.map((r) => (
              <li key={r.id}>
                {r.kind !== "location" || zoneById.has(r.id) ? (
                  <a
                    href="#"
                    onClick={(e) => {
                      e.preventDefault();
                      select(r.id);
                    }}
                  >
                    {shownAs ? shownAs(r) : r.name}
                  </a>
                ) : (
                  <span>
                    <ClassIcon curie={r.curie} /> {r.name}
                  </span>
                )}{" "}
                <span className="muted">{r.label}</span>
                {flows ? (
                  <>
                    {" "}
                    <MediumSelect
                      medium={r.medium}
                      label={r.medium_label}
                      canEdit={canEdit}
                      busy={busy}
                      onPick={(m) => {
                        const { subject, object } = flows(r);
                        void run(() => api.setMedium(subject, object, m));
                      }}
                    />
                  </>
                ) : null}
                {canEdit && unlink ? (
                  <button className="x" disabled={busy} data-tip="remove this link (neither end is removed)" onClick={() => unlink(r)}>
                    <X size={12} strokeWidth={2} aria-label="remove link" />
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
      </>
    );
  }

  // a box as a row of the by-zone list: it opens to its own points
  function boxRow(r: MechRef, depth: number, supplies: boolean | null) {
    return (
      <OwnerRow
        key={r.id}
        id={r.id}
        open0={supplies === null ? "n" : "z"}
        depth={depth}
        selected={selected === r.id && !pt}
        tip={supplies === null ? undefined : supplies ? "supplies the zone" : "exhausts the zone"}
        pts={{ of: pointsOf, selected: pt, onSelect: (p, o) => selectPoint(p, o, "tree") }}
        onSelect={(id) => select(id)}
      >
        {supplies === false ? (
          <CornerLeftUp className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        ) : supplies ? (
          <CornerDownRight className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        ) : (
          <Cog className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        )}
        <span>{r.name}</span>
        <span className="cls">{r.label}</span>
      </OwnerRow>
    );
  }

  // the Equipment tab by zone: floor, zone, then its boxes and rooms. Below
  // them, the boxes still linked to rooms themselves.
  function zoneList() {
    const has = (z: MechZone) =>
      !q || [z.name, ...z.supply.map((r) => r.name), ...z.exhaust.map((r) => r.name), ...z.rooms.map((r) => r.name)].some((n) => n.toLowerCase().includes(q));
    const shown = (data?.zones ?? []).filter(has);
    const floors = new Map<string, { name: string; zones: MechZone[] }>();
    for (const z of shown) {
      const key = z.located_in?.id ?? "";
      if (!floors.has(key)) floors.set(key, { name: z.located_in?.name ?? "No floor", zones: [] });
      floors.get(key)!.zones.push(z);
    }
    const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });
    const unzoned = (data?.equipment ?? []).filter(
      (e) => !zoneOfBox.has(e.id) && ownRooms(e).rooms.length > 0 && (!q || e.name.toLowerCase().includes(q)),
    );
    return (
      <>
        {[...floors.entries()]
          .sort((a, b) => natural(a[1].name, b[1].name))
          .map(([key, f]) => (
            <div key={key}>
              <div className="tnode zone-floor">
                <span className="tw" />
                <ClassIcon curie="rec:Level" />
                <span>{f.name}</span>
                <span className="pill">
                  {f.zones.length} zone{f.zones.length === 1 ? "" : "s"}
                </span>
              </div>
              {f.zones
                .sort((a, b) => natural(a.name, b.name))
                .map((z) => (
                  <ZoneRow key={(q ? "q" : "") + z.id} zone={z} open={!!q} selected={selected === z.id && !pt} onSelect={select}>
                    {z.supply.map((r) => boxRow(r, 2, true))}
                    {z.exhaust.map((r) => boxRow(r, 2, false))}
                    {z.rooms.map((r) => (
                      <SpaceLeaf
                        key={r.id}
                        s={r}
                        feeder={`${r.name} is in ${z.name}`}
                        depth={2}
                        path={"z/" + z.id + "/" + r.id}
                        selected={selected === r.id && !pt}
                        pts={{ of: pointsOf, selected: pt, onSelect: (p, o) => selectPoint(p, o, "tree") }}
                        onSelect={(r) => selectSpace(r, "tree")}
                       
                      />
                    ))}
                  </ZoneRow>
                ))}
            </div>
          ))}
        {unzoned.length ? (
          <div>
            <div className="tnode zone-floor" data-tip="linked to rooms themselves: select one and make its zone">
              <span className="tw" />
              <span>Not on a zone</span>
              <span className="pill">{unzoned.length}</span>
            </div>
            {unzoned.slice(0, FIND_MAX).map((e) => boxRow({ id: e.id, name: e.name, curie: e.curie, kind: "equipment", label: e.label }, 1, null))}
          </div>
        ) : null}
        {!shown.length && !unzoned.length ? (
          <div className="muted small" style={{ padding: 8 }}>
            {q ? "No zone, box or room named like that" : "No zones yet. Select a supply box that feeds rooms and make its zone."}
          </div>
        ) : null}
      </>
    );
  }

  // the Equipment tab by type (0.18.11): every equipment once, under its kind,
  // by name. A kind is folded until opened; the find box matches an
  // equipment's name or a kind's, and opens what it finds.
  function typeList() {
    const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });
    const groups = new Map<string, { label: string; all: MechEquipment[] }>();
    for (const e of data?.equipment ?? []) {
      if (!groups.has(e.curie)) groups.set(e.curie, { label: e.label, all: [] });
      groups.get(e.curie)!.all.push(e);
    }
    const shown = [...groups.entries()]
      .map(([curie, g]) => ({
        curie,
        label: g.label,
        // a kind named like the search shows whole; otherwise its equipment named like it
        list: !q || g.label.toLowerCase().includes(q) ? g.all : g.all.filter((e) => e.name.toLowerCase().includes(q)),
      }))
      .filter((g) => g.list.length)
      .sort((a, b) => natural(a.label, b.label));
    if (!shown.length)
      return (
        <div className="muted small" style={{ padding: 8 }}>
          {q ? "No equipment or type named like that" : "No equipment yet."}
        </div>
      );
    return shown.map((g) => (
      <TypeGroup key={(q ? "q" : "") + g.curie} curie={g.curie} label={g.label} count={g.list.length} open={!!q}>
        {[...g.list]
          .sort((a, b) => natural(a.name, b.name))
          .map((e) => (
            <OwnerRow
              key={e.id}
              id={e.id}
              open0="n"
              depth={1}
              selected={selected === e.id && !pt}
              pts={{ of: pointsOf, selected: pt, onSelect: (p, o) => selectPoint(p, o, "tree") }}
              onSelect={(id) => select(id)}
            >
              <Cog className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
              {/* 0.45.0: where buildings mix, the building goes in front of the name */}
              <span data-tip={e.building ? `in ${e.building.name}` : undefined} className={e.in_service === false ? "muted" : undefined}>
                {e.building && (scope ? e.building.id !== scope : true) ? withBuilding(e.name, e.building) : e.name}
              </span>
              <OutOfService e={e} />
            </OwnerRow>
          ))}
      </TypeGroup>
    ));
  }

  // a loop or a system: it opens to the points that are its own (0.18.3)
  function collRow(c: MechCollection, depth: number, nested?: ReactNode) {
    return (
      <OwnerRow
        id={c.id}
        open0="c"
        depth={depth}
        nested={nested}
        selected={selected === c.id && !pt}
        pts={{ of: pointsOf, selected: pt, onSelect: (p, o) => selectPoint(p, o, "tree") }}
        onSelect={(id) => select(id)}
      >
        {c.is_loop ? (
          <Repeat className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        ) : (
          <Workflow className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        )}
        {/* 0.45.0: where buildings mix, the building in front of the name */}
        <span data-tip={c.building ? `in ${c.building.name}` : undefined}>
          {c.building && (scope ? c.building.id !== scope : true) ? withBuilding(c.name, c.building) : c.name}
        </span>
        <span className="cls">{c.label}</span>
        {c.is_loop ? <span className="pill">{c.members.length} on it</span> : null}
      </OwnerRow>
    );
  }

  const roots = (data?.roots ?? []).filter((id) => byId.has(id));
  // with a search: every equipment whose name has it, by name, each one a row to open
  const q = find.trim().toLowerCase();
  const found = q
    ? (data?.equipment ?? []).filter((e) => e.name.toLowerCase().includes(q)).map((e) => e.id)
    : null;
  return (
    <div className="page-fill">
      <BuildingScope
        title="Mechanical"
        value={scope}
        buildings={buildings}
        onChange={(id) => {
          setScope(id);
          select(ROOT);
        }}
      >
        <div className="seg" role="group" aria-label="view">
          {(["tree", "diagram"] as const).map((v) => (
            <button
              key={v}
              className={view === v ? "active" : ""}
              data-tip={v === "tree" ? "the lists: systems and loops, equipment, spaces" : "one loop at a time as a line diagram: a water loop as a ring, an air loop as a path"}
              onClick={() => {
                setView(v);
                localStorage.setItem(VIEW_KEY, v);
              }}
            >
              {v === "tree" ? "Tree" : "Diagram"}
            </button>
          ))}
        </div>
        {(raw?.equipment ?? []).some((e) => e.in_service === false) ? (
          <label className="small" data-tip="equipment taken out of service is hidden; shown, it is greyed, with the day it went out">
            <input
              type="checkbox"
              checked={showOut}
              onChange={(e) => {
                setShowOut(e.target.checked);
                localStorage.setItem(OUT_KEY, e.target.checked ? "1" : "0");
              }}
            />{" "}
            Show out of service ({(raw?.equipment ?? []).filter((e) => e.in_service === false).length})
          </label>
        ) : null}
      </BuildingScope>
      {err ? <div className="err">{err}</div> : null}
      <SplitPanes
        id={"mechanical." + view}
        className={"tree-layout three" + (view === "diagram" ? " with-diagram" : "")}
        sizes={view === "diagram" ? [2.2, 1, 0.7] : [1.1, 1, 0.8]}
      >
        {view === "diagram" ? (
          <div className="panel diagram">
            <div className="row dg-bar">
              <select
                className="small"
                value={drawn?.id ?? ""}
                aria-label="the loop drawn"
                data-tip="one loop at a time: what is on it, in its colour"
                onChange={(e) => {
                  setLoopShown(e.target.value);
                  localStorage.setItem(LOOP_KEY, e.target.value);
                }}
              >
                {allLoops.length ? null : <option value="">No loops yet</option>}
                {allLoops.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name}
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
                  {(data?.equipment ?? []).filter((e) => e.loops.some((l) => l.id === drawn?.id)).length} equipment
                  {data?.scope ? ` · ${data.scope.name}` : ""}
                </span>
              </span>
            </div>
            <div className="dg-canvas">
              {data && !drawn ? (
                <div className="muted small dg-empty">
                  The diagram draws one loop at a time, and there are no loops yet. Add one under Systems and loops (Tree), and put equipment on it.
                </div>
              ) : null}
              {data && drawn ? (
                <Suspense fallback={<Loading />}>
                  <MechDiagram
                    key={scope + "/" + drawn.id}
                    data={data}
                    selected={pt || space ? null : selected}
                    loop={drawn.id}
                    onSelect={select}
                    view={`mechanical/${scope || "all"}/${drawn.id}/loop`}
                    canEdit={canEdit}
                    onLink={(from, to) => feedsOnDiagram(from, to, false)}
                    onUnlink={(from, to) => feedsOnDiagram(from, to, true)}
                    onDeselect={() => {
                      // the background: nothing selected, back to the list this tab shows
                      if (!form) select(tab === "loops" ? LOOPS : tab === "spaces" ? SPACES : ROOT, false);
                    }}
                    onMoved={undo.push}
                  />
                </Suspense>
              ) : null}
            </div>
          </div>
        ) : (
        <div className="panel tree">
          <div className="ds-kinds mech-tabs">
            <button className={"ds-kind" + (tab === "loops" ? " active" : "")} onClick={() => select(LOOPS)}>
              Systems and loops
            </button>
            <button className={"ds-kind" + (tab === "equipment" ? " active" : "")} onClick={() => select(ROOT)}>
              Equipment
            </button>
            <button className={"ds-kind" + (tab === "spaces" ? " active" : "")} onClick={() => select(SPACES)}>
              Spaces
            </button>
          </div>
          {tab === "spaces"
            ? spaces.map((s) => (
                <PlaceRow key={s.id} node={s} depth={0} selected={selected} onSelect={(r) => selectSpace(r, "tab")} pts={{ of: pointsOf, selected: pt, onSelect: (p, o) => selectPoint(p, o, "tab") }} />
              ))
            : tab === "equipment"
            ? (
                <>
                  <div className="kinds by-switch" role="group" aria-label="list the equipment">
                    {(["feeds", "zones", "types"] as const).map((v) => (
                      <button
                        key={v}
                        className={"small" + (by === v ? " on" : "")}
                        data-tip={v === "feeds" ? "top-down: a plant, what it feeds, down to the rooms" : v === "zones" ? "floor, HVAC zone, then the zone's supply box, exhaust box and rooms" : "every equipment once: each type with its count, then its equipment by name"}
                        onClick={() => {
                          setBy(v);
                          localStorage.setItem(BY_KEY, v);
                        }}
                      >
                        {v === "feeds" ? "By what feeds it" : v === "zones" ? "By zone" : "By type"}
                      </button>
                    ))}
                  </div>
                  <input
                    className="tree-find"
                    type="search"
                    placeholder={by === "zones" ? "Find a zone, box or room" : by === "types" ? "Find equipment or a type" : "Find equipment"}
                    value={find}
                    onChange={(e) => setFind(e.target.value)}
                  />
                  {by === "zones" ? zoneList() : by === "types" ? typeList() : null}
                  {by !== "feeds" ? null : (found ?? roots).slice(0, FIND_MAX).map((id) => (
                    <EquipmentRow key={(found ? "q" : "") + id} id={id} via="root" depth={0} path={[]} closed={!!found} byId={byId} scope={scope} selected={selected} onSelect={select} onSelectSpace={(r) => selectSpace(r, "tree")} pts={{ of: pointsOf, selected: pt, onSelect: (p, o) => selectPoint(p, o, "tree"), rooms: zoneRooms }} />
                  ))}
                  {by === "feeds" && found && found.length > FIND_MAX ? <div className="muted small">{found.length - FIND_MAX} more: type more of the name</div> : null}
                  {by === "feeds" && found && !found.length ? <div className="muted small">No equipment named like that</div> : null}
                </>
              )
            : (data?.collections ?? [])
                .filter((c) => !c.part_of || !collById.has(c.part_of.id))
                .map((c) => (
                  <div key={c.id}>
                    {collRow(
                      c,
                      0,
                      c.loops.some((l) => collById.has(l.id))
                        ? c.loops.map((l) => (collById.has(l.id) ? <div key={l.id}>{collRow(collById.get(l.id)!, 1)}</div> : null))
                        : undefined,
                    )}
                  </div>
                ))}
          {tab === "loops" && offLoop.length ? (
            <OffLoop count={offLoop.length}>
              {offLoop.slice(0, FIND_MAX).map((e) => boxRow({ id: e.id, name: e.name, curie: e.curie, kind: "equipment", label: e.label }, 1, null))}
              {offLoop.length > FIND_MAX ? <div className="muted small">{offLoop.length - FIND_MAX} more</div> : null}
            </OffLoop>
          ) : null}
        </div>
        )}

        <div className="tree-side">
          {pt ? <PointDetail id={pt} canEdit={false} rooms={[]} onClose={() => setPt(null)} changeAt={`/integration?point=${pt}`} /> : null}
          {canEdit && (tab !== "spaces" || view === "diagram") && !space && !pt ? (
            <div className="panel editbar">
              <div className="row">
                {selected === LOOPS ? (
                  <>
                    <button disabled={busy} data-tip="what loops belong to: a chilled water system, a heat recovery hot water system" onClick={() => setForm({ kind: "addc", what: "system", name: "", cls: null, at: scope })}>
                      Add system
                    </button>
                    <button disabled={busy} data-tip="the equipment on one circuit: chilled water, hot water, an air path" onClick={() => setForm({ kind: "addc", what: "loop", name: "", cls: null, at: startAt() })}>
                      Add loop
                    </button>
                  </>
                ) : coll ? (
                  <>
                    {!coll.is_loop ? (
                      <button disabled={busy} data-tip={`a loop of ${coll.name}`} onClick={() => setForm({ kind: "addc", what: "loop", name: "", cls: null, at: startAt() })}>
                        Add loop
                      </button>
                    ) : null}
                    <span className="spacer" />
                    <button disabled={busy} onClick={() => setForm({ kind: "rename", name: coll.name })}>Rename</button>
                    <button disabled={busy} onClick={() => setForm({ kind: "type", cls: { curie: coll.curie, label: coll.label, parent: null } })}>Change type</button>
                    <button disabled={busy} onClick={() => setForm({ kind: "remove" })}>Remove</button>
                  </>
                ) : zone ? (
                  <>
                    <span className="muted small">tick its rooms on the right</span>
                    <span className="spacer" />
                    <button disabled={busy} onClick={() => setForm({ kind: "rename", name: zone.name })}>Rename</button>
                    <button disabled={busy} data-tip="its boxes get their rooms back: no link is lost" onClick={() => setForm({ kind: "remove" })}>Remove zone</button>
                  </>
                ) : selected === ROOT || !eq ? (
                  <button disabled={busy} onClick={() => { setSelected(ROOT); setForm({ kind: "add", how: "top", name: "", cls: null, on: [], at: scope }); }}>
                    Add equipment
                  </button>
                ) : (
                  <>
                    <button disabled={busy} data-tip={`a part of ${eq.name}: a chiller or pump of a plant, a fan or coil of an air handler`} onClick={() => setForm({ kind: "add", how: "part", name: "", cls: null, on: [], at: startAt() })}>
                      Add part
                    </button>
                    <button disabled={busy} data-tip={`new equipment that ${eq.name} feeds`} onClick={() => setForm({ kind: "add", how: "feeds", name: "", cls: null, on: [], at: startAt() })}>
                      Add equipment it feeds
                    </button>
                    {!zoneOfBox.has(eq.id) && ownRooms(eq).rooms.length ? (
                      <button
                        disabled={busy}
                        data-tip={`an HVAC zone: ${eq.name}, the box on the other side, and their rooms, listed once`}
                        onClick={() => setForm({ kind: "zone", name: zoneName(eq.name), partner: partners(eq)[0]?.match ? partners(eq)[0].id : "" })}
                      >
                        Make zone
                      </button>
                    ) : null}
                    <span className="spacer" />
                    <button disabled={busy} onClick={() => setForm({ kind: "rename", name: eq.name })}>Rename</button>
                    <button disabled={busy} onClick={() => setForm({ kind: "type", cls: { curie: eq.curie, label: eq.label, parent: null } })}>Change type</button>
                    <button disabled={busy} onClick={() => setForm({ kind: "remove" })}>Remove</button>
                  </>
                )}
              </div>
              {form?.kind === "add" ? (
                <form
                  className="editform fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    submitAdd(form);
                  }}
                >
                  <b>{form.how === "top" ? "New equipment" : form.how === "part" ? `Part of ${eq?.name}` : `${eq?.name} feeds`}</b>
                  <label className="field">
                    <span>Type</span>
                    <ClassPicker value={form.cls} onChange={(cls) => setForm({ ...form, cls })} placeholder="type: chiller plant, AHU, VAV…" autoFocus />
                  </label>
                  <label className="field">
                    <span>Name</span>
                    <input value={form.name} aria-label="name" onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  </label>
                  {hasPlaces ? (
                    <label className="field">
                      <span>Building</span>
                      {placeField(form.at, (at) => setForm({ ...form, at }))}
                    </label>
                  ) : null}
                  {loopsFor(form.how).length ? (
                    <div className="loopticks" data-tip="the loops it is connected to: what it is fed with">
                      <span className="muted">on</span>
                      {loopsFor(form.how).map((l) => (
                        <label key={l.id}>
                          <input
                            type="checkbox"
                            checked={form.on.includes(l.id)}
                            onChange={(e) => setForm({ ...form, on: e.target.checked ? [...form.on, l.id] : form.on.filter((x) => x !== l.id) })}
                          />{" "}
                          {l.name}
                        </label>
                      ))}
                    </div>
                  ) : null}
                  <div className="row">
                    <button className="primary" disabled={busy || !form.name.trim() || !form.cls || (hasPlaces && !form.at)}>Add</button>
                    <button type="button" onClick={() => setForm(null)}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : null}
              {form?.kind === "addc" ? (
                <form
                  className="editform fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    submitAddCollection(form);
                  }}
                >
                  <b>{form.what === "system" ? "New system" : coll && !coll.is_loop ? `Loop of ${coll.name}` : "New loop"}</b>
                  <label className="field">
                    <span>Type</span>
                    <ClassPicker
                      kind="Collection"
                      under={form.what === "system" ? "brick:System" : "brick:Loop"}
                      value={form.cls}
                      onChange={(cls) => setForm({ ...form, cls })}
                      placeholder={form.what === "system" ? "type: hot water system, heat recovery…" : "type: chilled water loop, air loop…"}
                      autoFocus
                    />
                  </label>
                  <label className="field">
                    <span>Name</span>
                    <input value={form.name} aria-label="name" onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  </label>
                  {hasPlaces ? (
                    <label className="field">
                      <span>Building</span>
                      {placeField(form.at, (at) => setForm({ ...form, at }))}
                    </label>
                  ) : null}
                  <div className="row">
                    <button className="primary" disabled={busy || !form.name.trim() || !form.cls || (hasPlaces && !form.at)}>Add</button>
                    <button type="button" onClick={() => setForm(null)}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : null}
              {form?.kind === "rename" && thing ? (
                <form
                  className="editform row"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void run(() => api.edit({ action: "rename", target: thing.id, name: form.name, commit: true }), () => setForm(null));
                  }}
                >
                  <input autoFocus value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  <button className="primary" disabled={busy || !form.name.trim() || form.name.trim() === thing.name}>Rename</button>
                  <button type="button" onClick={() => setForm(null)}>Cancel</button>
                </form>
              ) : null}
              {form?.kind === "type" && thing ? (
                <form
                  className="editform row"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (form.cls) void run(() => api.setEquipment(thing.id, { brick_class: form.cls!.curie }), () => setForm(null));
                  }}
                >
                  <ClassPicker
                    kind={coll ? "Collection" : "Equipment"}
                    under={coll ? (coll.is_loop ? "brick:Loop" : "brick:System") : undefined}
                    value={form.cls}
                    onChange={(cls) => setForm({ ...form, cls })}
                    autoFocus
                  />
                  <button className="primary" disabled={busy || !form.cls || form.cls.curie === thing.curie}>Change</button>
                  <button type="button" onClick={() => setForm(null)}>Cancel</button>
                </form>
              ) : null}
              {form?.kind === "remove" && coll ? (
                <div className="editform">
                  Remove <b>{coll.name}</b>?
                  <div className="row" style={{ marginTop: 8 }}>
                    <button
                      disabled={busy}
                      onClick={() =>
                        void run(
                          () => api.edit({ action: "remove", target: coll.id, commit: true }),
                          () => {
                            setForm(null);
                            setSelected(LOOPS);
                          },
                        )
                      }
                    >
                      Remove
                    </button>
                    <button onClick={() => setForm(null)}>Cancel</button>
                  </div>
                </div>
              ) : null}
              {form?.kind === "remove" && zone ? (
                <div className="editform">
                  Remove <b>{zone.name}</b>? Its boxes are linked to its {zone.rooms.length} room{zone.rooms.length === 1 ? "" : "s"} directly again.
                  <div className="row" style={{ marginTop: 8 }}>
                    <button
                      disabled={busy}
                      onClick={() =>
                        void run(
                          () => api.removeZone(zone.id),
                          () => {
                            setForm(null);
                            setSelected(ROOT);
                          },
                        )
                      }
                    >
                      Remove zone
                    </button>
                    <button onClick={() => setForm(null)}>Cancel</button>
                  </div>
                </div>
              ) : null}
              {form?.kind === "zone" && eq ? (
                <form
                  className="editform fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const mine = ownRooms(eq).supplies;
                    const other = form.partner ? [form.partner] : [];
                    void run(
                      () => api.addZone({ name: form.name.trim() || null, supply: mine ? [eq.id] : other, exhaust: mine ? other : [eq.id] }),
                      (r) => {
                        setForm(null);
                        if (r.target) setSelected(r.target.id);
                      },
                    );
                  }}
                >
                  <b>Zone of {eq.name}</b>
                  <label className="field">
                    <span>Name</span>
                    <input autoFocus value={form.name} aria-label="zone name" onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  </label>
                  <label className="field">
                    <span>{ownRooms(eq).supplies ? "Exhaust box" : "Supply box"}</span>
                    <select value={form.partner} aria-label="the box on the other side" onChange={(e) => setForm({ ...form, partner: e.target.value })}>
                      <option value="">none</option>
                      {partners(eq).map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="muted small">The zone takes the rooms {eq.name}{form.partner ? " and its partner are" : " is"} linked to; they are listed once, on the zone.</div>
                  <div className="row">
                    <button className="primary" disabled={busy || !form.name.trim()}>Make zone</button>
                    <button type="button" onClick={() => setForm(null)}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : null}
              {form?.kind === "remove" && eq ? (
                <div className="editform">
                  Remove <b>{eq.name}</b>
                  {eq.points ? <> and its {eq.points} point{eq.points === 1 ? "" : "s"}</> : null}?
                  <div className="row" style={{ marginTop: 8 }}>
                    <button
                      disabled={busy}
                      onClick={() =>
                        void run(
                          () => api.edit({ action: "remove", target: eq.id, commit: true }),
                          () => {
                            setForm(null);
                            setSelected(ROOT);
                          },
                        )
                      }
                    >
                      Remove
                    </button>
                    <button onClick={() => setForm(null)}>Cancel</button>
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}

          {space && !pt ? (
            <div className="panel">
              <div className="detail">
                <h2>
                  <ClassIcon curie={space.curie} /> {space.name}
                </h2>
                {pointsPanel({ id: space.id, name: space.name }, null)}
              </div>
            </div>
          ) : null}
          {zone && !pt ? (
            <div className="panel">
              <div className="detail">
                <h2>
                  <Layers className="ico" size={18} strokeWidth={1.75} aria-hidden="true" /> {zone.name}
                </h2>
                <div className="muted" data-tip={zone.curie}>
                  class {zone.label}
                  {zone.located_in ? ` · in ${zone.located_in.name}` : ""}
                </div>
                {linkList(
                  "Supplied by",
                  zone.supply,
                  (r) => void run(() => api.link(r.id, zone.id, "feeds", true)),
                  (r) => ({ subject: r.id, object: zone.id }),
                )}
                {canEdit ? (
                  picking === "zsupply" ? (
                    <EquipmentPicker
                      options={withWhere((data?.equipment ?? []).filter((e) => !zoneOfBox.has(e.id)))}
                      placeholder="the box that supplies it"
                      onCancel={() => setPicking(null)}
                      onPick={(o) => {
                        setPicking(null);
                        void run(() => api.link(o.id, zone.id));
                      }}
                    />
                  ) : (
                    <button className="small" disabled={busy} onClick={() => setPicking("zsupply")}>
                      Add a supply box…
                    </button>
                  )
                ) : null}
                {linkList(
                  "Exhausted by",
                  zone.exhaust,
                  (r) => void run(() => api.link(zone.id, r.id, "feeds", true)),
                  (r) => ({ subject: zone.id, object: r.id }),
                )}
                {canEdit ? (
                  picking === "zexhaust" ? (
                    <EquipmentPicker
                      options={withWhere((data?.equipment ?? []).filter((e) => !zoneOfBox.has(e.id)))}
                      placeholder="the box that exhausts it"
                      onCancel={() => setPicking(null)}
                      onPick={(o) => {
                        setPicking(null);
                        void run(() => api.link(zone.id, o.id));
                      }}
                    />
                  ) : (
                    <button className="small" disabled={busy} onClick={() => setPicking("zexhaust")}>
                      Add an exhaust box…
                    </button>
                  )
                ) : null}
                {linkList("Rooms", zone.rooms, (r) => void run(() => api.link(zone.id, r.id, "hasPart", true)))}
                {zone.rooms.length === 0 ? <div className="muted small">No rooms yet: tick them on the right.</div> : null}
                {pointsPanel({ id: zone.id, name: zone.name }, null)}
              </div>
            </div>
          ) : null}
          {(eq || coll) && !pt ? (
          <div className="panel">
            {coll ? (
              <div className="detail">
                <h2>
                  {coll.is_loop ? (
                    <Repeat className="ico" size={18} strokeWidth={1.75} aria-hidden="true" />
                  ) : (
                    <Workflow className="ico" size={18} strokeWidth={1.75} aria-hidden="true" />
                  )}{" "}
                  {coll.name}
                </h2>
                <div className="muted" data-tip={coll.curie}>
                  {coll.label}
                  {coll.located_in ? ` · ${coll.located_in.name}` : ""}
                </div>
                {coll.is_loop ? (
                  <>
                    {linkList(
                      "System",
                      coll.part_of ? [coll.part_of] : [],
                      (r) => void run(() => api.link(r.id, coll.id, "hasPart", true)),
                    )}
                    {canEdit && !coll.part_of ? (
                      picking === "system" ? (
                        <EquipmentPicker
                          options={withWhere((data?.collections ?? []).filter((c) => !c.is_loop))}
                          placeholder="the system it belongs to"
                          none="no system matches — add one under Systems and loops"
                          onCancel={() => setPicking(null)}
                          onPick={(o) => {
                            setPicking(null);
                            void run(() => api.link(o.id, coll.id, "hasPart"));
                          }}
                        />
                      ) : (
                        <button className="small" disabled={busy} onClick={() => setPicking("system")}>
                          Put under a system…
                        </button>
                      )
                    ) : null}
                    {(coll.supplied_by ?? []).length || (coll.supplies ?? []).length ? (
                      <>
                        <h3>Campus water</h3>
                        <ul className="links">
                          {joinsOf(coll).map((j) => (
                            <li key={j.loop.id}>
                              {j.both ? "Both ways with" : j.side === "from" ? "Supplied from" : "Supplies"}{" "}
                              <a
                                href="#"
                                onClick={(e) => {
                                  e.preventDefault();
                                  select(j.loop.id, false);
                                }}
                              >
                                {j.loop.name}
                              </a>{" "}
                              across {j.via.map((v) => v.name).join(", ")}{" "}
                              <span
                                className="muted small"
                                data-tip={j.stated ? "a person said which way the water goes" : "Plenum worked it out: the side with the chillers or the plant, else the one reaching more buildings"}
                              >
                                ({j.stated ? "stated" : "worked out"})
                              </span>
                              {canEdit ? (
                                <select
                                  className="small"
                                  aria-label="which way the water goes"
                                  data-tip="which way the water goes: what you say wins over what Plenum works out"
                                  disabled={busy}
                                  value={!j.stated ? "" : j.both ? "both" : j.side === "from" ? "supplied_by" : "supplies"}
                                  onChange={(e) =>
                                    void run(() =>
                                      api.setLoopDirection(coll.id, j.loop.id, (e.target.value || null) as LoopDirection | null),
                                    )
                                  }
                                >
                                  <option value="">worked out</option>
                                  <option value="supplied_by">{j.loop.name} supplies this loop</option>
                                  <option value="supplies">this loop supplies {j.loop.name}</option>
                                  <option value="both">both ways</option>
                                </select>
                              ) : null}
                            </li>
                          ))}
                        </ul>
                      </>
                    ) : null}
                    {canEdit && coll.carries && coll.carries !== "air" ? (
                      picking === "supplier" ? (
                        <EquipmentPicker
                          options={withWhere(allLoops.filter((l) => l.id !== coll.id && l.carries === coll.carries))}
                          placeholder="the loop it takes its water from (the campus loop)"
                          none="no loop of the same water: add the campus loop on the site, under Systems and loops"
                          onCancel={() => setPicking(null)}
                          onPick={(o) => {
                            setSupplier({ id: o.id, name: o.name });
                            setPicking("joint");
                          }}
                        />
                      ) : picking === "joint" && supplier ? (
                        <>
                          <div className="note-inline">
                            Joined to {supplier.name} across: the heat exchanger, or the pumps or valve its water enters
                            through. It goes on both loops.
                            <div className="row" style={{ gap: 6, marginTop: 4 }}>
                              <span className="muted small">which way</span>
                              <select
                                className="small"
                                aria-label="which way the water goes"
                                value={joinWay}
                                onChange={(e) => setJoinWay(e.target.value as LoopDirection | "")}
                              >
                                <option value="">worked out by Plenum</option>
                                <option value="supplied_by">{supplier.name} supplies this loop</option>
                                <option value="supplies">this loop supplies {supplier.name}</option>
                                <option value="both">both ways</option>
                              </select>
                            </div>
                          </div>
                          <EquipmentPicker
                            options={withWhere((data?.equipment ?? []).filter((e) => !e.edge))}
                            placeholder="the equipment on both loops"
                            onCancel={() => {
                              setPicking(null);
                              setSupplier(null);
                            }}
                            onPick={(o) => {
                              const from = supplier.id;
                              setPicking(null);
                              setSupplier(null);
                              const way = joinWay || null;
                              setJoinWay("");
                              void run(() => api.connectLoops(coll.id, from, [o.id], way));
                            }}
                          />
                        </>
                      ) : (
                        <button
                          className="small"
                          disabled={busy}
                          data-tip="a building's loop that takes its water from a campus loop"
                          onClick={() => setPicking("supplier")}
                        >
                          Connect to a supplying loop…
                        </button>
                      )
                    ) : null}
                    {linkList(
                      "Equipment on this loop",
                      coll.members,
                      (r) => void run(() => api.link(coll.id, r.id, "hasPart", true)),
                      undefined,
                      // members of several buildings: each with its building in front (0.45.0)
                      coll.spans ? (r) => coll.member_names?.[coll.members.indexOf(r)] ?? r.name : undefined,
                    )}
                    {canEdit ? (
                      picking === "member" ? (
                        <EquipmentPicker
                          options={withWhere((data?.equipment ?? []).filter((e) => !coll.members.some((m) => m.id === e.id)))}
                          placeholder="equipment to put on this loop"
                          onCancel={() => setPicking(null)}
                          onPick={(o) => {
                            setPicking(null);
                            void run(() => api.link(coll.id, o.id, "hasPart"));
                          }}
                        />
                      ) : (
                        <button className="small" disabled={busy} onClick={() => setPicking("member")}>
                          Put equipment on this loop…
                        </button>
                      )
                    ) : null}
                  </>
                ) : (
                  linkList(
                    "Loops",
                    coll.loops,
                    (r) => void run(() => api.link(coll.id, r.id, "hasPart", true)),
                  )
                )}
                {/* 0.18.3: the points that are no single equipment's — a duct pressure
                    two fans share, a loop's differential pressure — are the loop's */}
                {pointsPanel({ id: coll.id, name: coll.name }, null)}
              </div>
            ) : !eq ? null : (
              <div className="detail">
                <h2>
                  <Cog className="ico" size={18} strokeWidth={1.75} aria-hidden="true" /> {eq.name}
                </h2>
                <div className="muted" data-tip={eq.curie}>
                  class {eq.label} · {eq.points} point{eq.points === 1 ? "" : "s"}
                </div>

                <HistorianId id={eq.id} value={eq.historian_id} canEdit={canEdit} busy={busy} run={run} />
                <Service eq={eq} canEdit={canEdit} busy={busy} run={run} />
                <Aliases id={eq.id} aliases={eq.aliases} canEdit={canEdit} busy={busy} run={run} />
                <EquipmentFacts
                  id={eq.id}
                  curie={eq.curie}
                  label={eq.label}
                  attributes={eq.attributes}
                  canEdit={canEdit}
                  busy={busy}
                  run={run}
                />

                <h3>Located in</h3>
                <div className="row" style={{ gap: 8 }}>
                  <span>
                    <MapPin className="ico" size={13} strokeWidth={1.75} aria-hidden="true" />{" "}
                    {eq.located_in ? (
                      <>
                        {eq.located_in.name} <span className="muted">{eq.located_in.label}</span>
                      </>
                    ) : (
                      <span className="muted">not set</span>
                    )}
                  </span>
                  {canEdit ? (
                    placing ? (
                      <>
                        <span className="note-inline">click a space →</span>
                        <button className="small" onClick={() => setPlacing(false)}>Cancel</button>
                      </>
                    ) : (
                      <>
                        <button className="small" disabled={busy} data-tip="where it physically is — not the rooms it serves" onClick={() => setPlacing(true)}>
                          Set…
                        </button>
                        {eq.located_in ? (
                          <button className="small" disabled={busy} onClick={() => void run(() => api.setEquipment(eq.id, { clear_location: true }))}>
                            Clear
                          </button>
                        ) : null}
                      </>
                    )
                  ) : null}
                </div>

                <Connections id={eq.id} stamp={eq.feeds.length + eq.fed_by.length} onSelect={select} />

                {eq.part_of ? linkList("Part of", [eq.part_of], (r) => void run(() => api.link(r.id, eq.id, "hasPart", true))) : null}

                {linkList(
                  "Fed by",
                  eq.fed_by,
                  (r) => void run(() => api.link(r.id, eq.id, "feeds", true)),
                  (r) => ({ subject: r.id, object: eq.id }),
                )}
                {canEdit ? (
                  picking === "source" ? (
                    <EquipmentPicker
                      options={withWhere(others((o) => o.feeds.some((f) => f.id === eq.id)))}
                      placeholder="the equipment that feeds it"
                      onCancel={() => setPicking(null)}
                      onPick={(o) => {
                        setPicking(null);
                        void run(() => api.link(o.id, eq.id));
                      }}
                    />
                  ) : (
                    <button className="small" disabled={busy} data-tip="an air handler fed by the chiller plant and the boiler plant has two" onClick={() => setPicking("source")}>
                      Add a source…
                    </button>
                  )
                ) : null}

                {linkList(
                  "Feeds",
                  eq.feeds,
                  (r) => void run(() => api.link(eq.id, r.id, "feeds", true)),
                  (r) => ({ subject: eq.id, object: r.id }),
                )}
                {canEdit ? (
                  picking === "feeds" ? (
                    <EquipmentPicker
                      options={withWhere(others((o) => eq.feeds.some((f) => f.id === o.id)))}
                      placeholder="equipment that already exists"
                      onCancel={() => setPicking(null)}
                      onPick={(o) => {
                        setPicking(null);
                        void run(() => api.link(eq.id, o.id));
                      }}
                    />
                  ) : (
                    <button className="small" disabled={busy} data-tip="equipment that already exists; for a new one use the bar above" onClick={() => setPicking("feeds")}>
                      Feed existing equipment…
                    </button>
                  )
                ) : null}

                {linkList(
                  "Loops",
                  eq.loops,
                  (r) => void run(() => api.link(r.id, eq.id, "hasPart", true)),
                )}
                {canEdit ? (
                  picking === "loop" ? (
                    <EquipmentPicker
                      options={withWhere(allLoops.filter((l) => !eq.loops.some((x) => x.id === l.id)))}
                      placeholder="a loop it is connected to"
                      none="no loop matches — add one under Systems and loops"
                      onCancel={() => setPicking(null)}
                      onPick={(o) => {
                        setPicking(null);
                        void run(() => api.link(o.id, eq.id, "hasPart"));
                      }}
                    />
                  ) : (
                    <button className="small" disabled={busy} onClick={() => setPicking("loop")}>
                      Put on a loop…
                    </button>
                  )
                ) : null}

                {linkList("Parts", eq.parts, (r) => void run(() => api.link(eq.id, r.id, "hasPart", true)))}
                {canEdit ? (
                  picking === "part" ? (
                    <EquipmentPicker
                      options={withWhere(others((o) => !!o.part_of))}
                      placeholder="equipment that already exists"
                      onCancel={() => setPicking(null)}
                      onPick={(o) => {
                        setPicking(null);
                        void run(() => api.link(eq.id, o.id, "hasPart"));
                      }}
                    />
                  ) : (
                    <button className="small" disabled={busy} data-tip="make equipment that already exists a part of this one" onClick={() => setPicking("part")}>
                      Add existing equipment as a part…
                    </button>
                  )
                ) : null}

                {pointsPanel({ id: eq.id, name: eq.name }, eq)}
              </div>
            )}
          </div>
          ) : null}
          {!pt && !space && !zone && !eq && !coll ? (
            <div className="panel">
              <Empty>Select a system, a loop or an equipment on the left to see it here.</Empty>
            </div>
          ) : null}
        </div>

        <div className="panel conn-pane">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <b>Spaces</b>
            {placing && eq ? (
              <span className="muted small">where is {eq.name}?</span>
            ) : tickZone && canEdit ? (
              <span className="muted small" data-tip="the rooms are listed once, on the zone: its supply box feeds them and its exhaust box takes their air back">
                tick the rooms of{" "}
                {zone ? (
                  tickZone.name
                ) : (
                  <a
                    href="#"
                    onClick={(e) => {
                      e.preventDefault();
                      select(tickZone.id);
                    }}
                  >
                    {tickZone.name}
                  </a>
                )}
              </span>
            ) : eq && canEdit ? (
              <select
                className="small"
                value={spaceMode}
                data-tip="what a tick means"
                onChange={(e) => setSpaceMode(e.target.value as "feeds" | "fedby")}
              >
                <option value="feeds">tick what {eq.name} feeds</option>
                <option value="fedby">tick what feeds {eq.name}</option>
              </select>
            ) : null}
          </div>
          <div className="conn-list">
            {spaces.length === 0 ? (
              <div className="muted small" style={{ padding: 8 }}>
                No spaces yet.
              </div>
            ) : (
              spaces.map((s) => (
                <SpaceRow
                  key={s.id}
                  node={s}
                  depth={0}
                  feeders={feeders}
                  fedFrom={fedFrom}
                  mode={spaceMode}
                  equipment={eq}
                  zone={tickZone}
                  placing={placing}
                  busy={busy}
                  canEdit={canEdit}
                  onToggle={(space, on) =>
                    tickZone
                      ? void run(() => api.link(tickZone.id, space.id, "hasPart", !on))
                      : eq &&
                    void run(() =>
                      spaceMode === "feeds" ? api.link(eq.id, space.id, "feeds", !on) : api.link(space.id, eq.id, "feeds", !on),
                    )
                  }
                  onPlace={(space) =>
                    eq &&
                    void run(
                      () => api.setEquipment(eq.id, { located_in: space.id }),
                      () => setPlacing(false),
                    )
                  }
                />
              ))
            )}
          </div>
        </div>
      </SplitPanes>
    </div>
  );
}
