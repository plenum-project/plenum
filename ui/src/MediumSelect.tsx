import { useEffect, useState } from "react";
import { api, type S223Medium } from "./api";

// What flows along one feeds link (0.36.0): a medium of ASHRAE 223, picked
// from the standard's own list, the common ones first. Nothing is guessed:
// a link has no medium until a person picks one.

let all: Promise<S223Medium[]> | null = null;
const mediums = () => (all ??= api.s223Mediums().then((r) => r.mediums).catch(() => ((all = null), [])));

export default function MediumSelect({
  medium,
  label,
  canEdit,
  busy,
  onPick,
}: {
  medium: string | null | undefined;
  label: string | null | undefined;
  canEdit: boolean;
  busy: boolean;
  onPick: (medium: string | null) => void;
}) {
  const [list, setList] = useState<S223Medium[]>([]);
  useEffect(() => {
    if (canEdit) void mediums().then(setList);
  }, [canEdit]);
  if (!canEdit) return medium ? <span className="pill">{(label ?? medium).toLowerCase()}</span> : null;
  const common = list.filter((m) => m.common);
  const rest = list.filter((m) => !m.common);
  return (
    <select
      className="medium"
      disabled={busy}
      value={medium ?? ""}
      aria-label="what flows along this link"
      data-tip="what flows along this link, as ASHRAE 223 names it. Pick it only where you know it."
      onChange={(e) => onPick(e.target.value || null)}
    >
      <option value="">medium not recorded</option>
      {medium && !list.some((m) => m.id === medium) ? <option value={medium}>{label ?? medium}</option> : null}
      {common.map((m) => (
        <option key={m.id} value={m.id}>
          {m.label}
        </option>
      ))}
      {rest.length ? (
        <optgroup label="Every medium of the standard">
          {rest.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </optgroup>
      ) : null}
    </select>
  );
}
