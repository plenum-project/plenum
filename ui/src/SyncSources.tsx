import { useCallback, useEffect, useState } from "react";
import { can, useMe } from "./auth";
import { CHANGED, syncApi, type SyncBoundPoint, type SyncSource, type SyncSourceWrite } from "./api";
import { PastData } from "./PastData";
import { Empty, Loading } from "./States";

// Sync sources (0.30.0; docs/data-integration.md, Sync sources). A sync
// source is a system that already holds samples with their own times. It is
// not read by a node: a sender on its side calls Plenum with a token. Here an
// admin adds a source and is shown its token once; everyone sees what each
// source last said and sent. A source is one data source (0.30.1): its Points
// are the ones in the model; all it lists is the tree on Data integration,
// where they are bound.

const n = (v: number) => v.toLocaleString();
function ago(ts: string | null): string {
  if (!ts) return "never";
  const s = (Date.now() - new Date(ts).getTime()) / 1000;
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}
const PILL: Record<SyncSource["status"], [string, string]> = {
  ok: ["ok", "sending"],
  quiet: ["blocking", "quiet"],
  never: ["status", "not connected yet"],
};

function Token({ made, onClose }: { made: SyncSourceWrite; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="modal-back">
      <div className="modal" style={{ maxWidth: 620 }}>
        <h3>The token of {made.label || made.code}</h3>
        <p>
          This is shown once. Plenum keeps only a hash of it, so copy it now and put it in the sender, with this Plenum's
          address.
        </p>
        <div className="row" style={{ gap: 6 }}>
          <input readOnly className="mono" style={{ flex: 1 }} value={made.token} onFocus={(e) => e.target.select()} />
          <button
            onClick={() => {
              void navigator.clipboard?.writeText(made.token).then(() => setCopied(true));
            }}
          >
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
        <table className="checks thin" style={{ marginTop: 10 }}>
          <tbody>
            <tr>
              <td className="muted">Plenum's address</td>
              <td className="mono">{window.location.origin}</td>
            </tr>
            <tr>
              <td className="muted">The sender calls</td>
              <td className="mono">/api/sync/points · /api/sync/wanted · /api/sync/samples · /api/sync/past</td>
            </tr>
          </tbody>
        </table>
        {made.revoked ? <p className="muted small">The earlier token has stopped working.</p> : null}
        <div className="row" style={{ marginTop: 12 }}>
          <button className="primary" onClick={onClose}>
            I have copied it
          </button>
        </div>
      </div>
    </div>
  );
}

