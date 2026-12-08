import { useEffect, useState } from "react";
import { api, type EditResult } from "./api";

// An equipment's record id in the system that holds its history today
// (0.11.1, decisions 2026-11-10): what a published model is joined to
// existing time series by. Plenum's own id stays the equipment's identity.
// Shown on an equipment in Mechanical and on a meter in // Utilities; on one equipment only, so a duplicate is refused by the server.
export default function HistorianId({
  id,
  value,
  canEdit,
  busy,
  run,
}: {
  id: string;
  value: string | null;
  canEdit: boolean;
  busy: boolean;
  run: (fn: () => Promise<EditResult>) => Promise<void> | void;
}) {
  const [text, setText] = useState(value ?? "");
  useEffect(() => setText(value ?? ""), [id, value]);
  const changed = text.trim() !== (value ?? "");
  return (
    <>
      <h3>Historian ID</h3>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          if (changed) void run(() => api.setHistorianId(id, text.trim()));
        }}
      >
        <input
          value={text}
          disabled={!canEdit}
          aria-label="historian ID"
          data-tip="its record ID in the system that holds its history today (SkySpark, for example). On one equipment only"
          onChange={(e) => setText(e.target.value)}
        />
        {canEdit ? <button className="small" disabled={busy || !changed}>Save</button> : null}
      </form>
    </>
  );
}
