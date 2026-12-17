import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { can, useMe } from "../auth";
import { publishApi, type AreaState, type PointsState, type PublishArea, type PublishBuilding, type PublishChangedResult, type PublishResult, type PublishStatus, type StartAllResult } from "../api";
import { Loading } from "../States";
import { ImportHistory } from "../ImportHistory";
import { BuildingCode } from "../BuildingCode";

// Publish (0.14.0; docs/publish.md): what readers of the analytics store
// see. A person publishes, one building's area at a time, after a look at
// what would be written and a second "are you sure". The explanation is in
// Help, not on the screen.
//
// 0.18.7: laid out again for a portfolio. With 80 buildings on it the page
// was one flat table, a "not published" pill on every area nobody had built,
// every added-together meter total written out in a paragraph, and a history
// that only grew. Now: one line saying whether anything needs publishing,
// buildings grouped by site and folded away when they need nothing, a dash
// where there is nothing to publish, and the history folded until asked for.
//
// 0.18.8: the totals that add several meters are off this page. They are a
// review of the utility model, and Utilities is where they show and are
// fixed; here one building's are said in its Utilities confirmation.
//
// 0.19.0: a fifth column, Point data. It is a switch, not a publish: Start
// streaming publishes the building's points and from then on its samples are
// copied to the store with nobody pressing anything. A point bound or
// changed afterwards waits: the column reads changed until a person
// publishes it.
//
// 0.29.0: Import history, in the Point data cell of a building whose points
// are published: past samples from the system that held them, sent to a
// landing table in the store and copied into point data a month at a time.

const TABLE_WORDS: Record<string, [string, string]> = {
  building: ["building", "buildings"],
  room: ["room", "rooms"],
  equipment: ["equipment", "equipment"],
  zone: ["HVAC zone", "HVAC zones"],
  room_zone: ["room in a zone", "rooms in zones"],
  loop: ["loop or system", "loops and systems"],
  loop_member: ["equipment on a loop", "equipment on loops"],
  meter: ["meter", "meters"],
  meter_measures: ["thing a meter measures", "things meters measure"],
  entity: ["thing in the full record", "things in the full record"],
  relationship: ["link", "links"],
  attribute: ["extra fact", "extra facts"],
  lookup: ["name or code to look up", "names and codes to look up"],
  wiki: ["wiki page", "wiki pages"],
  point: ["point", "points"],
  class: ["type", "types"],
};

const ORDER = Object.keys(TABLE_WORDS);

function when(s: AreaState) {
  if (!s.published_at) return "";
  return `${new Date(s.published_at).toLocaleString()}${s.published_by ? ` by ${s.published_by}` : ""}`;
}

// the day, for a cell; the full time is in its tip
function day(s: AreaState) {
  if (!s.published_at) return "";
  const d = new Date(s.published_at).toLocaleDateString(undefined, { month: "numeric", day: "numeric" });
  return `${d}${s.published_by ? ` by ${s.published_by}` : ""}`;
}

const needs = (s: AreaState) => s.status === "changed" || (s.status === "never" && s.count > 0);
// point data that was never started needs nothing: starting it is a decision, not a backlog
const pointsNeed = (s: PointsState) => s.status === "changed";
const AREA_WORDS: Record<string, string> = { points: "point data" };

// "Building, Utility: Meter A + Meter B" (a building's name may hold commas)
type Added = { building: string; utility: string; meters: string[] };
function addedParts(line: string): Added {
  const at = line.indexOf(": ");
  const headPart = at < 0 ? line : line.slice(0, at);
  const cut = headPart.lastIndexOf(", ");
  return {
    building: cut < 0 ? headPart : headPart.slice(0, cut),
    utility: cut < 0 ? "" : headPart.slice(cut + 2),
    meters: at < 0 ? [] : line.slice(at + 2).split(" + "),
  };
}

function StatePill({ s }: { s: AreaState }) {
  // built and never published wants a person as much as a change does (0.17.7)
  if (s.status === "never" && s.count)
    return (
      <span className="pill advisory" data-tip="built in Plenum and never published: readers do not have it yet">
        needs publishing
      </span>
    );
  if (s.status === "never") return <span className="pill">not published</span>;
  if (s.status === "changed")
    return (
      <span className="pill advisory" data-tip="the model has changed since this was published; readers still see the earlier publish">
        changed since last publish
      </span>
    );
  return <span className="pill ok">up to date</span>;
}

type Ask = { area: PublishArea; building: PublishBuilding | null };
type AskStream = { building: PublishBuilding; on: boolean };

