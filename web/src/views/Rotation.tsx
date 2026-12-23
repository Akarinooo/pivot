import { useMemo, useState } from "react";
import { motion } from "motion/react";
import { ArrowRight } from "@phosphor-icons/react";
import { useApi, type Rotation as R } from "../api";
import { Delta, ErrorState, Panel, Pills, Skeleton, easeOut } from "../ui";
import { PriceChart } from "../PriceChart";

type Period = "6mo" | "1y" | "2y";

export function Rotation() {
  const [period, setPeriod] = useState<Period>("1y");
  const [src, setSrc] = useState("AI / Semis");
  const [dst, setDst] = useState("Cloud Software");
  const { data, error, reload } = useApi<R>(`/rotation?period=${period}&src=${encodeURIComponent(src)}&dst=${encodeURIComponent(dst)}`);
  const ratio = useMemo(() => data?.ratio.map((p) => ({ t: p.t, v: p.v })) ?? [], [data]);

  if (error) return <ErrorState message={error} onRetry={reload} />;

  return (
    <div className="grid gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl font-semibold tracking-tight">Where money is moving</h2>
        <Pills id="rot-period" options={["6mo", "1y", "2y"] as Period[]} value={period} onChange={setPeriod} />
      </div>

      <div className="grid items-start gap-5 xl:grid-cols-[1.1fr_1fr]">
        <Panel>
          <h3 className="font-semibold">Rotation map</h3>
          <p className="mt-1 text-sm text-dim">Right = beating SPY this month. Up = more money trading than usual.</p>
          {data ? <Quadrant rows={data.table} /> : <Skeleton className="mt-4 aspect-square" />}
        </Panel>
        <Panel delay={0.08} className="p-0">
          <div className="flex items-baseline justify-between px-5 pt-5">
            <h3 className="font-semibold">Themes</h3>
            <span className="text-xs text-faint">Click a row to compare below</span>
          </div>
          <div className="grid grid-cols-[1.4fr_repeat(3,1fr)] gap-2 px-5 pt-3 pb-2 text-xs text-faint">
            <span>Theme</span><span className="text-right">1M</span><span className="text-right">vs SPY</span><span className="text-right">Flow</span>
          </div>
          {!data ? <div className="grid gap-2 px-5 pb-5">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-10" />)}</div> : (
            <ul className="px-2 pb-3">
              {data.table.map((r, i) => {
                const active = r.Theme === dst;
                return (
                  <motion.li key={r.Theme} layout initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: i * 0.04, duration: 0.45, ease: easeOut }}>
                    <button type="button" onClick={() => { if (r.Theme === src) setSrc(dst); setDst(r.Theme); }}
                      className={`grid w-full grid-cols-[1.4fr_repeat(3,1fr)] items-center gap-2 rounded-xl px-3 py-2.5 text-left text-sm transition-colors ${active ? "bg-accent/[0.08] ring-1 ring-accent/25" : "hover:bg-white/[0.035]"}`}>
                      <span><span className="font-medium">{r.Theme}</span><span className="block text-xs text-faint">{r.Rotation}</span></span>
                      <span className="text-right"><Delta v={r["1M %"]} /></span>
                      <span className="text-right"><Delta v={r["RS vs SPY (1M)"]} /></span>
                      <span className="text-right"><Delta v={r["Flow proxy"]} /></span>
                    </button>
                  </motion.li>
                );
              })}
            </ul>
          )}
        </Panel>
      </div>

      <Panel delay={0.14}>
        <div className="flex flex-wrap items-center gap-3">
          <select value={src} onChange={(e) => { const v = e.target.value; if (v === dst) setDst(src); setSrc(v); }} aria-label="From theme" className="rounded-full border border-line bg-raised px-3 py-1.5 text-sm">
            {(data?.themes ?? [src]).map((t) => <option key={t}>{t}</option>)}
          </select>
          <ArrowRight size={16} className="text-accent" />
          <select value={dst} onChange={(e) => { const v = e.target.value; if (v === src) setSrc(dst); setDst(v); }} aria-label="To theme" className="rounded-full border border-line bg-raised px-3 py-1.5 text-sm">
            {(data?.themes ?? [dst]).map((t) => <option key={t}>{t}</option>)}
          </select>
        </div>
        <p className="mt-2 text-sm text-dim">Rising line ({period} window) means {dst} is outperforming {src}, a sign money is moving toward {dst}.</p>
        <div className="mt-4">{data ? <PriceChart main={ratio} up={(ratio.at(-1)?.v ?? 1) >= 1} height={260} /> : <Skeleton className="h-[260px]" />}</div>
      </Panel>
    </div>
  );
}

