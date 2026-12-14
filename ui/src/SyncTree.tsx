import { useEffect, useState } from "react";
import { CHANGED, syncApi, type LearnedPoint, type SyncEquip, type SyncSite, type SyncSource } from "./api";
import { ClassIcon } from "./icons";
import { Loading } from "./States";

// A sync source in the Devices pane (0.30.1, decision 2026-12-10): one entry
// for the whole source, which opens as the source's own tree: its sites, a
// site's equipment, an equipment's points, each point Bound or Unbound. Each
// level is read when it is opened, so a source with many thousands of points
// costs nothing until someone looks. Points are picked and dragged as a
// device's points are; an opened equipment is dragged with all of its
// unbound points.

type Drag = (e: React.DragEvent, ids: string[]) => void;
type Narrow = { find: string; unbound: boolean; tick: number };

function Count({ bound, points }: { bound: number; points: number }) {
  return (
    <span className="cls" title={`${bound} bound of ${points} points`}>
      {bound}/{points}
    </span>
  );
}

function EquipNode({
  code,
  site,
  eq,
  narrow,
  picked,
  setPicked,
  drag,
}: {
  code: string;
  site: string;
  eq: SyncEquip;
  narrow: Narrow;
  picked: Set<string>;
  setPicked: (s: Set<string>) => void;
  drag: Drag;
}) {
  const [open, setOpen] = useState(false);
  const [points, setPoints] = useState<LearnedPoint[] | null>(null);
  const [more, setMore] = useState(false);
  useEffect(() => {
    if (!open) return;
    let live = true;
    syncApi
      .tree(code, { site, equip: eq.name, find: narrow.find, unbound: narrow.unbound })
      .then((r) => {
        if (!live) return;
        setPoints(r.points);
        setMore(r.truncated);
      })
      .catch(() => live && setPoints([]));
    return () => {
      live = false;
    };
  }, [open, code, site, eq.name, narrow.find, narrow.unbound, narrow.tick]);
  const free = (points ?? []).filter((p) => !p.bound_to);
  return (
    <div>
      <div
        className="tnode"
        draggable={open && free.length > 0}
        onDragStart={(e) => drag(e, free.map((p) => p.id))}
        onClick={() => setOpen(!open)}
        title={open && free.length ? "drag to bind all of its unbound points" : "open to see its points"}
      >
        <span className="twist">{open ? "▾" : "▸"}</span>
        <ClassIcon curie="brick:Equipment" kind="equipment" />
        <span>{eq.name || "No equipment"}</span>
        <Count bound={eq.bound} points={eq.points} />
      </div>
      {open ? (
        <div className="conn-points">
          {points === null ? (
            <Loading inline />
          ) : (
            points.map((p) => (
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
                onDragStart={(e) => {
                  e.stopPropagation();
                  drag(e, picked.has(p.id) ? [...picked] : [p.id]);
                }}
                title={p.bound_to ? "already in the model" : "drag onto an equipment or a space; click to pick several"}
              >
                <ClassIcon curie="brick:Point" kind="point" />
                <span className="nm" title={p.name}>
                  {p.name}
                </span>
                <span className="cls">
                  {p.kind ?? ""}
                  {p.unit ? ` ${p.unit}` : ""}
                </span>
                <span className={"pill" + (p.bound_to ? " ok" : "")}>{p.bound_to ? "Bound" : "Unbound"}</span>
              </div>
            ))
          )}
          {more ? <div className="muted small">More than this list shows. Narrow it with the find box.</div> : null}
        </div>
      ) : null}
    </div>
  );
}

