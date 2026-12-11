import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { Cog, CornerDownRight, CornerLeftUp, Gauge, Repeat, Workflow, X } from "lucide-react";
import {
  api,
  setScreenContext,
  utc,
  type MechCollection,
  type MechEquipment,
  type MechPoint,
  type MechRef,
  type MechZone,
  type MechanicalResult,
  type Meter,
  type Node,
  type TrendPoint,
  type TrendResult,
} from "../api";
import { BuildingScope } from "../BuildingScope";
import { ClassIcon } from "../icons";
import { SplitPanes } from "../Split";
import { Empty, Loading } from "../States";
import { EquipmentRow, OffLoop, OwnerRow, PlaceRow, SpaceLeaf, TypeGroup, ZoneRow, type Pts } from "./Mechanical";

// Trends (0.22.0, docs/trends.md). A plain viewer: tick points on the left,
// see them over time on the right, as charts or as a table. It reads the
// analytics store and changes nothing. No saved views: the address carries
// the points and the range, so a bookmark is the saving there is.
//
// The left is the left of Mechanical (the same rows, the same options) with
// a tick box on each point, and a fourth list, Utilities, for the meters.

const MAX_POINTS = 24;
const SCOPE_KEY = "plenum.trends.scope";
const FIND_MAX = 200;
const SLOTS = 8; // hues; past them the same hues dashed, then dotted
const DASH = ["", "7 4", "2 4"];
const QUICK = [
  { key: "24h", label: "24 hours", hours: 24 },
  { key: "7d", label: "7 days", hours: 24 * 7 },
  { key: "30d", label: "30 days", hours: 24 * 30 },
  { key: "90d", label: "90 days", hours: 24 * 90 },
] as const;
const INTERVALS = [
  { key: "auto", label: "Auto" },
  { key: "60", label: "1 minute" },
  { key: "300", label: "5 minutes" },
  { key: "900", label: "15 minutes" },
  { key: "3600", label: "1 hour" },
  { key: "86400", label: "1 day" },
  { key: "samples", label: "Samples" },
];
const TABLE_ROWS = 2000;

type Ticked = { id: string; slot: number };
type Range = { quick: string } | { start: number; end: number };
type Tab = "loops" | "equipment" | "spaces" | "utilities";