/** Flip labels near the right edge and nudge overlapping ones apart vertically. */
function placeLabels<T extends { x: number; y: number; r: Record<string, any> }>(pts: T[], W: number) {
  const span = (x: number, anchor: string, text: string) => {
    const w = text.length * 6.3 + 4; // ~11px Geist
    return anchor === "end" ? [x - 9 - w, x - 9] : [x + 9, x + 9 + w];
  };
  const placed: (T & { ly: number; anchor: "start" | "end"; x0: number; x1: number; hidden: boolean })[] = [];
  [...pts].sort((a, b) => a.y - b.y).forEach((p) => {
    const anchor = p.x > W - 120 ? "end" : "start";
    const [x0, x1] = span(p.x, anchor, p.r.Theme);
    const ly = p.y;
    // a label that would overlap stays hidden until hover (the table lists every theme)
    const hidden = placed.some((q) => !q.hidden && Math.abs(q.ly - ly) < 13 && x0 < q.x1 && q.x0 < x1);
    placed.push({ ...p, ly, anchor, x0, x1, hidden });
  });
  return placed;
}

function Quadrant({ rows }: { rows: R["table"] }) {
  const xs = rows.map((r) => r["RS vs SPY (1M)"] as number), ys = rows.map((r) => r["Flow proxy"] as number);
  const xm = Math.max(0.02, ...xs.map(Math.abs)) * 1.25, ym = Math.max(0.05, ...ys.map(Math.abs)) * 1.25;
  const W = 400, H = 340, P = 24;
  const sx = (v: number) => P + ((v + xm) / (2 * xm)) * (W - 2 * P);
  const sy = (v: number) => H - P - ((v + ym) / (2 * ym)) * (H - 2 * P);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="mt-4 w-full" role="img" aria-label="Rotation map of themes">
      <rect x={sx(0)} y={P} width={W - P - sx(0)} height={sy(0) - P} fill="rgb(62 207 142 / 0.05)" />
      <line x1={P} x2={W - P} y1={sy(0)} y2={sy(0)} stroke="rgba(255,255,255,0.12)" />
      <line y1={P} y2={H - P} x1={sx(0)} x2={sx(0)} stroke="rgba(255,255,255,0.12)" />
      <text x={W - P} y={P + 12} textAnchor="end" fontSize="10" fill="#6b7470">Inflow + leading</text>
      <text x={P} y={H - P - 6} fontSize="10" fill="#6b7470">Outflow + lagging</text>
      {placeLabels(rows.map((r) => ({ r, x: sx(r["RS vs SPY (1M)"]), y: sy(r["Flow proxy"]) })), W).map(({ r, x, y, ly, anchor, hidden }, i) => {
        const lead = r["RS vs SPY (1M)"] > 0;
        return (
          <motion.g key={r.Theme} initial={{ opacity: 0, scale: 0 }} animate={{ opacity: 1, scale: 1 }}
            transition={{ type: "spring", stiffness: 180, damping: 16, delay: 0.15 + i * 0.05 }} className="group cursor-default" style={{ transformOrigin: `${x}px ${y}px` }}>
            <title>{`${r.Theme}: ${(r["RS vs SPY (1M)"] * 100).toFixed(1)}% vs SPY, flow ${(r["Flow proxy"] * 100).toFixed(0)}%`}</title>
            <circle cx={x} cy={y} r={14} fill="transparent" />
            <circle cx={x} cy={y} r={5} fill={lead ? "var(--color-accent)" : "#9aa39f"} stroke="var(--color-panel)" strokeWidth={2} />
            <text x={anchor === "end" ? x - 9 : x + 9} y={ly + 4} textAnchor={anchor} fontSize="11" fill="#e8ecea"
              paintOrder="stroke" stroke="var(--color-panel)" strokeWidth={3}
              className={hidden ? "opacity-0 transition-opacity group-hover:opacity-100" : ""}>{r.Theme}</text>
          </motion.g>
        );
      })}
    </svg>
  );
}
