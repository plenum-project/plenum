import { utc } from "./api";

// A link that opens Trends on one point: the last 7 days, or around a
// stretch of time (a finding, say) with room either side.
export function trendsLink(point: string, around?: { start: string; end: string | null }): string {
  if (!around) return `/trends?points=${point}&range=7d`;
  const iso = (t: number) => new Date(t).toISOString().replace(/\.\d+Z$/, "Z");
  const a = utc(around.start).getTime();
  const b = around.end ? utc(around.end).getTime() : Date.now();
  const pad = Math.max((b - a) * 0.5, 6 * 3600_000);
  return `/trends?points=${point}&start=${encodeURIComponent(iso(a - pad))}&end=${encodeURIComponent(iso(Math.min(b + pad, Date.now())))}`;
}
