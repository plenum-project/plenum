import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import { can, useMe } from "../auth";
import { BuildingScope } from "../BuildingScope";
import NeedsAttention, { attentionFrom } from "../NeedsAttention";

// Point check (0.46.1): what wants a person on the points once they are
// integrated, for the building chosen at the top: wrong type, setpoint not
// matched, no unit. The list itself is NeedsAttention, which sat above the
// Points table of Data integration from 0.45.3 to 0.46.0; it has its own
// page under Point data now, beside Trends. A link may name the building
// (?building=, empty for every building) and the part to open
// (?attention=type|setpoint|unit|matched|left).

const SCOPE_KEY = "plenum.pointcheck.building";

export default function PointCheck() {
  const me = useMe();
  const canEdit = can(me, "operator");
  const [params] = useSearchParams();
  // the building Data integration was showing, the first time this page opens
  const [scope, setScope] = useState<string>(
    () => params.get("building") ?? localStorage.getItem(SCOPE_KEY) ?? localStorage.getItem("plenum.integration.building") ?? "",
  );
  const [buildings, setBuildings] = useState<{ id: string; name: string; site: string }[]>([]);
  const open = attentionFrom(params.get("attention"));

  useEffect(() => {
    api
      .tree(undefined, 1, false)
      .then((r) => {
        const out: { id: string; name: string; site: string }[] = [];
        for (const site of r.roots) for (const b of site.children) if (b.kind === "location") out.push({ id: b.id, name: b.name, site: site.name });
        setBuildings(out);
        // a building that is gone: every building
        setScope((s) => (s && !out.some((b) => b.id === s) ? "" : s));
      })
      .catch(() => {});
  }, []);
  useEffect(() => {
    localStorage.setItem(SCOPE_KEY, scope);
  }, [scope]);

  return (
    <div className="page-fill">
      <BuildingScope title="Point check" value={scope} buildings={buildings} onChange={setScope} />
      <div className="panel point-check">
        <NeedsAttention building={scope} edit={canEdit} open={open} page />
      </div>
    </div>
  );
}
