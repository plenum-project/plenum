import { useEffect, useState } from "react";
import { CHANGED, api, syncApi, type Connection, type LearnedPoint, type SyncSource } from "../api";
import { ClassIcon } from "../icons";
import { Loading } from "../States";
import SyncTree from "../SyncTree";

// The Devices pane (decisions 2026-11-06, 2026-11-10): open a device, see
// what it exposes, drag points onto an equipment (Mechanical) or onto
// a space (Spatial: a point that measures the space itself). Click
// points to pick several, then drag any one of them: one controller often
// carries the points of more than one equipment. A controller itself is not
// dragged. Nothing here writes; the drop does, after the points are named. The
// "Data source" dropdown narrows the list to one kind (BACnet, Distech REST…).
// The points picked are told to the page (onPicked), so its Bind button can
// do what a drop does (0.45.3).
// A sync source is one entry, not one per site: it opens as its own tree
// (SyncTree; decision 2026-12-10).

const KIND_LABELS: Record<string, string> = {
  bacnet: "BACnet",
  modbus: "Modbus",
  "distech-rest": "Distech REST",
  sync: "Sync sources",
  mqtt: "MQTT",
  haystack: "Haystack",
};

export type DragPayload = { type: "point"; ids: string[]; connection: string };

export const DRAG_MIME = "application/x-plenum-drag";

export function readDrag(e: React.DragEvent): DragPayload | null {
  const raw = e.dataTransfer.getData(DRAG_MIME);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as DragPayload;
  } catch {
    return null;
  }
}

function startDrag(e: React.DragEvent, payload: DragPayload) {
  e.dataTransfer.setData(DRAG_MIME, JSON.stringify(payload));
  e.dataTransfer.effectAllowed = "link";
}

