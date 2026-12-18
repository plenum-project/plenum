import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Background, Controls, Handle, MarkerType, Panel, Position, ReactFlow, ViewportPortal, type Connection, type Edge, type Node, type NodeChange, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import ELK, { type ElkNode } from "elkjs/lib/elk.bundled.js";
import { api, type MechEquipment, type MechanicalResult, type Medium } from "./api";
import { fitWidth, textWidth, useDeleteKey, type Places, type Undoable } from "./diagram";
import { Loading } from "./States";
import { withBuilding } from "./shown";

// One loop of the mechanical model as a line diagram: the equipment on it,
// drawn from the model each time, in the loop's colour — chilled water blue,
// hot water red, condenser water teal, air green. Nothing about the medium is
// on a link; the colour is the loop's class.
//
// A loop is drawn as a loop (0.12.0), not as a tree:
//
// - a water loop is a ring. What nothing else on the loop feeds is the source
//   side, on the left; everything else is a load. A supply line runs along
//   the top from the sources, each load hangs from it, and a return line runs
//   back along the bottom: up through the sources, out along the supply, down
//   through the loads, back along the return. The lines are the loop itself,
//   not single `feeds` links, so links are not drawn or removed on this
//   picture: that is the middle pane's.
// - an air loop is a path, left to right: the air handler, the boxes it
//   feeds, the zones (one box for all of them: how many zones and rooms), the
//   exhaust boxes the zones feed, the exhaust fan. Each arrow is a `feeds`
//   link, upstream to downstream.
//
// In both: an equipment is a box; its parts that are on the loop are drawn
// inside it; four or more alike (the boxes of one air handler, the reheat
// boxes on a hot water loop) are drawn together as a block, in rows — a
// hundred boxes in a line is not a diagram. Boxes are never coloured.
//
// The whole building at once is not drawn (0.12.0 dropped "All equipment":
// every line grey and too many of them to read). What is on no loop is listed
// under Systems and loops.
//
// Editable, for whoever may change the model:
// - drag from one box's handle to another box: the first feeds the second
// - on an air loop, click a line, then Remove link (or Delete). A line to or
//   from a block is many links drawn as one: use the middle pane
// - drag a box and it stays there. The first move saves where every box of
//   this picture is; Reset layout goes back to the generated one. Places are
//   the drawing, not the model, and each loop keeps its own.
// - Shift-drag a rectangle or Ctrl-click (⌘-click on a Mac) gathers boxes
//   that then move together; a click on the background clears the selection;
//   moves and links are undone by the page (Ctrl+Z).
// A click still selects, as in the tree.

const elk = new ELK();
const W = 172; // a box with no parts
const H = 48;
const HEAD = 40; // the room a box's own name takes above its parts
const GAP = 10; // between the boxes of a block
const BLOCK_FROM = 4; // this many ends of a chain with the same sources are drawn as a block
const blockCols = (n: number) => (n <= 6 ? Math.min(n, 3) : n <= 24 ? 4 : 6);
// on a path drawn left to right a block is tall, not wide: the path stays short
const pathCols = (n: number) => (n <= 8 ? 1 : n <= 40 ? 2 : n <= 120 ? 3 : 4);
const isZone = (f: { curie: string }) => f.curie === "rec:HVACZone" || f.curie === "brick:HVAC_Zone";
// what a box says of its spaces: its zone by name, else how many rooms
const spacesOf = (refs: { kind: string; curie: string; name: string }[]) => {
  const at = refs.filter((f) => f.kind === "location");
  const zones = at.filter(isZone);
  if (zones.length) return { text: zones.length === 1 ? zones[0].name : `${zones.length} zones`, names: zones.map((z) => z.name) };
  return { text: at.length ? `${at.length} room${at.length === 1 ? "" : "s"}` : "", names: at.map((r) => r.name) };
};

type EqData = {
  e: MechEquipment;
  group: boolean; // it has parts drawn inside it
  selected: boolean;
  multi: boolean; // one of several boxes gathered to move together
  canLink: boolean; // the handles show: a link can be drawn from and to it
  shown: string; // its name as drawn: with its building in front where buildings mix (0.45.0)
  from: string | null; // the loop it takes water from, drawn on the source side (0.45.0)
  across: boolean; // drawn left to right (an air loop): lines enter on the left, leave on the right
};
type EqNode = Node<EqData, "eq">;

