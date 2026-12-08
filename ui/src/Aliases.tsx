import { useState } from "react";
import { api, type EditResult } from "./api";

// The other names an equipment or a meter goes by (0.14.6): what the
// operators call it, a design tag, the name before a rename. Large equipment
// often has more than one. The alias is found wherever the thing is given by
// name, and is published with it. Shown on an equipment in Mechanical
// and on a meter or custom item in Utilities; a building's are on the
// tree in Spatial.
export default function Aliases({
  id,
  aliases,
  canEdit,
  busy,
  run,
}: {
  id: string;
  aliases: string[] | undefined;
  canEdit: boolean;
  busy: boolean;
  run: (fn: () => Promise<EditResult>, then?: (r: EditResult) => void) => Promise<void> | void;
}) {
  const [adding, setAdding] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [forId, setForId] = useState(id);
  if (forId !== id) {
    setForId(id);
    setAdding(null);
    setNote(null);
  }
  const have = aliases ?? [];
  return (
    <>
      <h3>
        Alias{" "}
        {canEdit ? (
          <button
            className="small"
            disabled={busy}
            onClick={() => setAdding("")}
            data-tip="another name this goes by; it is found by it too, and it is published"
          >
            Add
          </button>
        ) : null}
      </h3>
      {have.length === 0 && adding === null ? <div className="muted small">No other names.</div> : null}
      {have.length ? (
        <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
          {have.map((a) => (
            <span className="pill alias" key={a}>
              {a}
              {canEdit ? (
                <button
                  className="x"
                  disabled={busy}
                  aria-label={`remove the alias ${a}`}
                  data-tip="remove this alias"
                  onClick={() => {
                    setNote(null);
                    void run(() => api.edit({ action: "remove_alias", target: id, alias: a, commit: true }));
                  }}
                >
                  ×
                </button>
              ) : null}
            </span>
          ))}
        </div>
      ) : null}
      {adding !== null ? (
        <form
          className="row editform"
          onSubmit={(e) => {
            e.preventDefault();
            const alias = adding.trim();
            if (!alias) return;
            setNote(null);
            void run(
              () => api.edit({ action: "add_alias", target: id, alias, commit: true }),
              (r) => {
                setAdding(null);
                setNote(r.notes?.length ? r.notes.join(" ") : null);
              },
            );
          }}
        >
          <input
            autoFocus
            value={adding}
            aria-label="alias"
            placeholder="another name it goes by"
            onChange={(e) => setAdding(e.target.value)}
          />
          <button className="primary" disabled={busy || !adding.trim()}>
            Add
          </button>
          <button type="button" onClick={() => setAdding(null)}>
            Cancel
          </button>
        </form>
      ) : null}
      {note ? <div className="muted small">{note}</div> : null}
    </>
  );
}