export default function ConnectionsPane({
  onClose,
  title,
  onPicked,
}: {
  onClose?: () => void;
  title?: React.ReactNode; // in place of the "Devices" heading
  onPicked?: (ids: string[]) => void; // the points picked, none bound yet
}) {
  const [conns, setConns] = useState<Connection[]>([]);
  const [sources, setSources] = useState<SyncSource[]>([]);
  const [filter, setFilter] = useState("");
  const [kind, setKind] = useState(() => localStorage.getItem("draft.panekind") ?? "");
  const [openId, setOpenId] = useState<string | null>(null);
  const [points, setPoints] = useState<LearnedPoint[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());

  const load = () => {
    // a sync source's sites are its tree, not devices of their own
    api.connections().then((r) => setConns(r.connections.filter((c) => c.kind !== "sync"))).catch((e) => setErr(e.message));
    syncApi.sources().then((r) => setSources(r.sources)).catch(() => setSources([]));
  };
  useEffect(() => {
    load();
    // after a bind (or any change) nothing stays picked: a sync source's
    // points are not read again here, so what was bound would stay picked
    const again = () => {
      load();
      setPicked(new Set());
    };
    window.addEventListener(CHANGED, again);
    return () => window.removeEventListener(CHANGED, again);
  }, []);
  useEffect(() => {
    setPicked(new Set());
    setPoints(null);
  }, [openId]);
  useEffect(() => onPicked?.([...picked]), [picked, onPicked]);
  // nothing is picked once the pane is gone
  useEffect(() => () => onPicked?.([]), [onPicked]);
  useEffect(() => {
    if (!openId || openId.startsWith("sync:")) return;
    api.learnedPoints(openId).then((r) => {
        setPoints(r.points);
        // what was just bound is no longer picked
        setPicked((s) => new Set(r.points.filter((p) => s.has(p.id) && !p.bound_to).map((p) => p.id)));
      })
      .catch(() => setPoints([]));
  }, [openId, conns]);

  const kinds = [...new Set([...conns.map((c) => c.kind), ...sources.map((s) => (s.via === "sender" ? "sync" : s.via))])].sort();
  const useKind = kinds.includes(kind) ? kind : ""; // a kind with no devices left shows all
  const f = filter.trim().toLowerCase();
  const shown = conns.filter(
    (c) =>
      (!useKind || c.kind === useKind) &&
      (!f || c.label.toLowerCase().includes(f) || (c.group ?? "").toLowerCase().includes(f) || c.address.includes(f)),
  );

  const shownSources = sources.filter((s) => (!useKind || useKind === (s.via === "sender" ? "sync" : s.via)) && (!f || s.label.toLowerCase().includes(f) || s.code.includes(f)));

  return (
    <div className="panel conn-pane">
      <div className="row" style={{ justifyContent: "space-between" }}>
        {title ?? <b>Devices</b>}
        <span className="row" style={{ gap: 6 }}>
          <select
            className="small"
            value={useKind}
            title="show the devices of one data source"
            onChange={(e) => {
              setKind(e.target.value);
              localStorage.setItem("draft.panekind", e.target.value);
            }}
          >
            <option value="">Data source: all</option>
            {kinds.map((k) => (
              <option key={k} value={k}>
                {KIND_LABELS[k] ?? k}
              </option>
            ))}
          </select>
          {onClose ? (
            <button onClick={onClose} title="hide the pane">
              ×
            </button>
          ) : null}
        </span>
      </div>
      {err ? <div className="err">{err}</div> : null}
      <input
        placeholder="find a device"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        style={{ width: "100%", marginTop: 6 }}
      />
      {conns.length === 0 && sources.length === 0 ? (
        <p className="muted small">
          No devices yet. Add them in the Data sources workflow.
        </p>
      ) : null}
      <div className="conn-list">
        {shownSources.map((s) => (
          <SyncTree
            key={s.code}
            source={s}
            open={openId === `sync:${s.code}`}
            onToggle={() => setOpenId(openId === `sync:${s.code}` ? null : `sync:${s.code}`)}
            picked={picked}
            setPicked={setPicked}
            drag={(e, ids) => startDrag(e, { type: "point", ids, connection: s.label })}
          />
        ))}
        {shown.map((c) => (
          <div key={c.id}>
            <div
              className={"tnode" + (openId === c.id ? " sel" : "")}
              onClick={() => setOpenId(openId === c.id ? null : c.id)}
              title={`${c.address}${c.device_instance != null ? ` #${c.device_instance}` : ""}`}
            >
              <ClassIcon curie="connection" kind="connection" />
              <span>{c.label}</span>
              <span className="cls">
                {c.group ?? ""}
                {c.learned_at ? ` · ${c.bound_points}/${c.learned_points}` : " · not learned"}
              </span>
              {c.equipment_id ? <span className="pill ok">placed</span> : null}
            </div>
            {openId === c.id ? (
              <div className="conn-points">
                {points === null ? (
                  <Loading inline />
                ) : points.length === 0 ? (
                  <span className="muted small">
                    Nothing learned. Learn it in the Data sources workflow.
                  </span>
                ) : (
                  points
                    .filter((p) => !p.missing)
                    .map((p) => (
                      <div
                        key={p.id}
                        className={"tnode pt" + (p.bound_to ? " bound" : "") + (picked.has(p.id) ? " sel" : "")}
                        draggable={!p.bound_to}
                        onClick={() => {
                          if (p.bound_to) return;
                          const s = new Set(picked);
                          if (!s.delete(p.id)) s.add(p.id);
                          setPicked(s);
                        }}
                        onDragStart={(e) =>
                          startDrag(e, {
                            type: "point",
                            ids: picked.has(p.id) ? points.filter((x) => picked.has(x.id)).map((x) => x.id) : [p.id],
                            connection: c.label,
                          })
                        }
                        title={
                          p.bound_to
                            ? "already in the model"
                            : "drag onto an equipment or a space; click to pick several"
                        }
                      >
                        <ClassIcon curie="brick:Point" kind="point" />
                        <span>{p.name}</span>
                        {p.object ? (
                          <span className="pill obj" title={`the object on the device: ${p.external_id}`}>
                            {p.object}
                          </span>
                        ) : null}
                        <span className="cls">
                          {p.kind ?? ""}
                          {p.unit ? ` ${p.unit}` : ""}
                          {p.writable ? " rw" : ""}
                        </span>
                        {p.bound_to ? <span className="pill ok">in the model</span> : null}
                      </div>
                    ))
                )}
              </div>
            ) : null}
          </div>
        ))}
      </div>
      {picked.size > 1 ? (
        <div className="muted small" style={{ marginTop: 6 }}>
          {picked.size} picked{" "}
          <button className="small" onClick={() => setPicked(new Set())}>
            Clear
          </button>
        </div>
      ) : null}
    </div>
  );
}
