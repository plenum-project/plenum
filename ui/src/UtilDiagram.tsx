import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Background, Controls, Handle, MarkerType, Panel, Position, ReactFlow, type Connection, type Edge, type Node, type NodeChange, type NodeProps, type ReactFlowInstance } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import ELK, { type ElkNode } from "elkjs/lib/elk.bundled.js";
import { api, type MechRef, type Meter, type UtilitiesResult } from "./api";
import { fitWidth, textWidth, useDeleteKey, type Places, type Undoable } from "./diagram";
import { ClassIcon } from "./icons";
import { Loading } from "./States";

// Utilities on the editable canvas (0.11.0, decisions 2026-11-10).
//
// - a meter is a box. A solid arrow is `hasSubMeter`: from a meter to a meter
//   under it — one main meter splitting into two is two arrows.
// - what a meter measures (a building, a space, an equipment, a loop or
//   system, a custom item) is a rounded box, drawn once however many meters
//   measure it; a dashed arrow is `meters`.
// - with no utility chosen everything is drawn and every line is grey; with
//   one chosen, only that utility's meters, in its colour. As in Mechanical.
// - laid out from the model; a box that is moved stays (saved per picture).
// - editable, for whoever may change the model: drag from the dot under a
//   meter to another meter to put it under, or to a measured box to say the
//   meter measures it; click a line, then Remove link or the Delete key.
//
// 0.11.8, from the first person to build a campus's meters on it:
// - a box is as wide as its text: nothing is cut off
// - several boxes move together: Shift-drag a rectangle round them, or
//   Ctrl-click each (⌘-click on a Mac), then drag one
// - a click on the background clears the selection
// - Delete or Backspace removes the selected line; on a selected measured
//   box it removes every link to it (the thing itself stays in the model)
// - a new meter is put in the middle of what is on screen, not where the
//   layout would have put it
// - moves and links are undone by the page (Ctrl+Z)
//
// Nothing here is arithmetic: a split says how meters are wired, not how a
// reading is shared out.

const elk = new ELK();
const W = 196;
const H = 56;
const TW = 168; // a measured thing
const TH = 40;

// the utilities Plenum has a colour for, by the Brick class that says which
const COLOURS: Record<string, string> = {
  Electrical_Meter: "var(--util-electrical)",
  Gas_Meter: "var(--util-gas)",
  Water_Meter: "var(--util-water)",
  Chilled_Water_Meter: "var(--flow-chilled-water)",
  Hot_Water_Meter: "var(--flow-hot-water)",
  Thermal_Power_Meter: "var(--util-thermal)",
};
export const utilityColour = (key: string) => COLOURS[key] ?? "var(--accent)";

type MeterData = { m: Meter; selected: boolean; canLink: boolean; multi: boolean };
type ThingData = { t: MechRef; canLink: boolean; selected: boolean; multi: boolean };

// what a meter's box says under its name, and how wide the box must be for both lines
const meterLine = (m: Meter) => m.label + (m.meter_id ? ` · ${m.meter_id}` : "");
const meterMeta = (m: Meter) => [m.virtual ? "virtual" : "", m.points ? `${m.points} pt${m.points === 1 ? "" : "s"}` : ""].filter(Boolean);
const meterWidth = (m: Meter) => {
  const meta = meterMeta(m);
  const metaW = meta.reduce((w, t) => w + textWidth(t, 11) + 7, meta.length ? 8 : 0);
  return fitWidth([textWidth(m.name, 13.5, true) + metaW + 8, textWidth(meterLine(m), 11.5)], 26, W);
};
const thingWidth = (t: MechRef) => fitWidth([textWidth(t.name, 12.5)], 52, TW);

function MeterBox({ data }: NodeProps<Node<MeterData, "meter">>) {
  const { m } = data;
  return (
    <div className={"dg-node" + (data.selected ? " sel" : "") + (data.multi ? " multi" : "") + (m.virtual ? " virtual" : "")} data-tip={m.curie}>
      <Handle type="target" position={Position.Top} isConnectable={data.canLink} className={data.canLink ? "live" : ""} />
      <div className="dg-head">
        <b>{m.name}</b>
        <span className="dg-meta">
          {m.virtual ? <span data-tip="calculated from other meters, not read from a device">virtual</span> : null}
          {m.points ? (
            <span data-tip="points on it">
              {m.points} pt{m.points === 1 ? "" : "s"}
            </span>
          ) : null}
        </span>
      </div>
      <div className="cls">
        {m.label}
        {m.meter_id ? <span data-tip="meter ID"> · {m.meter_id}</span> : null}
      </div>
      <Handle type="source" position={Position.Bottom} isConnectable={data.canLink} className={data.canLink ? "live" : ""} />
    </div>
  );
}

