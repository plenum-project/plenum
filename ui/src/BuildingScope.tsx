// The building a whole screen is showing (0.18.8). It decides what is in
// every pane, so it sits beside the screen's name as part of the heading,
// not as a small control above one pane.
export type ScopeBuilding = { id: string; name: string; site?: string | null };

export function BuildingScope({
  title,
  value,
  buildings,
  onChange,
  counts,
  children,
}: {
  title: string;
  value: string;
  buildings: ScopeBuilding[];
  onChange: (id: string) => void;
  counts?: Record<string, number>; // 0.38.1: a number to say beside each building that has one, such as how much is waiting in it
  children?: React.ReactNode; // what else belongs on the heading line, at the right
}) {
  return (
    <div className="scope-head">
      <h1>{title}</h1>
      <label className={"scope-pick" + (value ? " chosen" : "")} data-tip="the building this screen shows: everything below is this building's">
        <span>Building</span>
        <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="building shown">
          <option value="">All buildings</option>
          {buildings.map((b) => (
            <option key={b.id} value={b.id}>
              {b.site ? `${b.site} › ${b.name}` : b.name}
              {counts?.[b.id] ? ` (${counts[b.id].toLocaleString()})` : ""}
            </option>
          ))}
        </select>
      </label>
      {children ? <div className="scope-extra">{children}</div> : null}
    </div>
  );
}
