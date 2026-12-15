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
  label,
  narrow,
  picked,
  setPicked,
  drag,
}: {
  code: string;
  site: string;
  eq: SyncEquip;
  label?: string; // what it is called where its own name is already the line above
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
      .tree(code, { site, equip: eq.name, place: eq.path ?? [], find: narrow.find, unbound: narrow.unbound })
      .then((r) => {
        if (!live) return;
        setPoints(r.points);
        setMore(r.truncated);
      })
      .catch(() => live && setPoints([]));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, code, site, eq.name, (eq.path ?? []).join("\u0000"), narrow.find, narrow.unbound, narrow.tick]);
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
        <span>{label ?? (eq.name || "No equipment")}</span>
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

// A source that says where its groups are (0.34.2: a site, its buildings,
// their floors; or the folders a controller keeps its devices in) opens level
// by level. A folder is only a name the groups under it share: it is built
// here from each group's path, and holds no points of its own.
type Folder = { name: string; site: SyncSite | null; kids: Map<string, Folder> };

function folders(sites: SyncSite[]): Folder {
  const root: Folder = { name: "", site: null, kids: new Map() };
  for (const s of sites) {
    let at = root;
    for (const part of s.path?.length ? s.path : [s.name]) {
      let next = at.kids.get(part);
      if (!next) at.kids.set(part, (next = { name: part, site: null, kids: new Map() }));
      at = next;
    }
    // two groups at one place: the second sits beside the first under its own name
    if (at.site) root.kids.set(`${s.id}`, { name: s.name, site: s, kids: new Map() });
    else at.site = s;
  }
  // a folder with nothing but one folder in it is shown as one line: A / B
  const squeeze = (f: Folder): Folder => {
    let g = f;
    while (!g.site && g.kids.size === 1) {
      const only = [...g.kids.values()][0];
      g = { name: g.name ? `${g.name} / ${only.name}` : only.name, site: only.site, kids: only.kids };
      if (!f.name) break; // the root itself is never a line
    }
    return { ...g, kids: new Map([...g.kids].map(([k, v]) => [k, squeeze(v)])) };
  };
  return { ...root, kids: new Map([...root.kids].map(([k, v]) => [k, squeeze(v)])) };
}

function total(f: Folder): { points: number; bound: number } {
  const t = { points: f.site?.points ?? 0, bound: f.site?.bound ?? 0 };
  for (const k of f.kids.values()) {
    const x = total(k);
    t.points += x.points;
    t.bound += x.bound;
  }
  return t;
}

// Inside a site (0.40.1): a source that says where each equipment is (a
// floor, a room, the equipment it is part of) is shown that way. A place is
// only a name the equipment under it share, built here from each one's path.
type Place = { name: string; equips: SyncEquip[]; kids: Map<string, Place> };

function places(equips: SyncEquip[]): Place {
  const root: Place = { name: "", equips: [], kids: new Map() };
  for (const eq of equips) {
    let at = root;
    for (const part of eq.path ?? []) {
      let next = at.kids.get(part);
      if (!next) at.kids.set(part, (next = { name: part, equips: [], kids: new Map() }));
      at = next;
    }
    at.equips.push(eq);
  }
  return root;
}

function placeTotal(p: Place): { points: number; bound: number } {
  const t = { points: 0, bound: 0 };
  for (const e of p.equips) {
    t.points += e.points;
    t.bound += e.bound;
  }
  for (const k of p.kids.values()) {
    const x = placeTotal(k);
    t.points += x.points;
    t.bound += x.bound;
  }
  return t;
}

function PlaceBody({ place, site, ...rest }: NodeProps & { place: Place; site: string }) {
  // an equipment that others are part of is one line: it opens to its own
  // points and to its parts
  const own = (name: string) => place.equips.find((e) => e.name === name);
  return (
    <>
      {[...place.kids.values()]
        .sort((x, y) => x.name.localeCompare(y.name, undefined, { numeric: true }))
        .map((k) => (
        <PlaceNode key={"p:" + k.name} place={k} own={own(k.name)} site={site} {...rest} />
      ))}
      {place.equips
        .filter((eq) => !place.kids.has(eq.name))
        .map((eq) => (
          <EquipNode key={"e:" + eq.name} site={site} eq={eq} {...rest} />
        ))}
    </>
  );
}

function PlaceNode({ place, own, site, ...rest }: NodeProps & { place: Place; own?: SyncEquip; site: string }) {
  // while someone is finding, what matches is shown open
  const [open, setOpen] = useState(false);
  const shown = open || !!rest.narrow.find;
  const t = placeTotal(place);
  return (
    <div>
      <div className="tnode" onClick={() => setOpen(!shown)} title="as the source arranges it: open to see what is in it">
        <span className="twist">{shown ? "▾" : "▸"}</span>
        <ClassIcon curie={own ? "brick:Equipment" : "brick:Location"} kind={own ? "equipment" : "location"} />
        <span>{place.name}</span>
        <Count bound={t.bound + (own?.bound ?? 0)} points={t.points + (own?.points ?? 0)} />
      </div>
      {shown ? (
        <div className="conn-points">
          {own ? <EquipNode site={site} eq={own} label="Its own points" {...rest} /> : null}
          <PlaceBody place={place} site={site} {...rest} />
        </div>
      ) : null}
    </div>
  );
}

type NodeProps = {
  code: string;
  narrow: Narrow;
  picked: Set<string>;
  setPicked: (s: Set<string>) => void;
  drag: Drag;
};

function FolderNode({ folder, ...rest }: NodeProps & { folder: Folder }) {
  const [open, setOpen] = useState(false);
  if (folder.site && folder.kids.size === 0) return <SiteNode site={folder.site} name={folder.name} {...rest} />;
  const t = total(folder);
  return (
    <div>
      <div className="tnode" onClick={() => setOpen(!open)} title="open to see what is in it">
        <span className="twist">{open ? "▾" : "▸"}</span>
        <ClassIcon curie="brick:Location" kind="location" />
        <span>{folder.name}</span>
        <Count bound={t.bound} points={t.points} />
      </div>
      {open ? (
        <div className="conn-points">
          {folder.site ? <SiteNode site={folder.site} name="Directly here" {...rest} /> : null}
          {[...folder.kids.entries()].map(([k, f]) => (
            <FolderNode key={k} folder={f} {...rest} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

function SiteNode({
  code,
  site,
  name,
  narrow,
  picked,
  setPicked,
  drag,
}: {
  code: string;
  site: SyncSite;
  name?: string; // its last level, when it is shown inside its folders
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
        <span title={site.name}>{name ?? site.name}</span>
        <Count bound={site.bound} points={site.points} />
        {site.enabled ? null : <span className="pill">off</span>}
      </div>
      {open ? (
        <div className="conn-points">
          {equips === null ? (
            <Loading inline />
          ) : (
            <PlaceBody place={places(equips)} site={site.id} code={code} narrow={narrow} picked={picked} setPicked={setPicked} drag={drag} />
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
            [...folders(sites.filter((s) => s.points)).kids.entries()].map(([k, f]) => (
              <FolderNode key={k} folder={f} code={source.code} narrow={narrow} picked={picked} setPicked={setPicked} drag={drag} />
            ))
          )}
        </div>
      ) : null}
    </div>
  );
}