function EqBox({ data }: NodeProps<EqNode>) {
  const { e } = data;
  const rooms = spacesOf(e.feeds);
  const from = spacesOf(e.fed_by);
  return (
    <div
      className={"dg-node" + (data.group ? " group" : "") + (data.selected ? " sel" : "") + (data.multi ? " multi" : "") + (e.in_service === false ? " out" : "")}
      data-tip={data.group ? undefined : e.curie}
    >
      <Handle type="target" position={data.across ? Position.Left : Position.Top} isConnectable={data.canLink} className={data.canLink ? "live" : ""} />
      <div className="dg-head">
        <b data-tip={data.shown !== e.name && e.building ? `in ${e.building.name}` : undefined}>{data.shown}</b>
        <span className="dg-meta">
        {rooms.text ? <span data-tip={"feeds " + rooms.names.join(", ")}>→ {rooms.text}</span> : null}
        {from.text ? <span data-tip={"fed by " + from.names.join(", ") + ": the exhaust or return side"}>← {from.text}</span> : null}
        {e.points ? (
          <span data-tip="points on it">
            {e.points} pt{e.points === 1 ? "" : "s"}
          </span>
        ) : null}
        </span>
      </div>
      <div className="cls">
        {e.label}
        {data.from ? <span data-tip="this loop takes its water across it from that loop"> · {data.from}</span> : null}
        {e.in_service === false ? <span data-tip="out of service: its points are not read"> · out of service{e.service_changed_on ? ` since ${e.service_changed_on}` : ""}</span> : null}
      </div>
      <Handle type="source" position={data.across ? Position.Right : Position.Bottom} isConnectable={data.canLink} className={data.canLink ? "live" : ""} />
    </div>
  );
}

// the frame around a block of terminal units: the arrow from what feeds them ends here
function Block({ data }: NodeProps<Node<{ across: boolean }, "block">>) {
  return (
    <div className="dg-block">
      <Handle type="target" position={data.across ? Position.Left : Position.Top} isConnectable={false} />
      <Handle type="source" position={data.across ? Position.Right : Position.Bottom} isConnectable={false} />
    </div>
  );
}

// the zones of an air loop, as one box: between the boxes that supply them
// and the boxes that exhaust them
type ZonesData = { zones: number; rooms: number };
function ZonesBox({ data }: NodeProps<Node<ZonesData, "zones">>) {
  const n = (k: number, what: string) => `${k} ${what}${k === 1 ? "" : "s"}`;
  return (
    <div className="dg-node dg-zones" data-tip="the spaces this air goes through: listed under Equipment, By zone">
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <div className="dg-head">
        <b>{data.zones ? n(data.zones, "zone") : n(data.rooms, "room")}</b>
      </div>
      <div className="cls">{data.zones ? n(data.rooms, "room") : "no zones yet"}</div>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  );
}
const ZONES = "zones:"; // the id of that box

const nodeTypes = { eq: EqBox, block: Block, zones: ZonesBox };

const colour = (m: Medium | null | undefined) => (m ? `var(--flow-${m.replace("_", "-")})` : "var(--accent)");

type Laid = { id: string; x: number; y: number; w: number; h: number; parent: string | null };

// boxes placed in rows inside another: a block of terminal units (`frame`),
// or the parts of an equipment that have no links of their own
// (`cw`: the width of each box in it — the widest member's, so rows line up)
type Block = { id: string; members: string[]; cols: number; top: number; frame: boolean; cw: number };

// how wide an equipment's box must be for its two lines: `shown` is its name
// as drawn, `extra` what is written after its class
function eqWidth(e: MechEquipment, shown: string, extra: string | null): number {
  const rooms = spacesOf(e.feeds).text;
  const from = spacesOf(e.fed_by).text;
  const meta = [
    rooms ? `→ ${rooms}` : "",
    from ? `← ${from}` : "",
    e.points ? `${e.points} pt${e.points === 1 ? "" : "s"}` : "",
  ].filter(Boolean);
  const metaW = meta.reduce((w, t) => w + textWidth(t, 11) + 7, meta.length ? 8 : 0);
  return fitWidth([textWidth(shown, 13.5, true) + metaW + 8, textWidth(e.label + (extra ? ` · ${extra}` : ""), 11.5)], 26, W, 360);
}

const fedBySpace = (e: MechEquipment) => e.fed_by.some((f) => f.kind === "location");
const feedsSpace = (e: MechEquipment) => e.feeds.some((f) => f.kind === "location");

