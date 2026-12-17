/** A building's code, said as one (0.43.1): a bare number beside a name
 * says nothing about what it is. The code is what the building's spatial
 * source (its space inventory) calls it: Data integration, Identifiers. */
export function BuildingCode({ code, className = "muted" }: { code?: string | null; className?: string }) {
  if (!code) return null;
  return (
    <span className={className} data-tip="the building's code: what its space inventory calls it">
      code {code}
    </span>
  );
}