// The source's points that are in the model: what each is called there and
// at the source, where it sits at the source, and how far it has been sent.
export function BoundPoints({ source, onClose }: { source: Pick<SyncSource, "code" | "label" | "bound_points" | "points">; onClose: () => void }) {
  const [points, setPoints] = useState<SyncBoundPoint[] | null>(null);
  const [find, setFind] = useState("");
  useEffect(() => {
    setPoints(null);
    const load = () =>
      syncApi
        .points(source.code)
        .then((r) => setPoints(r.points))
        .catch(() => setPoints([]));
    void load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, [source.code]);
  const f = find.trim().toLowerCase();
  const shown = (points ?? []).filter(
    (p) => !f || [p.name, p.source_name, p.site, p.equip ?? "", p.on ?? ""].some((v) => v.toLowerCase().includes(f)),
  );
  return (
    <div className="panel" style={{ padding: "12px 16px", marginTop: 10 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span>
          <b>Points</b> <span className="muted">{source.label}</span>{" "}
          <span className="muted small">
            · {n(source.bound_points)} bound of the {n(source.points)} it lists
          </span>
        </span>
        <span className="row" style={{ gap: 6 }}>
          <input placeholder="filter" value={find} onChange={(e) => setFind(e.target.value)} />
          <button onClick={onClose} title="close the points">
            ×
          </button>
        </span>
      </div>
      {points === null ? (
        <Loading />
      ) : points.length === 0 ? (
        <Empty>None of its points is bound yet. Bind them on Data integration, where the source opens as a tree of its sites and equipment.</Empty>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table className="checks thin points" style={{ marginTop: 6, width: "100%" }}>
            <thead>
              <tr>
                <th>point</th>
                <th>on</th>
                <th data-tip="where the source keeps it, and what the source calls it">at the source</th>
                <th>unit</th>
                <th data-tip="the time of the newest sample Plenum has taken for it">sent through</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {shown.map((p) => (
                <tr key={p.id} className={p.missing ? "missing" : ""}>
                  <td>{p.name}</td>
                  <td className="muted">{p.on ?? ""}</td>
                  <td className="muted">
                    {[p.site, p.equip, p.source_name].filter(Boolean).join(" › ")}
                  </td>
                  <td className="muted">{p.unit ?? ""}</td>
                  <td className="muted">{p.received_through ? new Date(p.received_through).toLocaleString() : "nothing yet"}</td>
                  <td>{p.missing ? <span className="pill" data-tip="the source no longer lists it">gone</span> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function SyncSourcesTool({ onDone }: { onDone: () => void }) {
  const me = useMe();
  const admin = can(me, "admin");
  const [list, setList] = useState<SyncSource[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<SyncSourceWrite | null>(null);
  const [pointsOf, setPointsOf] = useState<string | null>(null);
  const [pastOf, setPastOf] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ code: string; scope: string } | null>(null);

  const load = useCallback(() => {
    syncApi
      .sources()
      // an MQTT source and a Haystack source are held as one, and are set up under their own kind
      .then((r) => setList(r.sources.filter((s) => s.via === "sender")))
      .catch((e) => setErr((e as Error).message));
  }, []);
  // while a learn is waiting for the sender, look more often
  const waiting = (list ?? []).some((s) => s.points_asked_at);
  useEffect(() => {
    load();
    const t = window.setInterval(load, waiting ? 5000 : 30000);
    return () => window.clearInterval(t);
  }, [load, waiting]);

  // a change that makes no token: the project a source is for, or a learn
  async function change(what: () => Promise<SyncSourceWrite>) {
    setErr(null);
    setBusy(true);
    try {
      const r = await what();
      if (r.problems.length) return setErr(r.problems.join("; "));
      setEditing(null);
      load();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function run(what: () => Promise<SyncSourceWrite>) {
    setErr(null);
    setBusy(true);
    try {
      const r = await what();
      if (r.problems.length) return setErr(r.problems.join("; "));
      setMade(r);
      setCode("");
      setLabel("");
      load();
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ overflow: "auto", minHeight: 0 }}>
    <div className="panel" style={{ padding: "12px 16px" }}>
      <h2 style={{ marginTop: 0 }}>Sync sources</h2>
      <p className="muted" style={{ marginTop: 0 }}>
        Systems that hold samples with their own times and send them to Plenum. A device is read by a node and stamped by
        Plenum; a sync source is not read, it sends.
      </p>
      {err ? <div className="err">{err}</div> : null}
      {list === null ? (
        <Loading />
      ) : list.length === 0 ? (
        <Empty>
          No sync source yet. {admin ? "Add one below, and give its token to the sender on that system." : "An admin adds one."}
        </Empty>
      ) : (
        <div style={{ overflowX: "auto" }}>
        <table className="checks thin" style={{ marginTop: 8, width: "100%" }}>
          <thead>
            <tr>
              <th>source</th>
              <th data-tip="the one project at the source system this is for. A sender that runs in any other project there is refused">
                project
              </th>
              <th data-tip="whether its sender is calling Plenum, and when it last did">status</th>
              <th data-tip="the points it lists, at how many sites, and how many of them a person has bound. Learned: when it last sent its whole point list. Learn asks for it again: do that when the source has new points">
                points
              </th>
              <th data-tip="samples taken since it was added. Not taken: samples of points nobody bound, older than Plenum keeps, or ahead of Plenum's clock">
                samples
              </th>
              <th data-tip="the first characters of its token, never the token">token</th>
            </tr>
          </thead>
          <tbody>
            {list.map((s) => (
              <tr key={s.code} className={pointsOf === s.code ? "sel" : ""}>
                <td>
                  {s.label} <span className="muted mono">{s.code}</span>
                </td>
                <td>
                  {editing?.code === s.code ? (
                    <form
                      className="row"
                      style={{ gap: 4 }}
                      onSubmit={(e) => {
                        e.preventDefault();
                        void change(() => syncApi.set(s.code, editing.scope.trim(), true));
                      }}
                    >
                      <input
                        autoFocus
                        placeholder="its name there, exactly"
                        value={editing.scope}
                        onChange={(e) => setEditing({ code: s.code, scope: e.target.value })}
                        style={{ width: 150 }}
                      />
                      <button className="small primary" type="submit" disabled={busy}>
                        Save
                      </button>
                      <button className="small" type="button" onClick={() => setEditing(null)}>
                        ×
                      </button>
                    </form>
                  ) : (
                    <>
                      {s.scope ? <span className="mono">{s.scope}</span> : <span className="muted">any</span>}{" "}
                      {admin ? (
                        <button
                          className="small"
                          data-tip="say which one project at the source this is for; leave it empty for any"
                          onClick={() => setEditing({ code: s.code, scope: s.scope ?? "" })}
                        >
                          Set…
                        </button>
                      ) : null}
                    </>
                  )}
                </td>
                <td>
                  <span
                    className={"pill " + PILL[s.status][0]}
                    data-tip={
                      s.status === "quiet"
                        ? "nothing heard from its sender for three of its intervals"
                        : s.status === "never"
                          ? "its sender has not called Plenum yet"
                          : "its sender is calling Plenum"
                    }
                  >
                    {PILL[s.status][1]}
                  </span>{" "}
                  {s.seen_at ? (
                    <span className="muted small" data-tip={s.sender ? `last heard; its sender says it is: ${s.sender}` : "last heard"}>
                      {ago(s.seen_at)}
                    </span>
                  ) : null}
                </td>
                <td>
                  {n(s.bound_points)} bound of {n(s.points)}
                  <span className="muted"> · {n(s.groups)} {s.groups === 1 ? "site" : "sites"}</span>{" "}
                  <button className="small" data-tip="its points that are in the model" onClick={() => setPointsOf(pointsOf === s.code ? null : s.code)}>
                    Points
                  </button>{" "}
                  <button
                    className="small"
                    data-tip="bring in what the source holds from before: pick a site and how far back, and its sender sends it a month at a time"
                    onClick={() => setPastOf(pastOf === s.code ? null : s.code)}
                  >
                    Past data
                  </button>
                  <div className="small" style={{ marginTop: 2 }}>
                  {s.points_asked_at ? (
                    <span className="pill status" data-tip="the sender is told at its next call, and sends the list then">
                      asked, waiting for the sender
                    </span>
                  ) : (
                    <>
                      <span className="muted">learned </span>
                      {s.points_at ? (
                        <span data-tip={`${ago(s.points_at)}`}>
                          {new Date(s.points_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
                          {s.listed != null ? <span className="muted"> · {n(s.listed)} points</span> : null}
                        </span>
                      ) : (
                        <span className="muted">never</span>
                      )}{" "}
                      {admin ? (
                        <button
                          className="small"
                          disabled={busy}
                          data-tip="ask the source for its point list again. Its sender sends it at its next call"
                          onClick={() => void change(() => syncApi.learn(s.code, true))}
                        >
                          Learn
                        </button>
                      ) : null}
                    </>
                  )}
                  </div>
                </td>
                <td>
                  {n(s.samples)} taken
                  {s.refused ? (
                    <span className="muted" data-tip={s.last_refusal ? `the last not taken: ${s.last_refusal}` : undefined}>
                      {" "}
                      · {n(s.refused)} not taken
                    </span>
                  ) : null}
                </td>
                <td>
                  <span className="mono muted">{s.token ? s.token.slice(0, 8) + "…" : "none"}</span>{" "}
                  {admin ? (
                    <button
                      className="small"
                      disabled={busy}
                      data-tip="a new token for this source. The one its sender has stops working at once"
                      onClick={() => {
                        if (window.confirm(`Make a new token for ${s.label}? Its sender stops sending until it is given the new one.`))
                          void run(() => syncApi.renew(s.code, true));
                      }}
                    >
                      New…
                    </button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
      {admin ? (
        <form
          className="row"
          style={{ marginTop: 12, gap: 6, flexWrap: "wrap" }}
          onSubmit={(e) => {
            e.preventDefault();
            void run(() => syncApi.add(code.trim().toLowerCase(), label.trim(), true));
          }}
        >
          <b>Add a sync source</b>
          <input
            placeholder="short name, e.g. historian"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            data-tip="lowercase letters, digits and dashes. It starts the paths of the source's points and cannot be changed"
          />
          <input placeholder="what people call it" value={label} onChange={(e) => setLabel(e.target.value)} style={{ minWidth: 220 }} />
          <button className="primary" type="submit" disabled={busy || !/^[a-z0-9][a-z0-9-]*$/.test(code.trim().toLowerCase())}>
            Add and show its token
          </button>
        </form>
      ) : null}
      <p className="muted small" style={{ marginTop: 10 }}>
        The sender sends the source's point list when it first connects, about once a day after that, and when you click
        Learn. On Data integration the source opens as a tree of its sites, equipment
        and points: bind the points you want there. From then on the sender sends each bound point's new samples.
      </p>
      {made && made.token ? <Token made={made} onClose={() => setMade(null)} /> : null}
    </div>
    {list?.filter((s) => s.code === pastOf).map((s) => <PastData key={s.code} source={s} admin={admin} onClose={() => setPastOf(null)} />)}
    {list?.filter((s) => s.code === pointsOf).map((s) => <BoundPoints key={s.code} source={s} onClose={() => setPointsOf(null)} />)}
    </div>
  );
}