// An air loop as ELK's graph, left to right: parts nested in their whole,
// every feeds link an edge — except that boxes alike (the ends of a chain with
// the same sources: one air handler's boxes; the exhaust boxes of one fan)
// become one block, placed here in rows, with one edge to or from the block.
// `spaces`: the zones box between the supply side and the exhaust side.
function toElk(
  equipment: MechEquipment[],
  width: (id: string) => number,
  spaces: ZonesData | null,
): { graph: ElkNode; edges: [string, string][]; blocks: Block[] } {
  const byId = new Map(equipment.map((e) => [e.id, e]));
  const widest = (ids: string[]) => Math.max(W, ...ids.map(width));
  const feedsEq = (e: MechEquipment) => e.feeds.filter((f) => f.kind === "equipment" && byId.has(f.id) && f.id !== e.id);
  const sources = (e: MechEquipment) => e.fed_by.filter((f) => f.kind === "equipment" && byId.has(f.id) && f.id !== e.id);
  const partsOf = (e: MechEquipment) => e.parts.filter((p) => byId.has(p.id)).map((p) => byId.get(p.id)!);
  const top = (e: MechEquipment) => !e.part_of || !byId.has(e.part_of.id);
  const ids = (refs: { id: string }[]) => refs.map((f) => f.id).sort().join("+");

  const groups = new Map<string, string[]>();
  for (const e of equipment) {
    if (!top(e) || partsOf(e).length) continue;
    let key: string;
    // the ends of a chain: by what feeds them. With no source at all they are
    // not linked yet: also one block, with no arrow
    if (!feedsEq(e).length) key = (fedBySpace(e) ? "x|" : "") + ids(sources(e));
    // exhaust boxes: a space feeds them, and they feed the same fan
    else if (fedBySpace(e) && !sources(e).length) key = "x>" + ids(feedsEq(e));
    else continue;
    groups.set(key, [...(groups.get(key) ?? []), e.id]);
  }
  const blocks: Block[] = [];
  const inBlock = new Map<string, string>(); // equipment id -> its block's id
  for (const [key, members] of groups) {
    if (members.length < BLOCK_FROM) continue;
    const id = "block:" + key;
    blocks.push({ id, members, cols: pathCols(members.length), top: GAP, frame: true, cw: widest(members) });
    for (const m of members) inBlock.set(m, id);
  }

  const seen = new Set<string>();
  const node = (e: MechEquipment): ElkNode => {
    seen.add(e.id);
    const kids = partsOf(e).filter((k) => !seen.has(k.id));
    // parts with nothing between them are set out in rows; once they feed one
    // another, ELK orders them
    if (kids.length && kids.every((k) => !partsOf(k).length && !feedsEq(k).length && !sources(k).length)) {
      const cols = kids.length <= 4 ? Math.min(kids.length, 2) : 3;
      for (const k of kids) seen.add(k.id);
      const cw = widest(kids.map((k) => k.id));
      blocks.push({ id: e.id, members: kids.map((k) => k.id), cols, top: HEAD, frame: false, cw });
      return { id: e.id, width: Math.max(cols * (cw + GAP) + GAP, width(e.id)), height: HEAD + Math.ceil(kids.length / cols) * (H + GAP) };
    }
    return kids.length
      ? {
          id: e.id,
          children: kids.map(node),
          layoutOptions: {
            "elk.padding": `[top=${HEAD},left=${GAP},bottom=${GAP},right=${GAP}]`,
            "elk.nodeSize.constraints": "MINIMUM_SIZE",
            "elk.nodeSize.minimum": `(${width(e.id)},${H})`,
          },
        }
      : { id: e.id, width: width(e.id), height: H };
  };
  const tops: ElkNode[] = equipment.filter((e) => top(e) && !inBlock.has(e.id)).map(node);
  for (const e of equipment) if (!seen.has(e.id) && !inBlock.has(e.id)) tops.push(node(e)); // a part whose whole is out of scope
  for (const b of blocks.filter((x) => x.frame)) {
    const rows = Math.ceil(b.members.length / b.cols);
    tops.push({ id: b.id, width: b.cols * (b.cw + GAP) + GAP, height: rows * (H + GAP) + GAP });
  }
  const edges: [string, string][] = [];
  const have = new Set<string>();
  const edge = (from: string, to: string) => {
    if (from === to || have.has(from + ">" + to)) return;
    have.add(from + ">" + to);
    edges.push([from, to]);
  };
  const end = (id: string) => inBlock.get(id) ?? id;
  for (const e of equipment) for (const f of feedsEq(e)) edge(end(e.id), end(f.id));
  if (spaces) {
    tops.push({ id: ZONES, width: 150, height: H });
    for (const e of equipment) {
      if (feedsSpace(e)) edge(end(e.id), ZONES);
      if (fedBySpace(e)) edge(ZONES, end(e.id));
    }
  }
  return {
    graph: {
      id: "root",
      children: tops,
      edges: edges.map(([s, t]) => ({ id: `${s}>${t}`, sources: [s], targets: [t] })),
      layoutOptions: {
        "elk.algorithm": "layered",
        "elk.direction": "RIGHT",
        "elk.hierarchyHandling": "INCLUDE_CHILDREN",
        "elk.layered.spacing.nodeNodeBetweenLayers": "64",
        "elk.spacing.nodeNode": "26",
        "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
      },
    },
    edges,
    blocks,
  };
}

