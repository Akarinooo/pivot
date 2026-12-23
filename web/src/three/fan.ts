// Shared by the 3D goal fan and its flat SVG fallback, so both draw the same numbers.

export type FanPoint = { year: number; p10: number; p50: number; p90: number; deposited?: number | null };
export type FanModel = {
  pts: FanPoint[]; years: number; target: number | null; max: number;
  hasDeposited: boolean; yearTicks: { year: number; label: string }[];
};

export const FAN_COLORS = { accent: "#3ecf8e", neutral: "#9aa39f", warn: "#e8b04a", grid: "#ffffff" };

/** S$ in short form for chart labels: S$8,100, S$47k, S$1.2M. */
export function fmtK(v: number) {
  const a = Math.abs(v);
  if (a >= 1e6) return `S$${(a / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 1e4) return `S$${Math.round(a / 1e3)}k`;
  return `S$${Math.round(a).toLocaleString("en-SG")}`;
}

export function fanModel(paths: FanPoint[], target: number | null, compact = false): FanModel | null {
  const pts = [...paths].filter((p) => [p.p10, p.p50, p.p90].every(Number.isFinite)).sort((a, b) => a.year - b.year);
  if (pts.length < 2) return null;
  const years = pts[pts.length - 1].year;
  const hasDeposited = pts.every((p) => typeof p.deposited === "number");
  const max = Math.max(...pts.map((p) => Math.max(p.p90, p.deposited ?? 0)), target ?? 0) * 1.06;
  const step = Math.max(1, Math.ceil(years / (compact ? 3 : 5)));
  const now = new Date().getFullYear();
  const yearTicks = pts.filter((p) => p.year % step === 0).map((p) => ({ year: p.year, label: p.year === 0 ? "Now" : String(now + p.year) }));
  return { pts, years, target: target && target > 0 ? target : null, max, hasDeposited, yearTicks };
}

export function fanSummary(m: FanModel) {
  const end = m.pts[m.pts.length - 1];
  return `Projection over ${m.years} years in today's dollars. Poor outcome ${fmtK(end.p10)}, middle ${fmtK(end.p50)}, good ${fmtK(end.p90)}.`
    + (m.target ? ` Target ${fmtK(m.target)}.` : "");
}