const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });
const ref = (e: MechEquipment): MechRef => ({ id: e.id, name: e.name, curie: e.curie, kind: "equipment", label: e.label });
const title = (p: TrendPoint) => (p.owner ? `${p.owner}: ${p.name}` : p.name || p.id);
const num = (v: number | null) => {
  if (v === null) return "";
  const a = Math.abs(v);
  if (a >= 100000) return v.toLocaleString(undefined, { maximumFractionDigits: 0 });
  if (a >= 100) return v.toLocaleString(undefined, { maximumFractionDigits: 1 });
  return String(Number(v.toPrecision(4)));
};
const pad = (n: number) => String(n).padStart(2, "0");
// a time as the person looking reads it
const local = (t: number) => {
  const d = new Date(t);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
const forInput = (t: number) => local(t).replace(" ", "T");
const iso = (t: number) => new Date(t).toISOString().replace(/\.\d+Z$/, "Z");

function firstFree(have: Ticked[]): number {
  const used = new Set(have.map((t) => t.slot));
  let s = 0;
  while (used.has(s)) s++;
  return s;
}

// ---------------------------------------------------------------- picker

function Picker({ scope, ticked, onToggle }: { scope: string; ticked: Set<string>; onToggle: (p: MechPoint) => void }) {
  const [data, setData] = useState<MechanicalResult | null>(null);
  const [spaces, setSpaces] = useState<Node[]>([]);
  const [meters, setMeters] = useState<Meter[]>([]);
  const [meterPoints, setMeterPoints] = useState<MechPoint[]>([]);
  const [stored, setStored] = useState<Set<string> | null>(null);
  const [tab, setTab] = useState<Tab>("equipment");
  const [by, setBy] = useState<"feeds" | "zones" | "types">("feeds");
  const [find, setFind] = useState("");
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setErr(null);
    api
      .mechanical(scope || null)
      .then((r) => live && setData(r))
      .catch((e) => live && setErr((e as Error).message));
    api
      .tree(scope || undefined, 1, false)
      .then((r) => live && setSpaces(r.roots))
      .catch(() => live && setSpaces([]));
    api
      .utilities(scope || null)
      .then((r) => live && setMeters(r.meters))
      .catch(() => live && setMeters([]));
    api
      .trendPoints(scope || null)
      .then((r) => {
        if (!live) return;
        setMeterPoints(r.meter_points);
        setStored(new Set(r.stored));
      })
      .catch(() => live && setMeterPoints([]));
    return () => {
      live = false;
    };
  }, [scope]);

  const byId = useMemo(() => new Map((data?.equipment ?? []).map((e) => [e.id, e])), [data]);
  const collById = useMemo(() => new Map((data?.collections ?? []).map((c) => [c.id, c])), [data]);
  const zoneById = useMemo(() => new Map((data?.zones ?? []).map((z) => [z.id, z])), [data]);
  const zoneOfBox = useMemo(() => {
    const m = new Map<string, MechZone>();
    for (const z of data?.zones ?? []) for (const b of [...z.supply, ...z.exhaust]) m.set(b.id, z);
    return m;
  }, [data]);
  const zoneRooms = useMemo(() => new Map((data?.zones ?? []).map((z) => [z.id, z.rooms])), [data]);
  const pointsOf = useMemo(() => {
    const m = new Map<string, MechPoint[]>();
    for (const p of [...(data?.points ?? []), ...meterPoints]) m.set(p.owner, [...(m.get(p.owner) ?? []), p]);
    return m;
  }, [data, meterPoints]);
  const offLoop = useMemo(() => {
    const onLoop = (e: MechEquipment | undefined, seen = new Set<string>()): boolean =>
      !!e && !seen.has(e.id) && (e.loops.length > 0 || (!!e.part_of && onLoop(byId.get(e.part_of.id), seen.add(e.id))));
    return (data?.equipment ?? []).filter((e) => !onLoop(e));
  }, [data, byId]);

  const pts: Pts = {
    of: pointsOf,
    selected: null,
    onSelect: () => {},
    rooms: zoneRooms,
    tick: { on: ticked, stored, toggle: onToggle },
  };
  const none = () => {};
  const q = find.trim().toLowerCase();

  function boxRow(r: MechRef, depth: number, supplies: boolean | null) {
    return (
      <OwnerRow key={r.id} id={r.id} open0={supplies === null ? "tn" : "tz"} depth={depth} selected={false} pts={pts} onSelect={none}>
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

  function collRow(c: MechCollection, depth: number) {
    return (
      <OwnerRow id={c.id} open0="tc" depth={depth} selected={false} pts={pts} onSelect={none}>
        {c.is_loop ? (
          <Repeat className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        ) : (
          <Workflow className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
        )}
        <span>{c.name}</span>
        <span className="cls">{c.label}</span>
        {c.building && (scope ? c.building.id !== scope : true) ? <span className="cls">· {c.building.name}</span> : null}
      </OwnerRow>
    );
  }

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
    const ownRooms = (e: MechEquipment) =>
      [...e.feeds, ...e.fed_by].some((f) => f.kind === "location" && !zoneById.has(f.id));
    const unzoned = (data?.equipment ?? []).filter((e) => !zoneOfBox.has(e.id) && ownRooms(e) && (!q || e.name.toLowerCase().includes(q)));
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
              {[...f.zones]
                .sort((a, b) => natural(a.name, b.name))
                .map((z) => (
                  <ZoneRow key={(q ? "q" : "") + z.id} zone={z} open={!!q} selected={false} onSelect={none}>
                    {z.supply.map((r) => boxRow(r, 2, true))}
                    {z.exhaust.map((r) => boxRow(r, 2, false))}
                    {z.rooms.map((r) => (
                      <SpaceLeaf key={r.id} s={r} feeder={`${r.name} is in ${z.name}`} depth={2} path={"tz/" + z.id + "/" + r.id} selected={false} pts={pts} onSelect={none} />
                    ))}
                  </ZoneRow>
                ))}
            </div>
          ))}
        {unzoned.length ? (
          <div>
            <div className="tnode zone-floor">
              <span className="tw" />
              <span>Not on a zone</span>
              <span className="pill">{unzoned.length}</span>
            </div>
            {unzoned.slice(0, FIND_MAX).map((e) => boxRow(ref(e), 1, null))}
          </div>
        ) : null}
        {!shown.length && !unzoned.length ? (
          <div className="muted small" style={{ padding: 8 }}>
            {q ? "No zone, box or room named like that" : "No zones yet."}
          </div>
        ) : null}
      </>
    );
  }

  function typeList() {
    const groups = new Map<string, { label: string; all: MechEquipment[] }>();
    for (const e of data?.equipment ?? []) {
      if (!groups.has(e.curie)) groups.set(e.curie, { label: e.label, all: [] });
      groups.get(e.curie)!.all.push(e);
    }
    const shown = [...groups.entries()]
      .map(([curie, g]) => ({
        curie,
        label: g.label,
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
      <TypeGroup key={(q ? "q" : "") + g.curie} curie={"trends/" + g.curie} label={g.label} count={g.list.length} open={!!q}>
        {[...g.list]
          .sort((a, b) => natural(a.name, b.name))
          .map((e) => (
            <OwnerRow key={e.id} id={e.id} open0="tt" depth={1} selected={false} pts={pts} onSelect={none}>
              <ClassIcon curie={e.curie} />
              <span>{e.name}</span>
              {e.building && (scope ? e.building.id !== scope : true) ? <span className="cls">{e.building.name}</span> : null}
            </OwnerRow>
          ))}
      </TypeGroup>
    ));
  }

  // the Utilities list: each utility, then its meters by name
  function meterList() {
    const shown = meters.filter((m) => !q || m.name.toLowerCase().includes(q) || m.utility_label.toLowerCase().includes(q));
    if (!shown.length)
      return (
        <div className="muted small" style={{ padding: 8 }}>
          {q ? "No meter named like that" : "No meters yet."}
        </div>
      );
    const groups = new Map<string, Meter[]>();
    for (const m of shown) groups.set(m.utility_label || "Other", [...(groups.get(m.utility_label || "Other") ?? []), m]);
    return [...groups.entries()]
      .sort((a, b) => natural(a[0], b[0]))
      .map(([label, list]) => (
        <div key={label}>
          <div className="tnode zone-floor">
            <span className="tw" />
            <span>{label}</span>
            <span className="pill">{list.length}</span>
          </div>
          {[...list]
            .sort((a, b) => natural(a.name, b.name))
            .map((m) => (
              <OwnerRow key={m.id} id={m.id} open0="tm" depth={1} selected={false} pts={pts} onSelect={none}>
                <Gauge className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
                <span>{m.name}</span>
                <span className="cls">
                  {m.label}
                  {m.virtual ? " · virtual" : ""}
                </span>
                {m.building && (scope ? m.building.id !== scope : true) ? <span className="cls">· {m.building.name}</span> : null}
              </OwnerRow>
            ))}
        </div>
      ));
  }

  const roots = (data?.roots ?? []).filter((id) => byId.has(id));
  const found = q ? (data?.equipment ?? []).filter((e) => e.name.toLowerCase().includes(q)).map((e) => e.id) : null;
  const tabs: [Tab, string][] = [
    ["loops", "Systems and loops"],
    ["equipment", "Equipment"],
    ["spaces", "Spaces"],
    ["utilities", "Utilities"],
  ];
  return (
    <div className="panel tree trends-pick">
      <div className="ds-kinds mech-tabs">
        {tabs.map(([key, label]) => (
          <button key={key} className={"ds-kind" + (tab === key ? " active" : "")} onClick={() => setTab(key)}>
            {label}
          </button>
        ))}
      </div>
      {err ? <div className="err">{err}</div> : null}
      {!data && !err ? <Loading /> : null}
      {tab === "spaces" ? (
        spaces.map((s) => <PlaceRow key={s.id} node={s} depth={0} selected={null} onSelect={none} pts={pts} />)
      ) : tab === "utilities" ? (
        <>
          <input className="tree-find" type="search" placeholder="Find a meter" value={find} onChange={(e) => setFind(e.target.value)} />
          {meterList()}
        </>
      ) : tab === "equipment" ? (
        <>
          <div className="kinds by-switch" role="group" aria-label="list the equipment">
            {(["feeds", "zones", "types"] as const).map((v) => (
              <button key={v} className={"small" + (by === v ? " on" : "")} onClick={() => setBy(v)}>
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
          {by !== "feeds"
            ? null
            : (found ?? roots)
                .slice(0, FIND_MAX)
                .map((id) => (
                  <EquipmentRow key={(found ? "q" : "") + id} id={id} via="root" depth={0} path={[]} closed={!!found} byId={byId} scope={scope} selected={null} onSelect={none} onSelectSpace={none} pts={pts} />
                ))}
          {by === "feeds" && found && !found.length ? <div className="muted small">No equipment named like that</div> : null}
        </>
      ) : (
        <>
          {(data?.collections ?? [])
            .filter((c) => !c.part_of || !collById.has(c.part_of.id))
            .map((c) => (
              <div key={c.id}>
                {collRow(c, 0)}
                {c.loops.map((l) => (collById.has(l.id) ? <div key={l.id}>{collRow(collById.get(l.id)!, 1)}</div> : null))}
              </div>
            ))}
          {offLoop.length ? (
            <OffLoop count={offLoop.length}>{offLoop.slice(0, FIND_MAX).map((e) => boxRow(ref(e), 1, null))}</OffLoop>
          ) : null}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- charts

type Series = {
  p: TrendPoint;
  slot: number;
  t: number[]; // times, ms
  gap: number; // a longer step than this between two values is a gap in the line
};

function series(p: TrendPoint, slot: number, intervalS: number): Series {
  const t = p.values.map((v) => utc(v[0]).getTime());
  let gap = intervalS * 1000 * 2.5;
  if (!intervalS) {
    // every sample: a gap is several times the usual step between two samples
    const steps = t.slice(1).map((x, i) => x - t[i]).sort((a, b) => a - b);
    gap = steps.length ? Math.max(steps[Math.floor(steps.length / 2)] * 5, 1000) : Infinity;
  }
  return { p, slot, t, gap };
}

// the value at or just before `at`, when it is near enough to speak for it
function near(s: Series, at: number): number | null {
  let lo = 0,
    hi = s.t.length - 1,
    found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (s.t[mid] <= at) {
      found = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  if (found < 0 || at - s.t[found] > s.gap) return null;
  return found;
}

function niceStep(span: number, about: number): number {
  const raw = span / Math.max(about, 1);
  const pow = Math.pow(10, Math.floor(Math.log10(raw)));
  const m = raw / pow;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * pow;
}

const MIN = 60_000;
const TIME_STEPS = [1, 5, 15, 30, 60, 120, 180, 360, 720, 1440, 2880, 10080, 20160, 43200].map((m) => m * MIN);

// ticks on the time axis, at round times where the person looking is
function timeTicks(t0: number, t1: number, width: number): { at: number; label: string }[] {
  const want = Math.max(Math.floor(width / 110), 2);
  const step = TIME_STEPS.find((s) => (t1 - t0) / s <= want) ?? TIME_STEPS[TIME_STEPS.length - 1];
  const off = new Date(t0).getTimezoneOffset() * MIN;
  const out: { at: number; label: string }[] = [];
  for (let t = Math.ceil((t0 - off) / step) * step + off; t <= t1; t += step) {
    const d = new Date(t);
    const midnight = d.getHours() === 0 && d.getMinutes() === 0;
    const day = d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
    const time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    out.push({ at: t, label: step >= 1440 * MIN || midnight ? day : time });
  }
  return out;
}

function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const el = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(800);
  useEffect(() => {
    if (!el.current) return;
    const ro = new ResizeObserver((es) => setW(Math.max(Math.floor(es[0].contentRect.width), 320)));
    ro.observe(el.current);
    return () => ro.disconnect();
  }, []);
  return [el, w];
}

const L = 58,
  R = 14;

type Shared = {
  t0: number;
  t1: number;
  width: number;
  hover: number | null;
  setHover: (t: number | null) => void;
  onZoom: (a: number, b: number) => void;
};

// what every chart and strip shares: the time scale, the cursor, the drag to zoom
function usePlot(sh: Shared) {
  const { t0, t1, width } = sh;
  const x = useCallback((t: number) => L + ((t - t0) / Math.max(t1 - t0, 1)) * (width - L - R), [t0, t1, width]);
  const at = (ev: React.PointerEvent<SVGElement>) => {
    const box = ev.currentTarget.getBoundingClientRect();
    const px = Math.min(Math.max(ev.clientX - box.left, L), width - R);
    return t0 + ((px - L) / (width - L - R)) * (t1 - t0);
  };
  const [drag, setDrag] = useState<[number, number] | null>(null);
  const handlers = {
    onPointerMove: (ev: React.PointerEvent<SVGElement>) => {
      const t = at(ev);
      sh.setHover(t);
      if (drag) setDrag([drag[0], t]);
    },
    onPointerLeave: () => {
      sh.setHover(null);
      setDrag(null);
    },
    onPointerDown: (ev: React.PointerEvent<SVGElement>) => setDrag([at(ev), at(ev)]),
    onPointerUp: () => {
      if (drag && Math.abs(x(drag[1]) - x(drag[0])) > 6) sh.onZoom(Math.min(...drag), Math.max(...drag));
      setDrag(null);
    },
  };
  return { x, drag, handlers };
}

function Swatch({ slot }: { slot: number }) {
  return (
    <svg className="tr-swatch" width="22" height="10" aria-hidden="true">
      <line x1="1" x2="21" y1="5" y2="5" style={{ stroke: `var(--series-${(slot % SLOTS) + 1})` }} strokeDasharray={DASH[Math.floor(slot / SLOTS) % DASH.length]} />
    </svg>
  );
}

// One chart: the number points of one unit, on one value axis.
function Chart({ unit, list, sh, intervalS, ticks }: { unit: string; list: Series[]; sh: Shared; intervalS: number; ticks: { at: number; label: string }[] }) {
  const H = 230,
    T = 10,
    B = 24;
  const { x, drag, handlers } = usePlot(sh);
  let lo = Infinity,
    hi = -Infinity;
  for (const s of list)
    for (const v of s.p.values) {
      if (v[1] === null) continue;
      lo = Math.min(lo, v[2] ?? v[1]);
      hi = Math.max(hi, v[3] ?? v[1]);
    }
  const empty = lo === Infinity;
  if (empty) {
    lo = 0;
    hi = 1;
  }
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const step = niceStep(hi - lo, 4);
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil(hi / step) * step;
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const yTicks: number[] = [];
  for (let v = lo; v <= hi + step / 2; v += step) yTicks.push(Number(v.toPrecision(12)));
  const band = list.length <= 3 && intervalS > 0; // lowest to highest, while it can still be read
  return (
    <div className="tr-chart">
      <div className="tr-legend">
        <span className="tr-unit">{unit}</span>
        {list.map((s) => {
          const i = sh.hover === null ? null : near(s, sh.hover);
          const v = i === null ? null : s.p.values[i];
          return (
            <span key={s.p.id} className="tr-key" data-tip={`${s.p.building ? s.p.building + " · " : ""}${s.p.class_label}${s.p.virtual ? " · virtual point" : ""}`}>
              <Swatch slot={s.slot} />
              <span>{title(s.p)}</span>
              <b>{v ? (v[1] === null ? (v[4] ?? "–") : num(v[1])) : ""}</b>
            </span>
          );
        })}
      </div>
      <svg className="tr-plot" width={sh.width} height={H} role="img" aria-label={`${list.map((s) => title(s.p)).join(", ")} over time`} {...handlers}>
        {yTicks.map((v) => (
          <g key={v}>
            <line className="tr-grid" x1={L} x2={sh.width - R} y1={y(v)} y2={y(v)} />
            <text className="q-tick" x={L - 6} y={y(v) + 4} textAnchor="end">
              {num(v)}
            </text>
          </g>
        ))}
        {ticks.map((k) => (
          <g key={k.at}>
            <line className="tr-grid" x1={x(k.at)} x2={x(k.at)} y1={T} y2={H - B} />
            <text className="q-tick" x={x(k.at)} y={H - 7} textAnchor="middle">
              {k.label}
            </text>
          </g>
        ))}
        {list.flatMap((s) =>
          s.p.findings
            .filter((f) => !f.outcome)
            .map((f) => {
              const a = Math.max(utc(f.started_at).getTime(), sh.t0);
              const b = Math.min(f.ended_at ? utc(f.ended_at).getTime() : sh.t1, sh.t1);
              if (b < sh.t0 || a > sh.t1) return null;
              return (
                <rect key={f.id} className={"q-bad " + f.kind} x={x(a) - 1} width={Math.max(x(b) - x(a), 0) + 2} y={T} height={H - T - B}>
                  <title>{`${title(s.p)}: ${f.words}`}</title>
                </rect>
              );
            }),
        )}
        {list.map((s) => {
          const color = `var(--series-${(s.slot % SLOTS) + 1})`;
          const dash = DASH[Math.floor(s.slot / SLOTS) % DASH.length];
          let d = "",
            last = -Infinity,
            area = "";
          const runs: number[][] = [];
          s.p.values.forEach((v, i) => {
            if (v[1] === null) return;
            const start = s.t[i] - last > s.gap;
            d += (start ? "M" : "L") + x(s.t[i]).toFixed(1) + " " + y(v[1]).toFixed(1);
            if (start) runs.push([]);
            runs[runs.length - 1].push(i);
            last = s.t[i];
          });
          if (band)
            for (const run of runs) {
              if (run.length < 2) continue;
              area +=
                "M" +
                run.map((i) => x(s.t[i]).toFixed(1) + " " + y(s.p.values[i][3] ?? s.p.values[i][1]!).toFixed(1)).join("L") +
                "L" +
                [...run].reverse().map((i) => x(s.t[i]).toFixed(1) + " " + y(s.p.values[i][2] ?? s.p.values[i][1]!).toFixed(1)).join("L") +
                "Z";
            }
          const i = sh.hover === null ? null : near(s, sh.hover);
          const hv = i === null ? null : s.p.values[i][1];
          const w = Math.max(intervalS ? x(sh.t0 + intervalS * 1000) - x(sh.t0) : 0, 2);
          return (
            <g key={s.p.id}>
              {area ? <path d={area} style={{ fill: color }} className="tr-band" /> : null}
              <path d={d} className="tr-line" style={{ stroke: color }} strokeDasharray={dash} />
              {s.p.values.length < 80
                ? s.p.values.map((v, k) => (v[1] === null ? null : <circle key={k} cx={x(s.t[k])} cy={y(v[1])} r={2} style={{ fill: color }} />))
                : null}
              {s.p.values.map((v, k) =>
                v[4] ? (
                  <rect key={"m" + k} className={"q-fixed " + v[4]} x={x(s.t[k])} width={w} y={H - B - 4} height={4}>
                    <title>{`${title(s.p)}: ${v[4] === "estimated" ? "filled, these samples are estimated" : "excluded, these samples have no value"}`}</title>
                  </rect>
                ) : null,
              )}
              {i !== null && hv !== null ? <circle className="tr-dot" cx={x(s.t[i])} cy={y(hv)} r={4} style={{ fill: color }} /> : null}
            </g>
          );
        })}
        <line className="q-axis" x1={L} x2={sh.width - R} y1={H - B} y2={H - B} />
        {sh.hover !== null ? <line className="tr-cursor" x1={x(sh.hover)} x2={x(sh.hover)} y1={T} y2={H - B} /> : null}
        {drag ? <rect className="tr-zoom" x={Math.min(x(drag[0]), x(drag[1]))} width={Math.abs(x(drag[1]) - x(drag[0]))} y={T} height={H - T - B} /> : null}
        {empty ? (
          <text className="q-tick" x={(L + sh.width - R) / 2} y={H / 2} textAnchor="middle">
            No samples in this range
          </text>
        ) : null}
      </svg>
    </div>
  );
}

// On/off points: one strip each, filled while the point is on.
function Strips({ list, sh, intervalS, ticks }: { list: Series[]; sh: Shared; intervalS: number; ticks: { at: number; label: string }[] }) {
  const ROW = 22,
    T = 4,
    B = 24;
  const H = T + list.length * ROW + B;
  const { x, drag, handlers } = usePlot(sh);
  return (
    <div className="tr-chart">
      <div className="tr-legend">
        <span className="tr-unit">on / off</span>
        {list.map((s) => {
          const i = sh.hover === null ? null : near(s, sh.hover);
          const v = i === null ? null : s.p.values[i][1];
          return (
            <span key={s.p.id} className="tr-key">
              <Swatch slot={s.slot} />
              <span>{title(s.p)}</span>
              <b>{v === null ? "" : v >= 0.5 ? "on" : "off"}</b>
            </span>
          );
        })}
      </div>
      <svg className="tr-plot" width={sh.width} height={H} role="img" aria-label={`${list.map((s) => title(s.p)).join(", ")}: on and off over time`} {...handlers}>
        {ticks.map((k) => (
          <g key={k.at}>
            <line className="tr-grid" x1={x(k.at)} x2={x(k.at)} y1={T} y2={H - B} />
            <text className="q-tick" x={x(k.at)} y={H - 7} textAnchor="middle">
              {k.label}
            </text>
          </g>
        ))}
        {list.map((s, row) => {
          const top = T + row * ROW + 4;
          const color = `var(--series-${(s.slot % SLOTS) + 1})`;
          return (
            <g key={s.p.id}>
              <rect className="tr-strip-bg" x={L} width={sh.width - L - R} y={top} height={ROW - 8} rx={2} />
              {s.p.values.map((v, i) => {
                if (v[1] === null || v[1] < 0.5) return null;
                const until = intervalS ? s.t[i] + intervalS * 1000 : Math.min(s.t[i + 1] ?? sh.t1, s.t[i] + s.gap);
                return <rect key={i} x={x(s.t[i])} width={Math.max(x(Math.min(until, sh.t1)) - x(s.t[i]), 1)} y={top} height={ROW - 8} style={{ fill: color }} />;
              })}
              <text className="q-tick" x={L - 6} y={top + ROW - 12} textAnchor="end">
                {row + 1}
              </text>
            </g>
          );
        })}
        {sh.hover !== null ? <line className="tr-cursor" x1={x(sh.hover)} x2={x(sh.hover)} y1={T} y2={H - B} /> : null}
        {drag ? <rect className="tr-zoom" x={Math.min(x(drag[0]), x(drag[1]))} width={Math.abs(x(drag[1]) - x(drag[0]))} y={T} height={H - T - B} /> : null}
      </svg>
    </div>
  );
}

function Charts({ shown, slots, r, onZoom }: { shown: TrendPoint[]; slots: Map<string, number>; r: TrendResult; onZoom: (a: number, b: number) => void }) {
  const [el, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const t0 = utc(r.start).getTime(),
    t1 = utc(r.end).getTime();
  const all = useMemo(() => shown.map((p) => series(p, slots.get(p.id) ?? 0, r.interval_s)), [shown, slots, r.interval_s]);
  const groups = useMemo(() => {
    const m = new Map<string, Series[]>();
    for (const s of all) if (s.p.kind !== "bool") m.set(s.p.unit || "no unit", [...(m.get(s.p.unit || "no unit") ?? []), s]);
    return [...m.entries()];
  }, [all]);
  const strips = all.filter((s) => s.p.kind === "bool");
  const sh: Shared = { t0, t1, width, hover, setHover, onZoom };
  const ticks = useMemo(() => timeTicks(t0, t1, width - L - R), [t0, t1, width]);
  return (
    <div ref={el} className="tr-charts">
      <div className="tr-at muted small">{hover === null ? "Drag across a chart to zoom in" : local(hover)}</div>
      {groups.map(([unit, list]) => (
        <Chart key={unit} unit={unit} list={list} sh={sh} intervalS={r.interval_s} ticks={ticks} />
      ))}
      {strips.length ? <Strips list={strips} sh={sh} intervalS={r.interval_s} ticks={ticks} /> : null}
    </div>
  );
}

// ---------------------------------------------------------------- table

type Grid = { times: number[]; cells: Map<number, (TrendPoint["values"][number] | undefined)[]> };

function grid(shown: TrendPoint[]): Grid {
  const cells = new Map<number, (TrendPoint["values"][number] | undefined)[]>();
  shown.forEach((p, col) => {
    for (const v of p.values) {
      const t = utc(v[0]).getTime();
      let row = cells.get(t);
      if (!row) cells.set(t, (row = new Array(shown.length).fill(undefined)));
      row[col] = v;
    }
  });
  return { times: [...cells.keys()].sort((a, b) => a - b), cells };
}

const cell = (p: TrendPoint, v: TrendPoint["values"][number] | undefined) =>
  !v || v[1] === null ? "" : p.kind === "bool" ? (v[1] >= 0.5 ? "on" : "off") : num(v[1]);

function csv(shown: TrendPoint[], g: Grid): string {
  const esc = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
  const marked = shown.map((p) => p.values.some((v) => v[4]));
  const head = ["time", "time (UTC)"];
  shown.forEach((p, i) => {
    head.push(title(p) + (p.unit ? ` (${p.unit})` : ""));
    if (marked[i]) head.push(title(p) + " mark");
  });
  const lines = [head.map(esc).join(",")];
  for (const t of g.times) {
    const row = g.cells.get(t)!;
    const out = [local(t), iso(t)];
    shown.forEach((p, i) => {
      const v = row[i];
      out.push(!v || v[1] === null ? "" : p.kind === "bool" ? (v[1] >= 0.5 ? "1" : "0") : String(v[1]));
      if (marked[i]) out.push(v?.[4] ?? "");
    });
    lines.push(out.map(esc).join(","));
  }
  return lines.join("\r\n") + "\r\n";
}

function Table({ shown, g }: { shown: TrendPoint[]; g: Grid }) {
  if (!g.times.length) return <Empty>No samples of these points in the store for this range.</Empty>;
  return (
    <div className="tr-table-wrap">
      <table className="tr-table">
        <thead>
          <tr>
            <th>Time</th>
            {shown.map((p) => (
              <th key={p.id} data-tip={`${p.building ? p.building + " · " : ""}${p.class_label}`}>
                {title(p)}
                {p.unit ? <span className="muted"> {p.unit}</span> : null}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {g.times.slice(0, TABLE_ROWS).map((t) => {
            const row = g.cells.get(t)!;
            return (
              <tr key={t}>
                <td>{local(t)}</td>
                {shown.map((p, i) => (
                  <td key={p.id} className={row[i]?.[4] ?? undefined} data-tip={row[i]?.[4] === "estimated" ? "filled: estimated" : row[i]?.[4] === "excluded" ? "excluded: no value" : undefined}>
                    {row[i]?.[4] === "excluded" ? "excluded" : cell(p, row[i])}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      {g.times.length > TABLE_ROWS ? (
        <div className="muted small tr-more">
          The first {TABLE_ROWS.toLocaleString()} of {g.times.length.toLocaleString()} rows. Download CSV has them all.
        </div>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------- page

function readRange(params: URLSearchParams): Range {
  const a = Date.parse(params.get("start") ?? ""),
    b = Date.parse(params.get("end") ?? "");
  if (a && b && b > a) return { start: a, end: b };
  const quick = params.get("range");
  return { quick: QUICK.some((x) => x.key === quick) ? quick! : "24h" };
}

export default function Trends() {
  const [params, setParams] = useSearchParams();
  const [scope, setScope] = useState<string>(() => localStorage.getItem(SCOPE_KEY) ?? "");
  const [buildings, setBuildings] = useState<{ id: string; name: string; site: string }[]>([]);
  const [ticked, setTicked] = useState<Ticked[]>(() =>
    (params.get("points") ?? "")
      .split(",")
      .filter(Boolean)
      .slice(0, MAX_POINTS)
      .map((id, slot) => ({ id, slot })),
  );
  const [range, setRange] = useState<Range>(() => readRange(params));
  const [back, setBack] = useState<Range[]>([]); // the ranges zoomed in from, newest last
  const [interval, setIntervalKey] = useState(() => (INTERVALS.some((i) => i.key === params.get("interval")) ? params.get("interval")! : "auto"));
  const [view, setView] = useState<"charts" | "table">(() => (params.get("view") === "table" ? "table" : "charts"));
  const [again, setAgain] = useState(0);
  const [result, setResult] = useState<TrendResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    api
      .tree(undefined, 1, false)
      .then((r) => {
        const out: { id: string; name: string; site: string }[] = [];
        for (const site of r.roots) for (const b of site.children) if (b.kind === "location") out.push({ id: b.id, name: b.name, site: site.name });
        setBuildings(out);
        // a remembered building that is gone: every building
        setScope((s) => (s && !out.some((b) => b.id === s) ? "" : s));
      })
      .catch(() => {});
  }, []);
  useEffect(() => localStorage.setItem(SCOPE_KEY, scope), [scope]);

  // the address says what is shown, so it can be bookmarked or sent
  const ids = ticked.map((t) => t.id).join(",");
  useEffect(() => {
    const next = new URLSearchParams();
    if (ids) next.set("points", ids);
    if ("quick" in range) next.set("range", range.quick);
    else {
      next.set("start", iso(range.start));
      next.set("end", iso(range.end));
    }
    if (interval !== "auto") next.set("interval", interval);
    if (view === "table") next.set("view", "table");
    setParams(next, { replace: true });
  }, [ids, range, interval, view, setParams]);

  const span = useCallback((): [number, number] => {
    if ("start" in range) return [range.start, range.end];
    const end = Math.floor(Date.now() / MIN) * MIN;
    return [end - (QUICK.find((x) => x.key === range.quick)?.hours ?? 24) * 3600_000, end];
  }, [range]);

  useEffect(() => {
    if (!ids) {
      setResult(null);
      setErr(null);
      return;
    }
    let live = true;
    const [a, b] = span();
    setBusy(true);
    api
      .trend(ids.split(","), iso(a), iso(b), interval, Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC")
      .then((r) => {
        if (!live) return;
        setErr(r.problems.length ? r.problems.join(" ") : null);
        // a refused read (too many samples, say) leaves what was showing
        if (r.points.length && (!r.problems.length || !result)) setResult(r);
      })
      .catch((e) => live && setErr((e as Error).message))
      .finally(() => live && setBusy(false));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids, span, interval, again]);

  const toggle = (p: MechPoint) => {
    setNote(null);
    setTicked((have) => {
      if (have.some((t) => t.id === p.id)) return have.filter((t) => t.id !== p.id);
      if (have.length >= MAX_POINTS) {
        setNote(`At most ${MAX_POINTS} points in one view: untick one first.`);
        return have;
      }
      return [...have, { id: p.id, slot: firstFree(have) }];
    });
  };
  const on = useMemo(() => new Set(ticked.map((t) => t.id)), [ticked]);
  const slots = useMemo(() => new Map(ticked.map((t) => [t.id, t.slot])), [ticked]);
  // what came back, for the points still ticked, in the order they were ticked
  const points = useMemo(() => {
    const got = new Map((result?.points ?? []).map((p) => [p.id, p]));
    return ticked.map((t) => got.get(t.id)).filter((p): p is TrendPoint => !!p);
  }, [result, ticked]);
  const shown = useMemo(() => points.filter((p) => !p.problem), [points]);
  const g = useMemo(() => (view === "table" ? grid(shown) : null), [view, shown]);
  // why a ticked point has nothing to show, said on the page (0.31.1), not only on hover
  const why = useMemo(() => {
    const by = new Map<string, string[]>();
    for (const p of points) if (p.problem) by.set(p.problem, [...(by.get(p.problem) ?? []), title(p)]);
    return [...by].map(([problem, names]) => ({ problem, names }));
  }, [points]);

  const zoom = (a: number, b: number) => {
    if (b - a < 2 * MIN) return;
    setBack((s) => [...s, range]);
    setRange({ start: Math.floor(a / MIN) * MIN, end: Math.ceil(b / MIN) * MIN });
  };
  const pick = (r: Range) => {
    setBack([]);
    setRange(r);
  };
  const [from, to] = span();
  const download = () => {
    if (!g) return;
    const url = URL.createObjectURL(new Blob([csv(shown, g)], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `trends ${local(from).replace(":", "")} to ${local(to).replace(":", "")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  useEffect(() => {
    setScreenContext({
      workflow: "Trends",
      building: buildings.find((b) => b.id === scope)?.name,
      points_shown: points.map((p) => `${title(p)} (${p.id})`).join("; ") || undefined,
      range: `${iso(from)} to ${iso(to)}`,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, buildings, points, range]);

  const every = result ? (result.interval_s ? INTERVALS.find((i) => i.key === String(result.interval_s))?.label.toLowerCase() : "every sample") : "";
  let body: ReactNode;
  if (!ticked.length)
    body = (
      <Empty>
        Tick points on the left to see them here. Open an equipment, a space, a loop or a meter to get to its points. Points of several buildings can be
        shown together.
      </Empty>
    );
  else if (!result) body = busy ? <Loading /> : null;
  else if (!shown.length)
    body = (
      <Empty>
        None of the ticked points has anything to show.
        {why.map((w) => (
          <div key={w.problem} style={{ marginTop: 6 }}>
            <b>{w.names.join(", ")}</b>: {w.problem}.
          </div>
        ))}
        {why.some((w) => w.problem.includes("not published yet")) ? (
          <div style={{ marginTop: 6 }}>Start the building's point data on the Publish page: Trends shows what is published.</div>
        ) : null}
      </Empty>
    );
  else if (view === "table") body = <Table shown={shown} g={g!} />;
  else body = <Charts shown={shown} slots={slots} r={result} onZoom={zoom} />;

  return (
    <div className="page-fill">
      <BuildingScope title="Trends" value={scope} buildings={buildings} onChange={setScope}>
        <div className="seg" role="group" aria-label="view">
          {(["charts", "table"] as const).map((v) => (
            <button key={v} className={view === v ? "active" : ""} onClick={() => setView(v)}>
              {v === "charts" ? "Charts" : "Table"}
            </button>
          ))}
        </div>
      </BuildingScope>
      <SplitPanes id="trends" className="tree-layout trends-layout" sizes={[1, 2.4]}>
        <Picker scope={scope} ticked={on} onToggle={toggle} />
        <div className="panel trends-view">
          <div className="tr-bar">
            <div className="seg" role="group" aria-label="range">
              {QUICK.map((x) => (
                <button key={x.key} className={"quick" in range && range.quick === x.key ? "active" : ""} onClick={() => pick({ quick: x.key })}>
                  {x.label}
                </button>
              ))}
            </div>
            <span className="tr-range">
              <label>
                From
                <input
                  type="datetime-local"
                  value={forInput(from)}
                  onChange={(e) => {
                    const t = Date.parse(e.target.value);
                    if (t && t < to) pick({ start: t, end: to });
                  }}
                />
              </label>
              <label>
                To
                <input
                  type="datetime-local"
                  value={forInput(to)}
                  onChange={(e) => {
                    const t = Date.parse(e.target.value);
                    if (t && t > from) pick({ start: from, end: t });
                  }}
                />
              </label>
            </span>
            {back.length ? (
              <button
                data-tip="the range before the last zoom"
                onClick={() => {
                  setRange(back[back.length - 1]);
                  setBack(back.slice(0, -1));
                }}
              >
                Back
              </button>
            ) : null}
            <label data-tip="one value for each of these: its mean, with the lowest and highest drawn behind it. Samples is every sample as it was stored.">
              Interval
              <select value={interval} onChange={(e) => setIntervalKey(e.target.value)}>
                {INTERVALS.map((i) => (
                  <option key={i.key} value={i.key}>
                    {i.label}
                  </option>
                ))}
              </select>
            </label>
            <button disabled={busy || !ticked.length} data-tip="read the store again" onClick={() => setAgain(again + 1)}>
              Refresh
            </button>
            <button disabled={!ticked.length} data-tip="untick every point" onClick={() => setTicked([])}>
              Deselect points
            </button>
            {view === "table" ? (
              <button disabled={!g?.times.length} data-tip="what the table shows, every row, as a file" onClick={download}>
                Download CSV
              </button>
            ) : null}
            {busy ? <Loading inline /> : null}
          </div>
          {ticked.length ? (
            <div className="tr-chips">
              {ticked.map((t) => {
                const p = points.find((x) => x.id === t.id);
                return (
                  <span key={t.id} className={"tr-chip" + (p?.problem ? " none" : "")} data-tip={p?.problem ?? (p ? `${p.building ? p.building + " · " : ""}${p.samples.toLocaleString()} samples in this range` : undefined)}>
                    <Swatch slot={t.slot} />
                    {p ? title(p) : "…"}
                    {p?.unit ? <span className="muted"> {p.unit}</span> : null}
                    <button className="x" aria-label={`remove ${p ? title(p) : "point"}`} onClick={() => setTicked((have) => have.filter((x) => x.id !== t.id))}>
                      <X size={12} strokeWidth={2} />
                    </button>
                  </span>
                );
              })}
              {result && shown.length ? <span className="muted small">{every === "every sample" ? "every sample" : `one value every ${every}`}</span> : null}
            </div>
          ) : null}
          {note ? <div className="err">{note}</div> : null}
          {err ? <div className="err">{err}</div> : null}
          {shown.length
            ? why.map((w) => (
                <div key={w.problem} className="muted small">
                  Not shown: {w.names.join(", ")} ({w.problem}).
                </div>
              ))
            : null}
          <div className={"tr-body" + (busy ? " busy" : "")}>{body}</div>
        </div>
      </SplitPanes>
    </div>
  );
}