// A water loop as a ring: the boxes in one row, sources first, then the
// loads; the supply and return lines are drawn from where the boxes are
// (`Pipes`). A source is what nothing else on the loop feeds and that feeds
// something on it, and (0.45.0) whatever the model names a source of the loop
// (`given`): what makes its water (a chiller, a boiler, a plant) and the
// equipment it takes water across from a supplying loop, linked or not, so
// a campus loop's plants are not hung beside the loads. Everything else
// hangs between the two lines. A box's
// parts on the loop are set out inside it, and four or more loads of one
// class are one block.
const RING_GAP = 34; // between two boxes of the ring
const RING_SPLIT = 84; // between the source side and the loads
function ringLayout(
  equipment: MechEquipment[],
  width: (id: string) => number,
  given: Set<string> = new Set(),
): { nodes: Laid[]; blocks: Block[]; ring: Ring } {
  const byId = new Map(equipment.map((e) => [e.id, e]));
  const widest = (ids: string[]) => Math.max(W, ...ids.map(width));
  const rootOf = (e: MechEquipment): string => {
    let at = e;
    const seen = new Set<string>();
    while (at.part_of && byId.has(at.part_of.id) && !seen.has(at.id)) {
      seen.add(at.id);
      at = byId.get(at.part_of.id)!;
    }
    return at.id;
  };
  const inside = new Map<string, string[]>(); // a top box -> its parts on the loop
  for (const e of equipment) {
    const root = rootOf(e);
    if (root !== e.id) inside.set(root, [...(inside.get(root) ?? []), e.id]);
  }
  const tops = equipment.filter((e) => rootOf(e) === e.id);
  const fed = new Set<string>(); // top boxes something else on the loop feeds
  const feeds = new Set<string>();
  for (const e of equipment)
    for (const f of e.feeds) {
      const to = f.kind === "equipment" ? byId.get(f.id) : undefined;
      if (!to || rootOf(to) === rootOf(e)) continue;
      feeds.add(rootOf(e));
      fed.add(rootOf(to));
    }
  const blocks: Block[] = [];
  const size = new Map<string, [number, number]>();
  for (const e of tops) {
    const kids = inside.get(e.id) ?? [];
    if (!kids.length) {
      size.set(e.id, [width(e.id), H]);
      continue;
    }
    const cols = kids.length <= 4 ? Math.min(kids.length, 2) : 3;
    const cw = widest(kids);
    blocks.push({ id: e.id, members: kids, cols, top: HEAD, frame: false, cw });
    size.set(e.id, [Math.max(cols * (cw + GAP) + GAP, width(e.id)), HEAD + Math.ceil(kids.length / cols) * (H + GAP)]);
  }
  const named = new Set([...given].filter((id) => byId.has(id)).map((id) => rootOf(byId.get(id)!)));
  const sources = tops.filter((e) => named.has(e.id) || (feeds.has(e.id) && !fed.has(e.id))).map((e) => e.id);
  const rest = tops.filter((e) => !sources.includes(e.id));
  // loads alike, four or more: one block
  const alike = new Map<string, string[]>();
  for (const e of rest) if (!inside.has(e.id)) alike.set(e.curie, [...(alike.get(e.curie) ?? []), e.id]);
  const loads: string[] = [];
  const blocked = new Set<string>();
  for (const e of rest) {
    const group = alike.get(e.curie) ?? [];
    if (inside.has(e.id) || group.length < BLOCK_FROM) {
      loads.push(e.id);
      continue;
    }
    if (blocked.has(e.curie)) continue;
    blocked.add(e.curie);
    const id = "block:" + e.curie;
    const cols = blockCols(group.length);
    const cw = widest(group);
    blocks.push({ id, members: group, cols, top: GAP, frame: true, cw });
    size.set(id, [cols * (cw + GAP) + GAP, Math.ceil(group.length / cols) * (H + GAP) + GAP]);
    loads.push(id);
  }
  const nodes: Laid[] = [];
  let x = 0;
  const place = (id: string) => {
    const [w, h] = size.get(id)!;
    nodes.push({ id, x, y: 0, w, h, parent: null });
    x += w + RING_GAP;
  };
  sources.forEach(place);
  if (sources.length) x += RING_SPLIT - RING_GAP;
  loads.forEach(place);
  return { nodes, blocks, ring: { sources, loads } };
}

