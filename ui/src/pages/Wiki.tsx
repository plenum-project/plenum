import { useCallback, useEffect, useMemo, useState } from "react";
import { SplitPanes } from "../Split";
import { useNavigate, useParams } from "react-router-dom";
import { Building2 } from "lucide-react";
import { renderMarkdown } from "../markdown";
import { CHANGED, notifyChanged, setScreenContext, wikiApi, type WikiLine, type WikiPage } from "../api";
import { can, useMe } from "../auth";
import { Loading } from "../States";
import { BuildingCode } from "../BuildingCode";

// Wiki (0.15.0, decisions 2026-11-17): one page per building for what the
// model cannot hold — the building's naming conventions, its history, its
// quirks. Never structure. Saved here; sent to readers of the analytics
// store only when a person publishes the building's Wiki area. Explanations
// are in the Help topic (`plenum/help/wiki.md`), not on the screen.

function when(at: string | null, by: string | null) {
  if (!at) return "";
  return `${new Date(at).toLocaleString()}${by ? ` by ${by}` : ""}`;
}

export default function Wiki() {
  const me = useMe();
  const canEdit = can(me, "operator");
  const nav = useNavigate();
  const { building: selected } = useParams();
  const [lines, setLines] = useState<WikiLine[] | null>(null);
  const [page, setPage] = useState<WikiPage | null>(null);
  const [old, setOld] = useState<WikiPage | null>(null); // an earlier save being read
  const [draft, setDraft] = useState<string | null>(null); // not null: editing
  const [note, setNote] = useState("");
  const [preview, setPreview] = useState(false);
  const [find, setFind] = useState("");
  const [only, setOnly] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const loadList = useCallback(
    () =>
      wikiApi
        .list()
        .then((r) => setLines(r.buildings))
        .catch((e) => setErr((e as Error).message)),
    [],
  );
  const loadPage = useCallback(
    (id: string) =>
      wikiApi
        .get(id)
        .then((r) => (r.problems.length ? setErr(r.problems.join("; ")) : setPage(r)))
        .catch((e) => setErr((e as Error).message)),
    [],
  );
  useEffect(() => {
    void loadList();
  }, [loadList]);
  useEffect(() => {
    setPage(null);
    setOld(null);
    setDraft(null);
    setNote("");
    setPreview(false);
    setErr(null);
    setSaved(null);
    if (selected) void loadPage(selected);
  }, [selected, loadPage]);
  // the agent saved a page, or anything else changed the model
  useEffect(() => {
    const again = () => {
      void loadList();
      if (selected && draft === null) void loadPage(selected);
    };
    window.addEventListener(CHANGED, again);
    return () => window.removeEventListener(CHANGED, again);
  }, [loadList, loadPage, selected, draft]);

  const line = useMemo(() => lines?.find((b) => b.id === selected) ?? null, [lines, selected]);
  useEffect(() => {
    setScreenContext({
      screen: "Wiki",
      building: page?.building ? `${page.building.name} (id ${page.building.id})` : undefined,
      has_page: page ? (page.text === null ? "no" : "yes") : undefined,
      editing: draft !== null ? "yes" : undefined,
    });
  }, [page, draft]);

  const rows = useMemo(() => {
    const q = find.trim().toLowerCase();
    return (lines ?? []).filter(
      (b) =>
        (!only || b.has_page) &&
        (!q || b.name.toLowerCase().includes(q) || (b.code ?? "").toLowerCase().includes(q) || (b.site ?? "").toLowerCase().includes(q)),
    );
  }, [lines, find, only]);

  function pick(id: string) {
    if (draft !== null && draft !== (page?.text ?? "") && !window.confirm("Leave this page? What you typed is not saved.")) return;
    nav(`/wiki/${id}`);
  }

  async function save() {
    if (!selected || draft === null) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await wikiApi.save(selected, draft, note.trim() || null);
      if (r.problems.length) return setErr(r.problems.join("; "));
      setDraft(null);
      setNote("");
      setPreview(false);
      setOld(null);
      setSaved(
        !r.changed
          ? "The page already said this. Nothing was saved."
          : r.after.chars
            ? "Saved. Readers see it after you publish this building's Wiki area on the Publish page."
            : "The page is taken down. Its earlier saves are kept. If it was published, publish the Wiki area again to remove it from the store.",
      );
      notifyChanged(); // reloads the list and the page
      await loadPage(selected);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function read(revision: number) {
    if (!selected) return;
    setErr(null);
    try {
      const r = await wikiApi.get(selected, revision);
      if (r.problems.length) setErr(r.problems.join("; "));
      else setOld(r);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  const max = page?.max_chars ?? 20000;
  const over = draft !== null && draft.trim().length > max;
  const shown = old ?? page;

  return (
    <div className="page-fill">
      <SplitPanes id="wiki" className="tree-layout wiki-layout" sizes={[0.7, 2]}>
        <div className="panel wiki-list">
          <div className="row" style={{ padding: "10px 12px 6px", gap: 10, flexWrap: "wrap" }}>
            <input aria-label="Filter" placeholder="Filter" value={find} onChange={(e) => setFind(e.target.value)} style={{ maxWidth: 200 }} />
            <label className="row" style={{ gap: 6 }}>
              <input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />
              Only buildings with a page
            </label>
          </div>
          <div className="tree">
            {lines === null ? <Loading /> : null}
            {rows.map((b) => (
              <div key={b.id} className={`tnode${b.id === selected ? " sel" : ""}`} onClick={() => pick(b.id)}>
                <Building2 className="ico" size={14} strokeWidth={1.75} aria-hidden="true" />
                <span>{b.name}</span>
                <BuildingCode code={b.code} className="muted small" />
                {b.hidden ? <span className="muted small">· hidden</span> : null}
                {b.has_page ? <span className="wiki-dot" data-tip={`has a page · saved ${when(b.updated_at, b.updated_by)}`} aria-label="has a page" /> : null}
              </div>
            ))}
            {lines && !rows.length ? <div className="muted" style={{ padding: "4px 12px" }}>No building matches.</div> : null}
          </div>
        </div>

        <div className="panel wiki-page">
          {!selected ? (
            <div className="detail muted">Select a building to read or write its page.</div>
          ) : !page ? (
            <div className="detail">{err ? <div className="err">{err}</div> : <Loading />}</div>
          ) : (
            <div className="detail">
              <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
                <h2 style={{ margin: 0 }}>
                  {page.building?.name} <BuildingCode code={page.code ?? line?.code} className="muted small" />
                </h2>
                {canEdit && draft === null && !old ? (
                  <button
                    className={page.text === null ? "primary" : "small"}
                    onClick={() => {
                      setDraft(page.text ?? "");
                      setSaved(null);
                    }}
                  >
                    {page.text === null ? "Write a page" : "Edit"}
                  </button>
                ) : null}
              </div>
              {err ? <div className="err">{err}</div> : null}
              {saved ? (
                <p>
                  <span className="pill ok">{saved}</span>
                </p>
              ) : null}

              {draft !== null ? (
                <>
                  <div className="row" style={{ margin: "10px 0 6px", gap: 6 }}>
                    <button className="small" disabled={!preview} onClick={() => setPreview(false)}>
                      Write
                    </button>
                    <button className="small" disabled={preview} onClick={() => setPreview(true)}>
                      Preview
                    </button>
                    <span className={over ? "err small" : "muted small"} style={{ marginLeft: "auto" }}>
                      {draft.trim().length.toLocaleString()} of {max.toLocaleString()} characters
                    </span>
                  </div>
                  {preview ? (
                    <div className="helpdoc wiki-doc">{draft.trim() ? renderMarkdown(draft) : <p className="muted">Nothing to show.</p>}</div>
                  ) : (
                    <textarea
                      className="wiki-edit"
                      autoFocus
                      value={draft}
                      aria-label="the page, in Markdown"
                      placeholder={"## Conventions\n\n## History\n\n## Quirks"}
                      onChange={(e) => setDraft(e.target.value)}
                    />
                  )}
                  <div className="row" style={{ marginTop: 8, gap: 8 }}>
                    <input
                      aria-label="Note"
                      placeholder="Note: why (optional)"
                      value={note}
                      maxLength={300}
                      onChange={(e) => setNote(e.target.value)}
                      style={{ flex: 1, maxWidth: 420 }}
                    />
                    <button className="primary" disabled={busy || over || draft.trim() === (page.text ?? "")} onClick={() => void save()}>
                      {busy ? "Saving…" : "Save"}
                    </button>
                    <button
                      disabled={busy}
                      onClick={() => {
                        setDraft(null);
                        setNote("");
                        setPreview(false);
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                  {page.text !== null && !draft.trim() ? <p className="muted small">Saving an empty page takes the page down. Its earlier saves are kept.</p> : null}
                </>
              ) : (
                <>
                  {old ? (
                    <p>
                      <span className="pill advisory">
                        Save {old.revision}, {when(old.updated_at, old.updated_by)}
                      </span>{" "}
                      {canEdit ? (
                        <button
                          className="small"
                          onClick={() => {
                            setDraft(old.text ?? "");
                            setNote(`restored save ${old.revision}`);
                            setOld(null);
                            setSaved(null);
                          }}
                        >
                          Restore this text
                        </button>
                      ) : null}
                      <button className="small" onClick={() => setOld(null)}>
                        Back to the current page
                      </button>
                    </p>
                  ) : page.text !== null ? (
                    <div className="muted small">Saved {when(page.updated_at, page.updated_by)}</div>
                  ) : null}
                  {shown?.text ? (
                    <div className="helpdoc wiki-doc">{renderMarkdown(shown.text)}</div>
                  ) : (
                    <p className="muted">{old ? "The page was taken down by this save." : "This building has no page."}</p>
                  )}
                  {page.history.length ? (
                    <>
                      <h3>History</h3>
                      <table className="checks thin">
                        <tbody>
                          {page.history.map((h) => (
                            <tr key={h.revision} className={old?.revision === h.revision ? "sel" : undefined}>
                              <td>
                                <a
                                  href="#"
                                  onClick={(e) => {
                                    e.preventDefault();
                                    void read(h.revision);
                                  }}
                                >
                                  Save {h.revision}
                                </a>
                                {h.revision === page.current_revision ? <span className="muted small"> · current</span> : null}
                              </td>
                              <td>{when(h.saved_at, h.saved_by)}</td>
                              <td>{h.chars ? `${h.chars.toLocaleString()} characters` : "taken down"}</td>
                              <td className="muted">{h.note}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </>
                  ) : null}
                </>
              )}
            </div>
          )}
        </div>
      </SplitPanes>
    </div>
  );
}