// `holds` says in full what an area's count is of; `short` is the word a row has room for
const AREAS: { key: "spatial" | "mechanical" | "utilities" | "wiki"; label: string; holds: string; short: [string, string] }[] = [
  { key: "spatial", label: "Spatial", holds: "floors and rooms", short: ["floor or room", "floors and rooms"] },
  { key: "mechanical", label: "Mechanical", holds: "equipment, zones and loops", short: ["item", "items"] },
  { key: "utilities", label: "Utilities", holds: "meters and metered equipment", short: ["meter", "meters"] },
  // the building's wiki page (0.15.0), written on the Wiki screen
  { key: "wiki", label: "Wiki", holds: "page", short: ["page", "pages"] },
];

// `added`: this building's totals that are several meters added together
// (utilities only). The whole list is on the Utilities page, where it is fixed.
function Confirm({ ask, added, onClose, onDone }: { ask: Ask; added: Added[]; onClose: () => void; onDone: (r: PublishResult) => void }) {
  const [dry, setDry] = useState<PublishResult | null>(null);
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const what = ask.building ? `${ask.building.name}, ${AREA_WORDS[ask.area] ?? ask.area}` : "every building's record";
  useEffect(() => {
    publishApi
      .publish(ask.area, ask.building?.id ?? null, false)
      .then((r) => (r.problems.length ? setErr(r.problems.join("; ")) : setDry(r)))
      .catch((e) => setErr(e.message));
  }, [ask]);
  async function go() {
    setBusy(true);
    setErr(null);
    try {
      const r = await publishApi.publish(ask.area, ask.building?.id ?? null, true);
      if (r.committed) onDone(r);
      else setErr(r.problems.join("; ") || "nothing was published");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="modal-back" onClick={busy ? undefined : onClose}>
      <div className="modal" style={{ width: "min(560px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>Publish {what}?</h2>
        {dry ? (
          <>
            <p>
              {dry.withdrawn
                ? "The page was taken down in Plenum. Publishing removes it from the analytics store."
                : dry.changed
                  ? "This will be written to the analytics store:"
                  : "Nothing has changed since the last publish. Publishing again writes the same:"}
            </p>
            <ul>
              {Object.entries(dry.rows)
                .sort(([a], [b]) => ORDER.indexOf(a) - ORDER.indexOf(b))
                .map(([t, n]) => (
                <li key={t}>
                  {n.toLocaleString()} {(TABLE_WORDS[t] ?? [t, t])[n === 1 ? 0 : 1]}
                </li>
              ))}
            </ul>
            {dry.record ? <p className="muted">The building's own record (its name, address, gross area and other names) goes with it.</p> : null}
            {ask.area === "points" ? (
              <p className="muted">
                A point that is new here starts sending its samples, the ones Plenum already holds first. A point whose unit, kind or
                binding changed sends from now on under the new setup. A point that is gone keeps its row and its samples, marked removed.
              </p>
            ) : null}
            {added.length ? (
              <div className="note">
                {added.length === 1 ? "One total here adds" : `${added.length} totals here add`} several meters together. That is right for
                separate services; if two of them measure the same thing the total reads double. Change it in Utilities.
                <ul>
                  {added.map((t) => (
                    <li key={t.utility}>
                      <b>{t.utility}</b>: {t.meters.join(" + ")}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {sure ? (
              <p>
                <b>Are you sure?</b> This replaces what readers see for {what} as soon as it finishes.
              </p>
            ) : null}
          </>
        ) : err ? null : (
          <p className="muted">Working out what would be published…</p>
        )}
        {err ? <div className="err">{err}</div> : null}
        <div className="row" style={{ marginTop: 14 }}>
          {dry && !sure ? (
            <button className="primary" onClick={() => setSure(true)}>
              Publish
            </button>
          ) : null}
          {dry && sure ? (
            <button className="primary" disabled={busy} onClick={() => void go()}>
              {busy ? "Publishing…" : "Yes, publish"}
            </button>
          ) : null}
          <button disabled={busy} onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

// Point data's switch (0.19.0). Starting shows what would be published and
// asks twice, like a publish: from then on samples flow on their own.
// Stopping asks once: nothing leaves the store.
function ConfirmStream({ ask, onClose, onDone }: { ask: AskStream; onClose: () => void; onDone: (r: PublishResult) => void }) {
  const [dry, setDry] = useState<PublishResult | null>(null);
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const b = ask.building;
  useEffect(() => {
    publishApi
      .stream(b.id, ask.on, false)
      .then((r) => (r.problems.length ? setErr(r.problems.join("; ")) : setDry(r)))
      .catch((e) => setErr(e.message));
  }, [ask, b.id]);
  async function go() {
    setBusy(true);
    setErr(null);
    try {
      const r = await publishApi.stream(b.id, ask.on, true);
      if (r.committed) onDone(r);
      else setErr(r.problems.join("; ") || "nothing was changed");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const points = dry?.rows?.point ?? 0;
  return (
    <div className="modal-back" onClick={busy ? undefined : onClose}>
      <div className="modal" style={{ width: "min(560px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>{ask.on ? `Start streaming ${b.name}'s point data?` : `Stop streaming ${b.name}'s point data?`}</h2>
        {dry && ask.on ? (
          <>
            <p>
              {points.toLocaleString()} {points === 1 ? "point" : "points"} will be published to the analytics store, as they are in Plenum now.
              From then on their samples are sent every few minutes, with nobody publishing.
            </p>
            <ul>
              <li>The samples Plenum already holds for these points are sent first.</li>
              <li>A point bound or changed after this waits: the column reads changed until someone publishes it.</li>
              <li>Stop streaming stops the sending. What is in the store stays.</li>
            </ul>
            {sure ? (
              <p>
                <b>Are you sure?</b> Readers see {b.name}'s points and their samples as soon as it starts.
              </p>
            ) : null}
          </>
        ) : dry ? (
          <p>Samples stop being sent. What is in the analytics store stays, and Plenum keeps what arrives. Start streaming goes on from where it stopped.</p>
        ) : err ? null : (
          <p className="muted">Working out what would be published…</p>
        )}
        {err ? <div className="err">{err}</div> : null}
        <div className="row" style={{ marginTop: 14 }}>
          {dry && ask.on && !sure ? (
            <button className="primary" onClick={() => setSure(true)}>
              Start streaming
            </button>
          ) : null}
          {dry && ask.on && sure ? (
            <button className="primary" disabled={busy} onClick={() => void go()}>
              {busy ? "Starting…" : "Yes, start streaming"}
            </button>
          ) : null}
          {dry && !ask.on ? (
            <button className="primary" disabled={busy} onClick={() => void go()}>
              {busy ? "Stopping…" : "Stop streaming"}
            </button>
          ) : null}
          <button disabled={busy} onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

// Everything that needs a publish, in one step (0.17.7): every area changed
// since it was published, and every area built and never published. The
// list says which go out for the first time.
function ConfirmChanged({ onClose, onDone }: { onClose: () => void; onDone: (r: PublishChangedResult) => void }) {
  const [dry, setDry] = useState<PublishChangedResult | null>(null);
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    publishApi
      .changed(false)
      .then((r) => (r.problems.length ? setErr(r.problems.join("; ")) : setDry(r)))
      .catch((e) => setErr(e.message));
  }, []);
  async function go() {
    setBusy(true);
    setErr(null);
    try {
      const r = await publishApi.changed(true);
      if (r.committed) onDone(r);
      else setErr(r.problems.join("; ") || "nothing was published");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="modal-back" onClick={busy ? undefined : onClose}>
      <div className="modal" style={{ width: "min(560px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>Publish everything that needs it?</h2>
        {dry ? (
          <>
            <p>
              {dry.areas.length
                ? "Each of these will be published. Check the ones going out for the first time:"
                : "Nothing needs publishing."}
            </p>
            <ul style={{ maxHeight: 260, overflow: "auto" }}>
              {dry.areas.map((a) => (
                <li key={a.building + a.area}>
                  {a.building} <BuildingCode code={a.code} />, {AREA_WORDS[a.area] ?? a.area}
                  {a.first ? <span className="pill advisory" style={{ marginLeft: 8 }}>first time</span> : null}
                </li>
              ))}
            </ul>
            {sure ? (
              <p>
                <b>Are you sure?</b> This replaces what readers see for all {dry.areas.length.toLocaleString()} as soon as it finishes.
              </p>
            ) : null}
          </>
        ) : err ? null : (
          <p className="muted">Working out what has changed…</p>
        )}
        {err ? <div className="err">{err}</div> : null}
        <div className="row" style={{ marginTop: 14 }}>
          {dry && dry.areas.length && !sure ? (
            <button className="primary" onClick={() => setSure(true)}>
              Publish
            </button>
          ) : null}
          {dry && sure ? (
            <button className="primary" disabled={busy} onClick={() => void go()}>
              {busy ? "Publishing…" : "Yes, publish all"}
            </button>
          ) : null}
          <button disabled={busy} onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

// Start streaming all (0.42.1): every building with bound points that is not
// streaming, in one step. Lists them (and the ones left out, with why) and
// asks twice, as a single start does.
function ConfirmStreamAll({ onClose, onDone }: { onClose: () => void; onDone: (r: StartAllResult) => void }) {
  const [dry, setDry] = useState<StartAllResult | null>(null);
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    publishApi
      .streamAll(false)
      .then((r) => (r.problems.length ? setErr(r.problems.join("; ")) : setDry(r)))
      .catch((e) => setErr(e.message));
  }, []);
  async function go() {
    setBusy(true);
    setErr(null);
    try {
      const r = await publishApi.streamAll(true);
      if (r.committed) onDone(r);
      else setErr(r.problems.join("; ") || "nothing was started");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const total = (dry?.buildings ?? []).reduce((n, b) => n + b.points, 0);
  return (
    <div className="modal-back" onClick={busy ? undefined : onClose}>
      <div className="modal" style={{ width: "min(560px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>Start streaming every building that can?</h2>
        {dry ? (
          <>
            <p>
              {dry.buildings.length
                ? `${dry.buildings.length.toLocaleString()} ${dry.buildings.length === 1 ? "building" : "buildings"}, ${total.toLocaleString()} points. Each building's points are published as they are now, then their samples are sent every few minutes, with nobody publishing.`
                : "No building is waiting to start."}
            </p>
            {dry.buildings.length ? (
              <ul style={{ maxHeight: 220, overflow: "auto" }}>
                {dry.buildings.map((b) => (
                  <li key={b.building + (b.code ?? "")}>
                    {b.building} <BuildingCode code={b.code} />, {b.points.toLocaleString()} points
                    {b.again ? <span className="pill" style={{ marginLeft: 8 }} data-tip="it streamed before and was stopped: it goes on from where it stopped">again</span> : null}
                  </li>
                ))}
              </ul>
            ) : null}
            {dry.skipped.length ? (
              <>
                <p className="muted small">Left out until their areas are published (Publish all first):</p>
                <ul className="muted small" style={{ maxHeight: 120, overflow: "auto" }}>
                  {dry.skipped.map((b) => (
                    <li key={b.building + (b.code ?? "")}>
                      {b.building}: {b.why}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
            {sure ? (
              <p>
                <b>Are you sure?</b> Readers see these buildings' points and their samples as soon as each one starts.
              </p>
            ) : null}
          </>
        ) : err ? null : (
          <p className="muted">Working out what would start…</p>
        )}
        {err ? <div className="err">{err}</div> : null}
        <div className="row" style={{ marginTop: 14 }}>
          {dry && dry.buildings.length && !sure ? (
            <button className="primary" onClick={() => setSure(true)}>
              Start streaming
            </button>
          ) : null}
          {dry && sure ? (
            <button className="primary" disabled={busy} onClick={() => void go()}>
              {busy ? "Starting…" : "Yes, start streaming all"}
            </button>
          ) : null}
          <button disabled={busy} onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

export default function Publish() {
  const me = useMe();
  const canPublish = can(me, "operator");
  const [st, setSt] = useState<PublishStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [askChanged, setAskChanged] = useState(false);
  const [askStreamAll, setAskStreamAll] = useState(false);
  const [askStream, setAskStream] = useState<AskStream | null>(null);
  const [askHistory, setAskHistory] = useState<PublishBuilding | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const [hidden, setHidden] = useState(false);
  // "needs": only what wants a publish. null until the person chooses: then
  // it follows the page (needs, while anything does)
  const [show, setShow] = useState<"needs" | "all" | null>(null);
  // sites the person opened or closed by hand; the rest follow the rule below
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const load = useCallback(
    () =>
      publishApi
        .status()
        .then(setSt)
        .catch((e) => setErr(e.message)),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);

  const never = (b: PublishBuilding) => AREAS.every((a) => b[a.key].status === "never");
  const wants = (b: PublishBuilding) => AREAS.some((a) => needs(b[a.key])) || pointsNeed(b.points);
  const hiddenCount = useMemo(() => st?.buildings.filter((b) => b.hidden && never(b)).length ?? 0, [st]);
  const changedAreas = useMemo(
    () => (st?.buildings ?? []).reduce((n, b) => n + AREAS.filter((a) => needs(b[a.key])).length + (pointsNeed(b.points) ? 1 : 0), 0),
    [st],
  );
  // buildings Start streaming all would start: bound points, not streaming, not waiting on an area
  const canStart = useMemo(
    () => (st?.buildings ?? []).filter((b) => !b.hidden && b.points.count > 0 && !b.points.streaming && !b.points.blocked).length,
    [st],
  );
  const view = show ?? (changedAreas ? "needs" : "all");
  const q = find.trim().toLowerCase();
  const sites = useMemo(() => {
    const rows = (st?.buildings ?? []).filter(
      (b) =>
        // a hidden building shows once it is published, or when asked for
        (hidden || !b.hidden || !never(b)) &&
        (view === "all" || wants(b)) &&
        (!q || b.name.toLowerCase().includes(q) || (b.code ?? "").toLowerCase().includes(q) || (b.site ?? "").toLowerCase().includes(q)),
    );
    const by = new Map<string, PublishBuilding[]>();
    for (const b of rows) by.set(b.site ?? "No site", [...(by.get(b.site ?? "No site") ?? []), b]);
    return [...by.entries()]
      .map(([site, list]) => ({ site, list: list.sort((a, b) => a.name.localeCompare(b.name)) }))
      .sort((a, b) => a.site.localeCompare(b.site));
  }, [st, q, hidden, view]);

  if (err && !st) return <div className="err">{err}</div>;
  if (!st) return <Loading />;
  const ready = st.store.configured;
  const list = st.building_list;
  const wanting = st.buildings.filter(wants).length;
  // built, with none of it published: the ones a person most easily misses
  const unpublished = st.buildings.filter(
    (b) => AREAS.every((a) => b[a.key].status === "never") && AREAS.some((a) => b[a.key].count > 0),
  );
  const added = (st.added ?? []).map(addedParts);
  const last = st.log[0];
  const shown = sites.reduce((n, g) => n + g.list.length, 0);

  function cell(b: PublishBuilding, a: (typeof AREAS)[number]) {
    const s = b[a.key];
    // nothing built and nothing published: there is nothing to say
    if (s.status === "never" && !s.count)
      return (
        <td key={a.key} className="pub-none">
          <span
            data-tip={
              a.key === "wiki"
                ? "no wiki page: write one on the Wiki screen; it is published from here"
                : `no ${a.holds} in Plenum for this building yet`
            }
          >
            —
          </span>
        </td>
      );
    const want = needs(s);
    // a building with no floors or rooms loaded still has its own record out
    const recordOnly = a.key === "spatial" && s.status === "current" && !s.count;
    return (
      <td key={a.key}>
        <div className="pub-cell">
          <div>
            {recordOnly ? (
              <span className="muted" data-tip="no floors or rooms loaded; the building's own record (name, address, gross area) is published">
                record only
              </span>
            ) : (
              <StatePill s={s} />
            )}
            <div
              className="muted small"
              data-tip={s.blocked ? undefined : [a.key === "wiki" ? "" : a.holds, when(s)].filter(Boolean).join(" · ") || undefined}
            >
              {s.blocked ??
                [
                  recordOnly
                    ? ""
                    : a.key === "wiki"
                      ? s.count
                        ? "1 page"
                        : "page taken down"
                      : `${s.count.toLocaleString()} ${a.short[s.count === 1 ? 0 : 1]}`,
                  day(s),
                ]
                  .filter(Boolean)
                  .join(" · ")}
            </div>
          </div>
          {canPublish ? (
            <button
              className={want ? "small" : "small pub-again"}
              disabled={!ready || !!s.blocked}
              onClick={() => setAsk({ area: a.key, building: b })}
            >
              {s.status === "current" ? "Publish again…" : "Publish…"}
            </button>
          ) : null}
        </div>
      </td>
    );
  }

  // Point data: a switch and what it is doing, not a publish state
  function pointsCell(b: PublishBuilding) {
    const s = b.points;
    const started = s.status !== "never";
    if (!started && !s.count)
      return (
        <td className="pub-none">
          <span data-tip="no points of this building are bound to a device yet: bind them in Mechanical or Utilities">—</span>
        </td>
      );
    const newest = s.newest_sent
      ? new Date(s.newest_sent).toLocaleString(undefined, { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" })
      : null;
    const line = s.blocked
      ? s.blocked
      : [
          started && s.streaming ? `${s.flowing.toLocaleString()} of ${s.count.toLocaleString()} points` : `${s.count.toLocaleString()} ${s.count === 1 ? "point" : "points"}`,
          s.waiting && started ? `${s.waiting.toLocaleString()} waiting` : "",
          s.streaming ? (newest ? `newest ${newest}` : "nothing sent yet") : "",
        ]
          .filter(Boolean)
          .join(" · ");
    return (
      <td>
        <div className="pub-cell">
          <div>
            {s.streaming && s.last_error ? (
              <span className="pill blocking" data-tip={`the last run sent nothing: ${s.last_error}. Nothing is lost: the samples wait in Plenum and go when the store answers`}>
                not sending
              </span>
            ) : s.streaming && s.status === "changed" ? (
              <span className="pill advisory" data-tip="a point was bound, changed or removed since this was published. What was published keeps streaming; the change waits for a person">
                streaming · changed
              </span>
            ) : s.streaming ? (
              <span className="pill ok" data-tip="this building's samples are sent to the analytics store every few minutes">
                streaming
              </span>
            ) : (
              <span
                className="pill"
                data-tip={
                  started
                    ? `stopped${s.stopped_at ? ` ${new Date(s.stopped_at).toLocaleString()}` : ""}${s.stopped_by ? ` by ${s.stopped_by}` : ""}: what is in the store stays, nothing new is sent`
                    : "this building's samples are kept in Plenum and not sent: nobody has started its point data"
                }
              >
                off
              </span>
            )}
            <div
              className="muted small"
              data-tip={
                s.blocked
                  ? undefined
                  : started
                    ? `${s.waiting ? "waiting: bound or changed since the last publish, not sent until someone publishes · " : ""}${s.removed ? `${s.removed.toLocaleString()} removed, samples kept · ` : ""}published ${when(s)}`
                    : "bound to a device and sampled in Plenum"
              }
            >
              {line}
            </div>
          </div>
          {canPublish || started ? (
            <span className="row" style={{ gap: 6 }}>
              {started ? (
                <button
                  className="small"
                  disabled={!ready}
                  data-tip="this building's past samples, from the system that held them: sent to a landing table in the store, then copied into point data"
                  onClick={() => setAskHistory(b)}
                >
                  Import history…
                </button>
              ) : null}
              {canPublish && started && s.status === "changed" ? (
                <button className="small" disabled={!ready} onClick={() => setAsk({ area: "points", building: b })}>
                  Publish…
                </button>
              ) : null}
              {!canPublish ? null : s.streaming ? (
                <button className="small pub-again" disabled={!ready} onClick={() => setAskStream({ building: b, on: false })}>
                  Stop streaming…
                </button>
              ) : (
                <button className="small" disabled={!ready || !!s.blocked} onClick={() => setAskStream({ building: b, on: true })}>
                  Start streaming…
                </button>
              )}
            </span>
          ) : null}
        </div>
      </td>
    );
  }

  return (
    <>
      <h1>Publish</h1>
      <div className="pub-top">
        <div>
          {ready ? (
            changedAreas ? (
              <span className="pill advisory" data-tip="changed since it was published, or built and never published: readers do not have it as it is now">
                {changedAreas.toLocaleString()} {changedAreas === 1 ? "area" : "areas"} in {wanting.toLocaleString()}{" "}
                {wanting === 1 ? "building" : "buildings"} need publishing
              </span>
            ) : (
              <span className="pill ok">everything built is published and up to date</span>
            )
          ) : (
            <>
              <span className="pill blocking">analytics store not set up</span>{" "}
              <span className="muted">
                {can(me, "admin") ? (
                  <>
                    Set it up in <Link to="/settings">Settings</Link>, under Analytics store.
                  </>
                ) : (
                  "An admin sets it up in Settings."
                )}
              </span>
            </>
          )}{" "}
          {ready ? (
            <span className="muted small" data-tip="where Plenum publishes; an admin sets it in Settings">
              to {st.store.username}@{st.store.host} · {st.store.database}
            </span>
          ) : null}
          {done ? (
            <div style={{ marginTop: 6 }}>
              <span className="pill ok">{done}</span>
            </div>
          ) : null}
        </div>
        {canPublish && changedAreas ? (
          <button
            className="primary"
            disabled={!ready}
            data-tip="everything that needs a publish: every area changed since it was published, and every area built and never published. It lists them first"
            onClick={() => setAskChanged(true)}
          >
            Publish all ({changedAreas.toLocaleString()})…
          </button>
        ) : null}
        {canPublish && canStart ? (
          <button
            className={changedAreas ? undefined : "primary"}
            disabled={!ready}
            data-tip="every building with bound points whose point data is not streaming: publishes each one's points and starts its samples flowing. It lists them first"
            onClick={() => setAskStreamAll(true)}
          >
            Start streaming all ({canStart.toLocaleString()})…
          </button>
        ) : null}
      </div>

      {/* what a person should know before publishing: only what applies */}
      {Object.keys(st.unplaced).length || unpublished.length || st.records_changed ? (
        <ul className="pub-notes">
          {Object.entries(st.unplaced).map(([kind, names]) => (
            <li key={kind}>
              <span className="pill advisory" data-tip="what is in no building belongs to no publish; give each a location where it was built (Mechanical or Utilities)">
                {kind}: {names.length.toLocaleString()} in no building, never published
              </span>{" "}
              <span className="muted small">
                {names.slice(0, 8).join(", ")}
                {names.length > 8 ? ", …" : ""}
              </span>
            </li>
          ))}
          {unpublished.length ? (
            <li>
              <span className="pill advisory" data-tip="built in Plenum and never published: readers do not have these yet. Publish all sends them, or publish each from its row">
                {unpublished.length.toLocaleString()} {unpublished.length === 1 ? "building" : "buildings"} built and never published
              </span>{" "}
              <span className="muted small">
                {unpublished
                  .slice(0, 8)
                  .map((b) => b.name)
                  .join(", ")}
                {unpublished.length > 8 ? ", …" : ""}
              </span>
            </li>
          ) : null}
          {st.records_changed ? (
            <li>
              <span className="pill advisory" data-tip="buildings whose own record (name, address, gross area, other names) the store does not hold as the model has it. A building's record also goes with its spatial publish">
                {st.records_changed.toLocaleString()} building {st.records_changed === 1 ? "record" : "records"} not published as they are now
              </span>{" "}
              <span className="muted small">sent by Publish all building records, below the list</span>
            </li>
          ) : null}
        </ul>
      ) : null}

      <div className="row pub-bar">
        <input placeholder="find a building or a site" value={find} onChange={(e) => setFind(e.target.value)} style={{ maxWidth: 260 }} />
        <span className="seg">
          <button className={view === "needs" ? "active" : ""} disabled={!changedAreas} onClick={() => setShow("needs")}>
            Needs publishing ({wanting.toLocaleString()})
          </button>
          <button className={view === "all" ? "active" : ""} onClick={() => setShow("all")}>
            All buildings
          </button>
        </span>
        {hiddenCount ? (
          <label className="row" data-tip="hidden buildings are published like any other; they are left off this list until they are published or you ask for them">
            <input type="checkbox" checked={hidden} onChange={(e) => setHidden(e.target.checked)} />
            Show hidden ({hiddenCount})
          </label>
        ) : null}
        <span className="muted small" style={{ marginLeft: "auto" }}>
          {shown.toLocaleString()} {shown === 1 ? "building" : "buildings"} in {sites.length.toLocaleString()} {sites.length === 1 ? "site" : "sites"}
        </span>
      </div>

      {sites.map(({ site, list: bs }) => {
        const want = bs.filter(wants).length;
        // open: where something needs a publish, what a search found, or a short page
        const open = opened[site] ?? (want > 0 || !!q || view === "needs" || shown <= 12);
        return (
          <div key={site} className="panel pub-site">
            <button className="pub-site-head" aria-expanded={open} onClick={() => setOpened({ ...opened, [site]: !open })}>
              <span className="pub-caret">{open ? "▾" : "▸"}</span>
              <b>{site}</b>
              <span className="muted">
                {bs.length.toLocaleString()} {bs.length === 1 ? "building" : "buildings"}
              </span>
              {want ? (
                <span className="pill advisory">
                  {want.toLocaleString()} {want === 1 ? "needs" : "need"} publishing
                </span>
              ) : (
                <span className="pill ok">up to date</span>
              )}
              <span className="muted small pub-site-sum">
                {AREAS.map((a) => {
                  const n = bs.filter((b) => b[a.key].status !== "never").length;
                  return n ? `${a.label} ${n.toLocaleString()}` : null;
                })
                  .concat([bs.filter((b) => b.points.streaming).length].map((n) => (n ? `Streaming ${n.toLocaleString()}` : null)))
                  .filter(Boolean)
                  .join(" · ") || "nothing published"}
              </span>
            </button>
            {open ? (
              <table className="checks pub-table">
                <thead>
                  <tr>
                    <th>Building</th>
                    {AREAS.map((a) => (
                      <th key={a.key}>{a.label}</th>
                    ))}
                    <th data-tip="what the building's devices say, sent to the analytics store as it arrives. A person starts it; it is not a publish">Point data</th>
                  </tr>
                </thead>
                <tbody>
                  {bs.map((b) => (
                    <tr key={b.id}>
                      <td>
                        {b.name} <BuildingCode code={b.code} />
                        {b.hidden ? <span className="muted small"> · hidden</span> : null}
                      </td>
                      {AREAS.map((a) => cell(b, a))}
                      {pointsCell(b)}
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </div>
        );
      })}
      {!sites.length ? (
        <p className="muted">{q ? "No building matches." : view === "needs" ? "Nothing needs publishing." : "No buildings."}</p>
      ) : null}

      <div className="pub-more">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div>
            <b>All building records</b>{" "}
            <span className="muted">
              · {st.building_count.toLocaleString()} buildings and their sites, the ones with nothing built too
            </span>{" "}
            {st.records_changed ? (
              <span className="pill advisory">{st.records_changed.toLocaleString()} not published as they are now</span>
            ) : (
              <span className="pill ok">up to date</span>
            )}{" "}
            <span className="muted small">{when(list)}</span>
          </div>
          {canPublish ? (
            <button
              className={st.records_changed ? "primary" : "small"}
              disabled={!ready}
              data-tip="every building's own record at once, hidden ones too: for a portfolio. One building's record goes with its spatial publish, so this is never needed first"
              onClick={() => setAsk({ area: "buildings", building: null })}
            >
              {st.records_changed ? "Publish all building records…" : "Publish all building records again…"}
            </button>
          ) : null}
        </div>

        {last ? (
          <details>
            <summary>
              <b>Recent publishes</b>{" "}
              <span className="muted">
                · last: {new Date(last.published_at).toLocaleString()}
                {last.published_by ? ` by ${last.published_by}` : ""}, {last.building ? `${last.building}, ${AREA_WORDS[last.area] ?? last.area}` : "building records"}
              </span>
            </summary>
            <table className="checks thin">
              <thead>
                <tr>
                  <th>No.</th>
                  <th>When</th>
                  <th>By</th>
                  <th>What</th>
                  <th>Rows</th>
                </tr>
              </thead>
              <tbody>
                {st.log.map((l) => (
                  <tr key={l.publish_no}>
                    <td>{l.publish_no}</td>
                    <td>{new Date(l.published_at).toLocaleString()}</td>
                    <td>{l.published_by}</td>
                    <td>{l.building ? `${l.building}, ${AREA_WORDS[l.area] ?? l.area}` : "building records"}</td>
                    <td>{l.rows.toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        ) : null}
      </div>

      {ask ? (
        <Confirm
          ask={ask}
          added={ask.area === "utilities" && ask.building ? added.filter((t) => t.building === ask.building?.name) : []}
          onClose={() => setAsk(null)}
          onDone={(r) => {
            setAsk(null);
            setDone(
              r.withdrawn
                ? `${r.target?.name ?? "The building"}'s wiki page is out of the store.`
                : `Published ${r.target ? `${r.target.name}, ${AREA_WORDS[r.area] ?? r.area}` : "every building's record"} as publish ${r.publish_no}.` +
                    (r.dropped.length ? ` No longer in the model, and removed: ${r.dropped.join(", ")}.` : ""),
            );
            void load();
          }}
        />
      ) : null}
      {askHistory ? <ImportHistory building={askHistory} canEdit={canPublish} onClose={() => setAskHistory(null)} /> : null}
      {askStream ? (
        <ConfirmStream
          ask={askStream}
          onClose={() => setAskStream(null)}
          onDone={(r) => {
            const name = askStream.building.name;
            setAskStream(null);
            setDone(
              askStream.on
                ? `${name}'s point data is streaming: ${(r.rows?.point ?? 0).toLocaleString()} points published as publish ${r.publish_no}.`
                : `${name}'s point data is stopped. What is in the store stays.`,
            );
            void load();
          }}
        />
      ) : null}
      {askStreamAll ? (
        <ConfirmStreamAll
          onClose={() => setAskStreamAll(false)}
          onDone={(r) => {
            setAskStreamAll(false);
            setDone(
              `Streaming started: ${r.started.length.toLocaleString()} ${r.started.length === 1 ? "building" : "buildings"}.` +
                (r.problems.length ? ` Not started: ${r.problems.join("; ")}` : ""),
            );
            void load();
          }}
        />
      ) : null}
      {askChanged ? (
        <ConfirmChanged
          onClose={() => setAskChanged(false)}
          onDone={(r) => {
            setAskChanged(false);
            setDone(`Published: ${r.areas.length.toLocaleString()} ${r.areas.length === 1 ? "area" : "areas"}.`);
            void load();
          }}
        />
      ) : null}
    </>
  );
}