function SiteNode({
  code,
  site,
  narrow,
  picked,
  setPicked,
  drag,
}: {
  code: string;
  site: SyncSite;
  narrow: Narrow;
  picked: Set<string>;
  setPicked: (s: Set<string>) => void;
  drag: Drag;
}) {
  const [open, setOpen] = useState(false);
  const [equips, setEquips] = useState<SyncEquip[] | null>(null);
  useEffect(() => {
    if (!open) return;
    let live = true;
    syncApi
      .tree(code, { site: site.id, find: narrow.find, unbound: narrow.unbound })
      .then((r) => live && setEquips(r.equips))
      .catch(() => live && setEquips([]));
    return () => {
      live = false;
    };
  }, [open, code, site.id, narrow.find, narrow.unbound, narrow.tick]);
  return (
    <div>
      <div className="tnode" onClick={() => setOpen(!open)} title={site.enabled ? "" : "switched off: nothing is asked for from this site"}>
        <span className="twist">{open ? "▾" : "▸"}</span>
        <ClassIcon curie="brick:Site" kind="location" />
        <span>{site.name}</span>
        <Count bound={site.bound} points={site.points} />
        {site.enabled ? null : <span className="pill">off</span>}
      </div>
      {open ? (
        <div className="conn-points">
          {equips === null ? (
            <Loading inline />
          ) : (
            equips.map((eq) => (
              <EquipNode key={eq.name} code={code} site={site.id} eq={eq} narrow={narrow} picked={picked} setPicked={setPicked} drag={drag} />
            ))
          )}
        </div>
      ) : null}
    </div>
  );
}

export default function SyncTree({
  source,
  open,
  onToggle,
  picked,
  setPicked,
  drag,
}: {
  source: SyncSource;
  open: boolean;
  onToggle: () => void;
  picked: Set<string>;
  setPicked: (s: Set<string>) => void;
  drag: Drag;
}) {
  const [sites, setSites] = useState<SyncSite[] | null>(null);
  const [text, setText] = useState("");
  const [find, setFind] = useState("");
  const [unbound, setUnbound] = useState(false);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const t = setTimeout(() => setFind(text.trim()), 250);
    return () => clearTimeout(t);
  }, [text]);
  useEffect(() => {
    // what was picked may just have been bound
    const bump = () => {
      setTick((n) => n + 1);
      setPicked(new Set());
    };
    window.addEventListener(CHANGED, bump);
    return () => window.removeEventListener(CHANGED, bump);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!open) return;
    let live = true;
    syncApi
      .tree(source.code, { find, unbound })
      .then((r) => live && setSites(r.sites))
      .catch(() => live && setSites([]));
    return () => {
      live = false;
    };
  }, [open, source.code, find, unbound, tick]);
  const narrow = { find, unbound, tick };
  return (
    <div>
      <div className={"tnode" + (open ? " sel" : "")} onClick={onToggle} title={source.via === "mqtt" ? "an MQTT source: Plenum listens to its broker" : source.via === "haystack" ? "a Haystack source: Plenum reads the stored history of its bound points" : "a sync source: it holds its own samples and sends them"}>
        <ClassIcon curie="connection" kind="connection" />
        <span>{source.label}</span>
        <span className="cls">
          {source.via === "sender" ? "sync" : source.via} · {source.bound_points}/{source.points}
        </span>
      </div>
      {open ? (
        <div className="conn-points">
          <div className="row" style={{ gap: 6, margin: "4px 0" }}>
            <input placeholder="find a point or equipment" value={text} onChange={(e) => setText(e.target.value)} style={{ flex: 1, minWidth: 0 }} />
            <label className="small" title="leave out the points already in the model">
              <input type="checkbox" checked={unbound} onChange={(e) => setUnbound(e.target.checked)} /> unbound
            </label>
          </div>
          {sites === null ? (
            <Loading inline />
          ) : !sites.some((s) => s.points) ? (
            <span className="muted small">{find || unbound ? "Nothing matches." : source.via === "mqtt" ? "Nothing heard from its broker yet." : source.via === "haystack" ? "No point list yet: press Learn under Data sources, Haystack." : "The source has sent no point list yet."}</span>
          ) : (
            sites.filter((s) => s.points).map((s) => (
              <SiteNode key={s.id} code={source.code} site={s} narrow={narrow} picked={picked} setPicked={setPicked} drag={drag} />
            ))
          )}
        </div>
      ) : null}
    </div>
  );
}