// The loop's own lines, drawn from where its boxes are now: up out of each
// source to the supply line, along it, down into each load, out of each load
// to the return line, and back along it into the sources.
type Ring = { sources: string[]; loads: string[] };
type Box = { x: number; y: number; w: number; h: number };
const PIPE = 46; // how far the supply and return lines sit from the boxes
function Pipes({ sources, loads, colour: c }: { sources: Box[]; loads: Box[]; colour: string }) {
  const all = [...sources, ...loads];
  if (!all.length) return null;
  const top = Math.min(...all.map((b) => b.y)) - PIPE;
  const bot = Math.max(...all.map((b) => b.y + b.h)) + PIPE;
  const mid = (b: Box) => b.x + b.w / 2;
  const left = Math.min(...all.map(mid));
  const right = Math.max(...all.map(mid));
  const head = (x: number, y: number, dir: "up" | "down" | "left" | "right") => {
    const a = 6;
    const pts =
      dir === "down" ? [[x - a, y - 2 * a], [x + a, y - 2 * a], [x, y]]
      : dir === "up" ? [[x - a, y + 2 * a], [x + a, y + 2 * a], [x, y]]
      : dir === "right" ? [[x - 2 * a, y - a], [x - 2 * a, y + a], [x, y]]
      : [[x + 2 * a, y - a], [x + 2 * a, y + a], [x, y]];
    return <polygon points={pts.map((p) => p.join(",")).join(" ")} fill={c} stroke="none" />;
  };
  const along = (left + right) / 2;
  return (
    <ViewportPortal>
      <svg className="dg-pipes" style={{ position: "absolute", left: 0, top: 0, overflow: "visible", pointerEvents: "none" }} width={1} height={1}>
        <g stroke={c} strokeWidth={2.5} fill="none" strokeLinecap="round">
          <line x1={left} y1={top} x2={right} y2={top} />
          <line x1={left} y1={bot} x2={right} y2={bot} />
          {sources.map((b, i) => (
            <g key={"s" + i}>
              <line x1={mid(b)} y1={b.y} x2={mid(b)} y2={top} />
              <line x1={mid(b)} y1={bot} x2={mid(b)} y2={b.y + b.h} />
              {head(mid(b), b.y + b.h, "up")}
            </g>
          ))}
          {loads.map((b, i) => (
            <g key={"l" + i}>
              <line x1={mid(b)} y1={top} x2={mid(b)} y2={b.y} />
              <line x1={mid(b)} y1={b.y + b.h} x2={mid(b)} y2={bot} />
              {head(mid(b), b.y, "down")}
            </g>
          ))}
          {right - left > 60 ? (
            <>
              {head(along + 6, top, "right")}
              {head(along - 6, bot, "left")}
            </>
          ) : null}
        </g>
        <text x={left} y={top - 8} className="dg-pipe-label">supply</text>
        <text x={left} y={bot + 18} className="dg-pipe-label">return</text>
      </svg>
    </ViewportPortal>
  );
}

function flatten(n: ElkNode, parent: string | null, out: Laid[]) {
  for (const c of n.children ?? []) {
    out.push({ id: c.id, x: c.x ?? 0, y: c.y ?? 0, w: c.width ?? W, h: c.height ?? H, parent });
    flatten(c, c.id, out);
  }
}

