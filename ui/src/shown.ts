// A name with its building in front, where buildings mix (0.45.0): a campus
// loop's members, a list of every building's equipment, the equipment of
// another building at the edge of one building's view. The building's short
// code when it has one, else its name: "225 CH1". Inside one building's view
// names stay bare. The stored name never changes. The server does the same
// in `plenum.ops.shown`.
type Building = { name: string; code?: string | null; curie?: string } | null | undefined;

export function withBuilding(name: string, building: Building): string {
  if (building?.curie === "rec:Site") return name; // a campus loop placed on the site: no building
  const front = (building?.code ?? "").trim() || (building?.name ?? "").trim();
  return front ? `${front} ${name}` : name;
}

// does a list hold things of more than one building?
export function mixes(buildings: ({ id: string } | null | undefined)[]): boolean {
  return new Set(buildings.filter(Boolean).map((b) => b!.id)).size > 1;
}
