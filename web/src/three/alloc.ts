// Shared by the 3D allocation ring and its flat SVG fallback, so both draw the same slices.

export type AllocHolding = { ticker: string; value_sgd: number; weight: number; group: string; pl_sgd: number | null; pl_pct: number | null };
export type AllocGroup = { key: string; label: string; value_sgd: number; weight: number };
export type AllocTarget = { key: string; label: string; weight: number };
export type Allocation = { total_sgd: number; holdings: AllocHolding[]; groups: AllocGroup[]; target: AllocTarget[] };

export const GROUP_COLORS: Record<string, string> = {
  core: "#3ecf8e",   // the accent: the plan's core fund
  funds: "#38bdf8",
  dips: "#a78bfa",
  stocks: "#f472b6",
  cash: "#9aa39f",
};

export type Arc = { key: string; a0: number; a1: number; color: string };
const GAP = 0.012; // radians between slices

/** Start/end angles for weights that sum to ~1, clockwise from 12 o'clock, with a small gap. */
export function arcs<T extends { weight: number }>(items: T[], color: (x: T, i: number) => string, key: (x: T) => string): (Arc & { item: T })[] {
  const total = items.reduce((s, x) => s + x.weight, 0) || 1;
  let a = 0;
  return items.map((x, i) => {
    const span = (x.weight / total) * Math.PI * 2;
    const gap = Math.min(GAP, span / 4);
    const out = { key: key(x), a0: a + gap / 2, a1: a + span - gap / 2, color: color(x, i), item: x };
    a += span;
    return out;
  });
}

/** Holdings take their group's colour, a little lighter for each further holding in the same group. */
export function holdingColor(h: AllocHolding, all: AllocHolding[]) {
  const base = GROUP_COLORS[h.group] ?? "#9aa39f";
  const n = all.filter((x) => x.group === h.group).indexOf(h);
  return mix(base, "#ffffff", Math.min(0.45, n * 0.14));
}

export function mix(a: string, b: string, t: number) {
  const p = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const [x, y] = [p(a), p(b)];
  return `#${x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, "0")).join("")}`;
}

export const pct = (w: number) => `${(w * 100).toFixed(w < 0.1 ? 1 : 0)}%`;

export function summary(a: Allocation) {
  return "Your money now: " + a.groups.map((g) => `${g.label} ${pct(g.weight)}`).join(", ") +
    ". Plan mix: " + a.target.map((t) => `${t.label} ${pct(t.weight)}`).join(", ") + ".";
}