function ThingBox({ data }: NodeProps<Node<ThingData, "thing">>) {
  const { t } = data;
  return (
    <div className={"dg-thing" + (data.selected ? " sel" : "") + (data.multi ? " multi" : "")} data-tip={t.label || t.curie}>
      <Handle type="target" position={Position.Top} isConnectable={data.canLink} className={data.canLink ? "live" : ""} />
      <ClassIcon curie={t.curie} kind={t.kind === "equipment" ? "equipment" : undefined} />
      <span>{t.name}</span>
    </div>
  );
}

const nodeTypes = { meter: MeterBox, thing: ThingBox };

type Laid = { id: string; x: number; y: number; w: number; h: number };
type Line = { id: string; from: string; to: string; kind: "hasSubMeter" | "meters" };

export default function UtilDiagram({
  data,
  utility,
  selected,
  onSelect,
  onDeselect,
  view,
  canEdit,
  onLink,
  onUnlink,
  onUnlinkAll,
  onMoved,
  placeNew,
  onPlaced,
}: {
  data: UtilitiesResult;
  utility: string | null; // draw only this utility, in its colour; null draws everything, in grey
  selected: string | null; // a meter, or a measured box
  onSelect: (id: string, what: "meter" | "thing") => void;
  onDeselect: () => void; // the background was clicked
  view: string;
  canEdit: boolean;
  onLink: (meter: string, predicate: "hasSubMeter" | "meters", object: string) => void;
  onUnlink: (meter: string, predicate: "hasSubMeter" | "meters", object: string) => void;
  onUnlinkAll: (thing: MechRef, meters: Meter[]) => void; // a measured box was deleted from the picture
  onMoved: (u: Undoable) => void; // boxes were moved: how to put them back
  placeNew: string | null; // a meter just made: put it where the person is looking
  onPlaced: () => void;
}) {
  const meters = useMemo(() => (utility === null ? data.meters : data.meters.filter((m) => m.utility === utility)), [data, utility]);
  const byId = useMemo(() => new Map(meters.map((m) => [m.id, m])), [meters]);
  const things = useMemo(() => {
    const out = new Map<string, MechRef>();
    for (const m of meters) for (const t of m.meters) out.set(t.id, t);
    return out;
  }, [meters]);
  const lines = useMemo<Line[]>(() => {
    const out: Line[] = [];
    for (const m of meters) {
      for (const s of m.submeters) if (byId.has(s.id)) out.push({ id: `${m.id}>${s.id}`, from: m.id, to: s.id, kind: "hasSubMeter" });
      for (const t of m.meters) out.push({ id: `${m.id}~${t.id}`, from: m.id, to: t.id, kind: "meters" });
    }
    return out;
  }, [meters, byId]);

  const [laid, setLaid] = useState<Laid[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // every box with the width its text needs: the layout is worked out again when one changes
  const sizes = useMemo(() => {
    const out = new Map<string, [number, number]>();
    for (const m of meters) out.set(m.id, [meterWidth(m), H]);
    for (const [id, t] of things) out.set(id, [thingWidth(t), TH]);
    return out;
  }, [meters, things]);
  const shape = useMemo(() => JSON.stringify([[...sizes], lines.map((l) => l.id)]), [sizes, lines]);
  useEffect(() => {
    let live = true;
    const graph: ElkNode = {
      id: "root",
      children: [...sizes].map(([id, [width, height]]) => ({ id, width, height })),
      edges: lines.map((l) => ({ id: l.id, sources: [l.from], targets: [l.to] })),
      layoutOptions: {
        "elk.algorithm": "layered",
        "elk.direction": "DOWN",
        "elk.layered.spacing.nodeNodeBetweenLayers": "52",
        "elk.spacing.nodeNode": "24",
        "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
      },
    };
    elk
      .layout(graph)
      .then((g) => {
        if (!live) return;
        setLaid((g.children ?? []).map((c) => ({ id: c.id, x: c.x ?? 0, y: c.y ?? 0, w: c.width ?? W, h: c.height ?? H })));
        setErr(null);
      })
      .catch((e) => live && setErr((e as Error).message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape]);

  // where boxes were put: saved for this picture, plus the move in hand
  const [placed, setPlaced] = useState<Record<string, [number, number]>>({});
  const [arranged, setArranged] = useState(false);
  const [loaded, setLoaded] = useState(false); // the saved places are in: safe to save over them
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [line, setLine] = useState<string | null>(null);
  const [thing, setThing] = useState<string | null>(null); // the selected measured box
  const [armed, setArmed] = useState<string | null>(null); // Delete was pressed on a box several meters measure
  const [multi, setMulti] = useState<Set<string>>(new Set()); // the boxes that move together
  const [rf, setRf] = useState<ReactFlowInstance | null>(null);
  const wrap = useRef<HTMLDivElement | null>(null);
  const before = useRef<Places | null>(null); // where everything was when a drag began
  useEffect(() => {
    let live = true;
    api
      .diagramPositions(view)
      .then((r) => {
        if (!live) return;
        setPlaced(r.positions);
        setArranged(Object.keys(r.positions).length > 0);
        setLoaded(true);
      })
      .catch(() => live && setLoaded(true));
    return () => {
      live = false;
    };
  }, [view]);
  const onNodesChange = useCallback((changes: NodeChange[]) => {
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
  }, []);
  const savePlaces = (next: Record<string, [number, number]>) => {
    const all: Record<string, [number, number]> = {};
    for (const n of laid ?? []) all[n.id] = next[n.id] ?? [n.x, n.y];
    setSaveErr(null);
    return api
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
    if (!moved.length) return;
    const next = { ...placed };
    for (const n of moved) next[n.id] = [n.position.x, n.position.y];
    const was = before.current;
    before.current = null;
    void savePlaces(next);
    if (!was) return;
    const name = moved.length === 1 ? (byId.get(moved[0].id)?.name ?? things.get(moved[0].id)?.name ?? "a box") : `${moved.length} boxes`;
    onMoved({ what: `moving ${name}`, undo: () => restorePlaces(was) });
  };

  // a meter just made is put in the middle of what is on screen
  useEffect(() => {
    if (!placeNew || !laid || !rf || !loaded || !wrap.current) return;
    const n = laid.find((x) => x.id === placeNew);
    if (!n) return;
    const r = wrap.current.getBoundingClientRect();
    const p = rf.screenToFlowPosition({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
    void savePlaces({ ...placed, [placeNew]: [Math.round(p.x - n.w / 2), Math.round(p.y - n.h / 2)] });
    onPlaced();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [placeNew, laid, rf, loaded]);

  const nodes = useMemo<Node[]>(() => {
    const out: Node[] = [];
    const many = multi.size > 1;
    for (const n of laid ?? []) {
      const at = placed[n.id] ?? [n.x, n.y];
      const base = { id: n.id, position: { x: at[0], y: at[1] }, width: n.w, height: n.h, draggable: canEdit, connectable: canEdit, selectable: canEdit, selected: multi.has(n.id) };
      const m = byId.get(n.id);
      const t = things.get(n.id);
      if (m) out.push({ ...base, type: "meter", data: { m, selected: selected === m.id, canLink: canEdit, multi: many && multi.has(n.id) } });
      else if (t) out.push({ ...base, type: "thing", data: { t, canLink: canEdit, selected: thing === n.id || selected === n.id, multi: many && multi.has(n.id) } });
    }
    return out;
  }, [laid, placed, byId, things, selected, canEdit, multi, thing]);
  const stroke = utility === null ? "var(--muted)" : utilityColour(utility);
  const edges = useMemo<Edge[]>(
    () =>
      lines.map((l) => {
        const on = line === l.id;
        const c = on ? "var(--accent)" : stroke;
        return {
          id: l.id,
          source: l.from,
          target: l.to,
          type: "smoothstep",
          selectable: false, // a line is picked by Plenum's own click, not the canvas's
          style: { stroke: c, strokeWidth: on ? 3 : utility === null ? 1.4 : 2, ...(l.kind === "meters" ? { strokeDasharray: "5 5" } : {}) },
          markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color: c },
          interactionWidth: 18,
        };
      }),
    [lines, line, stroke, utility],
  );
  const picked = useMemo(() => {
    const l = lines.find((x) => x.id === line);
    const from = l ? byId.get(l.from) : undefined;
    const to = l ? (byId.get(l.to)?.name ?? things.get(l.to)?.name) : undefined;
    return l && from && to ? { l, from: from.name, to } : null;
  }, [line, lines, byId, things]);
  // the selected measured box, with the meters drawn here that measure it
  const pickedThing = useMemo(() => {
    const t = thing ? things.get(thing) : undefined;
    return t ? { t, by: meters.filter((m) => m.meters.some((x) => x.id === t.id)) } : null;
  }, [thing, things, meters]);
  const onConnect = (c: Connection) => {
    if (!c.source || !c.target || c.source === c.target) return;
    const from = byId.get(c.source);
    if (!from) return;
    if (byId.has(c.target)) {
      if (!from.submeters.some((s) => s.id === c.target)) onLink(c.source, "hasSubMeter", c.target);
    } else if (things.has(c.target)) {
      if (!from.meters.some((t) => t.id === c.target)) onLink(c.source, "meters", c.target);
    }
  };
  const removeLine = () => {
    if (!picked) return;
    onUnlink(picked.l.from, picked.l.kind, picked.l.to);
    setLine(null);
  };
  // every link to the box goes; with several meters, the first press asks
  const removeThing = (sure: boolean) => {
    if (!pickedThing) return;
    if (pickedThing.by.length > 1 && !sure && armed !== pickedThing.t.id) return setArmed(pickedThing.t.id);
    onUnlinkAll(pickedThing.t, pickedThing.by);
    setThing(null);
    setArmed(null);
  };
  useDeleteKey(canEdit && (!!picked || !!pickedThing), () => (picked ? removeLine() : removeThing(false)));

  if (err) return <div className="err">The diagram could not be laid out: {err}</div>;
  if (meters.length === 0) return <div className="empty">{utility === null ? "No meters yet. Add the first one with Add meter." : "No meters of this utility."}</div>;
  if (!laid) return <Loading />;
  return (
    <div ref={wrap} className="dg-wrap">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        colorMode="system"
        fitView
        fitViewOptions={{ padding: 0.1, maxZoom: 1, minZoom: 0.4 }}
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
        onInit={setRf}
        onNodesChange={onNodesChange}
        onNodeDragStart={dragStart}
        onNodeDragStop={(_, n, all) => dragStop(all?.length ? all : [n])}
        onSelectionDragStart={dragStart}
        onSelectionDragStop={(_, all) => dragStop(all)}
        onConnect={onConnect}
        isValidConnection={(c) => !!c.source && !!c.target && c.source !== c.target && byId.has(c.source) && (byId.has(c.target) || things.has(c.target))}
        onEdgeClick={(_, e) => {
          setLine(e.id);
          setThing(null);
          setArmed(null);
        }}
        onPaneClick={() => {
          setLine(null);
          setThing(null);
          setArmed(null);
          onDeselect();
        }}
        onNodeClick={(e, n) => {
          setLine(null);
          setArmed(null);
          if (e.shiftKey || e.metaKey || e.ctrlKey) return; // gathering boxes to move together, not choosing one
          if (n.type === "meter") {
            setThing(null);
            onSelect(n.id, "meter");
          } else {
            setThing((cur) => (cur === n.id ? null : n.id));
            onSelect(n.id, "thing");
          }
        }}
      >
        <Background gap={24} />
        <Controls showInteractive={false} />
        <Panel position="top-right" className="dg-tools">
          {saveErr ? <span className="err">{saveErr}</span> : null}
          {picked ? (
            <span>
              <b>{picked.to}</b> {picked.l.kind === "hasSubMeter" ? "is under" : "is measured by"} <b>{picked.from}</b>
              {canEdit ? (
                <button className="small" data-tip="remove this link; both stay. The Delete key does the same" onClick={removeLine}>
                  Remove link
                </button>
              ) : null}
            </span>
          ) : pickedThing ? (
            <span>
              <b>{pickedThing.t.name}</b> is measured by {pickedThing.by.map((m) => m.name).join(", ")}
              {canEdit ? (
                <button
                  className={"small" + (armed === pickedThing.t.id ? " danger" : "")}
                  data-tip="take it off this picture: every link drawn to it is removed. It stays in the model. The Delete key does the same"
                  onClick={() => removeThing(armed === pickedThing.t.id || pickedThing.by.length === 1)}
                >
                  {armed === pickedThing.t.id ? `Remove all ${pickedThing.by.length} links` : "Remove from diagram"}
                </button>
              ) : null}
            </span>
          ) : (
            <span className="dg-key">
              <span>
                <i className="solid" /> submeter
              </span>
              <span>
                <i className="dashed" /> measures
              </span>
            </span>
          )}
          {canEdit && arranged && !picked && !pickedThing ? (
            <button className="small" data-tip="forget where the boxes of this picture were put, and lay it out from the model again" onClick={resetPlaces}>
              Reset layout
            </button>
          ) : null}
        </Panel>
      </ReactFlow>
    </div>
  );
}