export default function MechDiagram({
  data,
  selected,
  loop,
  onSelect,
  view,
  canEdit,
  onLink,
  onUnlink,
  onDeselect,
  onMoved,
}: {
  view: string; // names this picture, for where its boxes were put
  canEdit: boolean;
  onLink: (from: string, to: string) => void; // a line was drawn: `from` feeds `to`
  onUnlink: (from: string, to: string) => void;
  onDeselect: () => void; // the background was clicked
  onMoved: (u: Undoable) => void; // boxes were moved: how to put them back
  data: MechanicalResult;
  selected: string | null;
  loop: string; // the loop drawn, in its colour
  onSelect: (id: string) => void;
}) {
  // what is drawn: the equipment on the loop
  const equipment = useMemo(() => data.equipment.filter((e) => e.loops.some((l) => l.id === loop)), [data, loop]);
  // an air loop is a path, left to right; any other loop is a ring
  const air = data.collections.find((c) => c.id === loop)?.carries === "air";
  // an air loop's spaces: the zones and rooms its boxes feed or are fed by
  const spaces = useMemo<ZonesData | null>(() => {
    if (!air) return null;
    const zoneRooms = new Map(data.zones.map((z) => [z.id, z.rooms]));
    const zones = new Set<string>();
    const rooms = new Set<string>();
    for (const e of equipment)
      for (const f of [...e.feeds, ...e.fed_by]) {
        if (f.kind !== "location") continue;
        const inZone = zoneRooms.get(f.id);
        if (inZone) {
          zones.add(f.id);
          for (const r of inZone) rooms.add(r.id);
        } else rooms.add(f.id);
      }
    return zones.size + rooms.size ? { zones: zones.size, rooms: rooms.size } : null;
  }, [air, data.zones, equipment]);
  const [laid, setLaid] = useState<{ nodes: Laid[]; edges: [string, string][]; blocks: Block[]; ring: Ring | null } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const coll = data.collections.find((c) => c.id === loop);
  // where buildings mix (a campus loop, or another building's equipment at
  // this one's edge), the building goes in front of the name (0.45.0)
  const shownOf = (e: MechEquipment) =>
    coll?.spans || (e.building && data.scope && e.building.id !== data.scope.id) ? withBuilding(e.name, e.building) : e.name;
  // the equipment this loop takes water across, and from which loop (0.45.0)
  const fromOf = useMemo(() => {
    const m = new Map<string, string>();
    for (const j of coll?.supplied_by ?? [])
      for (const v of j.via) m.set(v.id, (j.both ? "⇄ " : "from ") + j.loop.name);
    return m;
  }, [coll]);
  const given = useMemo(() => new Set(coll?.sources ?? []), [coll]);
  // every box with the width its text needs
  const widths = useMemo(() => new Map(equipment.map((e) => [e.id, eqWidth(e, shownOf(e), fromOf.get(e.id) ?? (e.in_service === false ? "out of service since 0000-00-00" : null))])), // eslint-disable-next-line react-hooks/exhaustive-deps
    [equipment, data.scope, coll]);
  // lay out again only when what is drawn changes: the boxes, what is inside what, the links
  const shape = useMemo(
    () =>
      JSON.stringify(
        [air, spaces, [...given].sort(), equipment.map((e) => [e.id, e.curie, e.part_of?.id ?? "", e.feeds.filter((f) => f.kind === "equipment").map((f) => f.id), feedsSpace(e), fedBySpace(e), widths.get(e.id)])],
      ),
    [equipment, widths, air, spaces, given],
  );
  useEffect(() => {
    let live = true;
    const inRows = (blocks: Block[], nodes: Laid[]) => {
      for (const b of blocks) // a block's boxes, in rows, in the order the model lists them
        b.members.forEach((m, i) =>
          nodes.push({ id: m, x: GAP + (i % b.cols) * (b.cw + GAP), y: b.top + Math.floor(i / b.cols) * (H + GAP), w: b.cw, h: H, parent: b.id }),
        );
    };
    if (!air) {
      const { nodes, blocks, ring } = ringLayout(equipment, (id) => widths.get(id) ?? W, given);
      inRows(blocks, nodes);
      setLaid({ nodes, edges: [], blocks, ring });
      setErr(null);
      return;
    }
    const { graph, edges, blocks } = toElk(equipment, (id) => widths.get(id) ?? W, spaces);
    elk
      .layout(graph)
      .then((g) => {
        if (!live) return;
        const nodes: Laid[] = [];
        flatten(g, null, nodes);
        inRows(blocks, nodes);
        setLaid({ nodes, edges, blocks, ring: null });
        setErr(null);
      })
      .catch((e) => live && setErr((e as Error).message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape]);

  const byId = useMemo(() => new Map(equipment.map((e) => [e.id, e])), [equipment]);

  // where boxes were put: saved for this picture, plus the move in hand
  const [placed, setPlaced] = useState<Record<string, [number, number]>>({});
  const [arranged, setArranged] = useState(false); // this picture has saved places
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [line, setLine] = useState<string | null>(null); // the selected line, "from>to"
  const [multi, setMulti] = useState<Set<string>>(new Set()); // the boxes that move together
  const before = useRef<Places | null>(null); // where everything was when a drag began
  useEffect(() => {
    let live = true;
    api
      .diagramPositions(view)
      .then((r) => {
        if (!live) return;
        setPlaced(r.positions);
        setArranged(Object.keys(r.positions).length > 0);
      })
      .catch(() => undefined); // unsaved places are not an error: the layout stands
    return () => {
      live = false;
    };
  }, [view]);
  const tops = useMemo(() => (laid?.nodes ?? []).filter((n) => !n.parent), [laid]);
  const at = (n: Laid): [number, number] => (!n.parent && placed[n.id] ? placed[n.id] : [n.x, n.y]);
  const onNodesChange = useCallback(
    (changes: NodeChange[]) => {
      const picked = changes.filter((c) => c.type === "select");
      if (picked.length)
        setMulti((cur) => {
          const next = new Set(cur);
          for (const c of picked) if (c.type === "select") c.selected ? next.add(c.id) : next.delete(c.id);
          return next;
        });
      const moved = changes.filter((c) => c.type === "position" && c.position);
      if (!moved.length) return;
      setPlaced((p) => {
        const next = { ...p };
        for (const c of moved) if (c.type === "position" && c.position) next[c.id] = [c.position.x, c.position.y];
        return next;
      });
    },
    [],
  );
  // a box was let go: keep where every box of this picture is
  const savePlaces = (next: Record<string, [number, number]>) => {
    const all: Record<string, [number, number]> = {};
    for (const n of tops) all[n.id] = next[n.id] ?? [n.x, n.y];
    setSaveErr(null);
    api
      .saveDiagramPositions(view, all)
      .then((r) => {
        if (r.problems?.length) return setSaveErr(r.problems.join("; "));
        setPlaced(all);
        setArranged(true);
      })
      .catch((e) => setSaveErr((e as Error).message));
  };
  // back to where things were: the places saved then, or none (the generated layout)
  const restorePlaces = (to: Places) => {
    setSaveErr(null);
    return api
      .saveDiagramPositions(view, to.arranged ? to.placed : {})
      .then(() => {
        setPlaced(to.arranged ? to.placed : {});
        setArranged(to.arranged);
      })
      .catch((e) => setSaveErr((e as Error).message));
  };
  const resetPlaces = () => {
    const was: Places = { placed, arranged };
    setSaveErr(null);
    api
      .saveDiagramPositions(view, {})
      .then(() => {
        setPlaced({});
        setArranged(false);
        onMoved({ what: "Reset layout", undo: () => restorePlaces(was) });
      })
      .catch((e) => setSaveErr((e as Error).message));
  };
  const dragStart = () => {
    before.current = { placed, arranged };
  };
  const dragStop = (moved: Node[]) => {
    const top = moved.filter((n) => !n.parentId);
    if (!top.length) return;
    const next = { ...placed };
    for (const n of top) next[n.id] = [n.position.x, n.position.y];
    const was = before.current;
    before.current = null;
    savePlaces(next);
    if (!was) return;
    const name = top.length === 1 ? (byId.get(top[0].id)?.name ?? "a block") : `${top.length} boxes`;
    onMoved({ what: `moving ${name}`, undo: () => restorePlaces(was) });
  };
  const nodes = useMemo<Node[]>(() => {
    const out: Node[] = [];
    for (const n of laid?.nodes ?? []) {
      const e = byId.get(n.id);
      const block = laid!.blocks.find((b) => b.frame && b.id === n.id);
      if (block)
        out.push({
          id: n.id,
          type: "block",
          position: { x: at(n)[0], y: at(n)[1] },
          width: n.w,
          height: n.h,
          draggable: canEdit,
          connectable: false,
          selectable: canEdit,
          selected: multi.has(n.id),
          data: { across: air },
        });
      if (n.id === ZONES && spaces)
        out.push({
          id: n.id,
          type: "zones",
          position: { x: at(n)[0], y: at(n)[1] },
          width: n.w,
          height: n.h,
          draggable: canEdit,
          connectable: false,
          selectable: canEdit,
          selected: multi.has(n.id),
          data: spaces,
        });
      if (!e) continue;
      out.push({
        id: n.id,
        type: "eq",
        position: { x: at(n)[0], y: at(n)[1] },
        ...(n.parent ? { parentId: n.parent } : {}),
        width: n.w,
        height: n.h,
        draggable: canEdit && !n.parent,
        connectable: canEdit,
        // which one is selected is Plenum's own, the same as the tree's; the
        // canvas only gathers the boxes that are not inside another, to move them
        selectable: canEdit && !n.parent,
        selected: !n.parent && multi.has(n.id),
        data: {
          e,
          group: laid!.nodes.some((c) => c.parent === n.id),
          selected: selected === n.id,
          multi: multi.size > 1 && !n.parent && multi.has(n.id),
          canLink: canEdit,
          shown: shownOf(e),
          from: fromOf.get(e.id) ?? null,
          across: air,
        },
      });
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [laid, byId, selected, data.scope, placed, canEdit, multi, air, spaces]);
  // every line the loop's colour
  const stroke = colour(data.collections.find((c) => c.id === loop)?.carries);
  // a ring's boxes where they are now, for its lines
  const ringBoxes = (ids: string[]): Box[] =>
    tops.filter((n) => ids.includes(n.id)).map((n) => ({ x: at(n)[0], y: at(n)[1], w: n.w, h: n.h }));
  const edges = useMemo<Edge[]>(
    () =>
      (laid?.edges ?? []).map(([s, t]) => ({
        id: `${s}>${t}`,
        source: s,
        target: t,
        type: "smoothstep",
        selectable: false, // a line is picked by Plenum's own click, not the canvas's
        style: { stroke: line === `${s}>${t}` ? "var(--accent)" : stroke, strokeWidth: line === `${s}>${t}` ? 3 : 2 },
        markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color: line === `${s}>${t}` ? "var(--accent)" : stroke },
        interactionWidth: 18,
        zIndex: 1,
      })),
    [laid, loop, stroke, line],
  );
  // the selected line, as the two equipment it joins; a line to a block is many
  const picked = useMemo(() => {
    if (!line) return null;
    const [s, t] = line.split(">");
    const from = byId.get(s);
    const to = byId.get(t);
    const block = laid?.blocks.find((b) => b.frame && b.id === t);
    if (!from || (!to && !block)) return null;
    return { from, to: to ?? null, many: block ? block.members.length : 0 };
  }, [line, byId, laid]);
  const onConnect = (c: Connection) => {
    // only between two equipment, and not one that is already there
    if (!c.source || !c.target || c.source === c.target) return;
    const from = byId.get(c.source);
    if (!from || !byId.has(c.target) || from.feeds.some((f) => f.id === c.target)) return;
    onLink(c.source, c.target);
  };

  const removeLine = () => {
    if (!picked?.to) return;
    onUnlink(picked.from.id, picked.to.id);
    setLine(null);
  };
  useDeleteKey(canEdit && !!picked?.to, removeLine);

  if (err) return <div className="err">The diagram could not be laid out: {err}</div>;
  if (equipment.length === 0)
    return <div className="muted small dg-empty">No equipment is on this loop yet. Put equipment on it from the middle pane: Put on a loop…</div>;
  if (!laid) return <Loading />;
  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      colorMode="system"
      fitView
      fitViewOptions={{ padding: 0.08, maxZoom: 1, minZoom: 0.2 }}
      minZoom={0.1}
      maxZoom={1.75}
      nodesDraggable={canEdit}
      nodesConnectable={canEdit}
      elementsSelectable={canEdit}
      edgesFocusable={false}
      deleteKeyCode={null}
      selectionKeyCode="Shift"
      multiSelectionKeyCode={["Meta", "Control"]}
      connectionRadius={28}
      onNodesChange={onNodesChange}
      onNodeDragStart={dragStart}
      onNodeDragStop={(_, n, all) => dragStop(all?.length ? all : [n])}
      onSelectionDragStart={dragStart}
      onSelectionDragStop={(_, all) => dragStop(all)}
      onConnect={onConnect}
      isValidConnection={(c) => !!c.source && !!c.target && c.source !== c.target && byId.has(c.source) && byId.has(c.target)}
      onEdgeClick={(_, e) => setLine(e.id)}
      onPaneClick={() => {
        setLine(null);
        onDeselect();
      }}
      onNodeClick={(ev, n) => {
        setLine(null);
        if (ev.shiftKey || ev.metaKey || ev.ctrlKey) return; // gathering boxes to move together, not choosing one
        if (n.type === "eq") onSelect(n.id);
      }}
      proOptions={{ hideAttribution: false }}
    >
      <Background gap={24} />
      {laid.ring ? <Pipes sources={ringBoxes(laid.ring.sources)} loads={ringBoxes(laid.ring.loads)} colour={stroke} /> : null}
      {laid.ring && !laid.ring.sources.length ? (
        <Panel position="top-left" className="dg-tools">
          <span className="muted small">Nothing on this loop feeds anything else on it yet, so no source side is drawn: link the plant to what it feeds.</span>
        </Panel>
      ) : null}
      <Controls showInteractive={false} />
      {picked || (canEdit && arranged) || saveErr ? (
        <Panel position="top-right" className="dg-tools">
          {saveErr ? <span className="err">{saveErr}</span> : null}
          {picked ? (
            <span>
              <b>{picked.from.name}</b> feeds <b>{picked.to ? picked.to.name : `${picked.many} equipment`}</b>
              {canEdit && picked.to ? (
                <button
                  className="small"
                  data-tip="remove this feeds link; both equipment stay. The Delete key does the same"
                  onClick={removeLine}
                >
                  Remove link
                </button>
              ) : canEdit ? (
                <span className="muted small"> — many links drawn as one: remove them in the middle pane</span>
              ) : null}
            </span>
          ) : null}
          {canEdit && arranged && !picked ? (
            <button className="small" data-tip="forget where the boxes of this picture were put, and lay it out from the model again" onClick={resetPlaces}>
              Reset layout
            </button>
          ) : null}
        </Panel>
      ) : null}
    </ReactFlow>
  );
}
