import { useCallback, useEffect, useState } from "react";
import { can, useMe } from "./auth";
import { syncApi, type SyncSource, type SyncSourceWrite } from "./api";
import { Empty, Loading } from "./States";

// Sync sources (0.30.0; docs/data-integration.md, Sync sources). A sync
// source is a system that already holds samples with their own times. It is
// not read by a node: a sender on its side calls Plenum with a token. Here an
// admin adds a source and is shown its token once; everyone sees what each
// source last said and sent. Its points are on the Groups tool, and are
// bound on Data integration like any learned point.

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
              <td className="mono">/api/sync/points · /api/sync/wanted · /api/sync/samples</td>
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

export function SyncSourcesTool({ onDone }: { onDone: () => void }) {
  const me = useMe();
  const admin = can(me, "admin");
  const [list, setList] = useState<SyncSource[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<SyncSourceWrite | null>(null);

  const load = useCallback(() => {
    syncApi
      .sources()
      .then((r) => setList(r.sources))
      .catch((e) => setErr((e as Error).message));
  }, []);
  useEffect(() => {
    load();
    const t = window.setInterval(load, 30000);
    return () => window.clearInterval(t);
  }, [load]);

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
              <th>status</th>
              <th data-tip="when its sender last called Plenum, and what the sender says it is">last heard</th>
              <th data-tip="the points it lists, in how many groups, and how many of them a person has bound">points</th>
              <th data-tip="samples taken since it was added. Not taken: samples of points nobody bound, older than Plenum keeps, or ahead of Plenum's clock">
                samples
              </th>
              <th>token</th>
              {admin ? <th /> : null}
            </tr>
          </thead>
          <tbody>
            {list.map((s) => (
              <tr key={s.code}>
                <td>
                  {s.label} <span className="muted mono">{s.code}</span>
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
                  </span>
                </td>
                <td data-tip={s.sender ? `its sender says it is: ${s.sender}` : undefined}>{ago(s.seen_at)}</td>
                <td>
                  {n(s.bound_points)} bound of {n(s.points)}
                  <span className="muted"> · {n(s.groups)} {s.groups === 1 ? "group" : "groups"}</span>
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
                <td className="mono muted">{s.token ? s.token.slice(0, 8) + "…" : "none"}</td>
                {admin ? (
                  <td>
                    <button
                      className="small"
                      disabled={busy}
                      data-tip="a new token for this source. The one its sender has stops working at once"
                      onClick={() => {
                        if (window.confirm(`Make a new token for ${s.label}? Its sender stops sending until it is given the new one.`))
                          void run(() => syncApi.renew(s.code, true));
                      }}
                    >
                      New token…
                    </button>
                  </td>
                ) : null}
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
        The sender sends the source's point list, which appears under Groups. Bind the points you want on Data integration.
        From then on the sender sends each bound point's new samples.
      </p>
      {made && made.token ? <Token made={made} onClose={() => setMade(null)} /> : null}
    </div>
  );
}
