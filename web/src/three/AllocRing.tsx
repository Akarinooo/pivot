import { lazy, Suspense, useMemo, useRef, useState } from "react";
import { useReducedMotion } from "motion/react";
import { fmtSGD } from "../api";
import { Fallback, hasWebGL, useBox, usePageVisible } from "./GoalFan";
import { arcs, GROUP_COLORS, holdingColor, pct, summary, type Allocation } from "./alloc";

const AllocRing3D = lazy(() => import("./AllocRing3D"));

function arcPath(cx: number, cy: number, r0: number, r1: number, a0: number, a1: number) {
  const p = (r: number, a: number) => `${(cx + Math.sin(a) * r).toFixed(2)},${(cy - Math.cos(a) * r).toFixed(2)}`;
  const big = a1 - a0 > Math.PI ? 1 : 0;
  return `M${p(r1, a0)}A${r1},${r1} 0 ${big} 1 ${p(r1, a1)}L${p(r0, a1)}A${r0},${r0} 0 ${big} 0 ${p(r0, a0)}Z`;
}

/** Flat version: the loading state, and the whole chart without WebGL or with reduced motion. */
function Ring2D({ a, w, h, hover, setHover }: { a: Allocation; w: number; h: number; hover: string | null; setHover: (k: string | null) => void }) {
  if (w < 40 || h < 40) return null;
  const R = Math.min(w, h) / 2 - 8, cx = w / 2, cy = h / 2;
  const on = (key: string, group: string) => hover == null || hover === key || hover === `g:${group}`;
  return (
    <svg width={w} height={h} className="absolute inset-0" aria-hidden onPointerLeave={() => setHover(null)}>
      {arcs(a.target, (t) => GROUP_COLORS[t.key] ?? "#9aa39f", (t) => `t:${t.key}`).map((s) => (
        <path key={s.key} d={arcPath(cx, cy, R * 0.97, R, s.a0, s.a1)} fill={s.color} opacity={0.9} />
      ))}
      {arcs(a.holdings, (x) => holdingColor(x, a.holdings), (x) => x.ticker).map((s) => (
        <path key={s.key} d={arcPath(cx, cy, R * 0.6, R * 0.9, s.a0, s.a1)} fill={s.color} opacity={on(s.key, s.item.group) ? 0.92 : 0.22}
          className="cursor-pointer transition-opacity duration-150"
          onPointerEnter={() => setHover(s.key)} onPointerDown={() => setHover(s.key)} />
      ))}
      {arcs(a.groups, (g) => GROUP_COLORS[g.key] ?? "#9aa39f", (g) => `g:${g.key}`).map((s) => (
        <path key={s.key} d={arcPath(cx, cy, R * 0.36, R * 0.56, s.a0, s.a1)} fill={s.color} opacity={hover == null || hover === s.key ? 0.78 : 0.22}
          className="cursor-pointer transition-opacity duration-150"
          onPointerEnter={() => setHover(s.key)} onPointerDown={() => setHover(s.key)} />
      ))}
    </svg>
  );
}

function Readout({ a, hover }: { a: Allocation; hover: string | null }) {
  const h = hover && !hover.startsWith("g:") ? a.holdings.find((x) => x.ticker === hover) : null;
  const g = hover?.startsWith("g:") ? a.groups.find((x) => `g:${x.key}` === hover) : null;
  if (h) return (
    <>
      <span className="block text-sm font-semibold tracking-tight">{h.ticker.replace(".SI", "")}</span>
      <span className="num block text-lg font-medium">{fmtSGD(h.value_sgd)}</span>
      <span className="num block text-xs text-dim">{pct(h.weight)} of your money</span>
      {h.pl_sgd != null && (
        <span className={`num block text-xs ${h.pl_sgd < 0 ? "text-down" : "text-accent"}`}>
          {h.pl_sgd < 0 ? "-" : "+"}{fmtSGD(Math.abs(h.pl_sgd))}{h.pl_pct != null && ` (${h.pl_pct < 0 ? "" : "+"}${(h.pl_pct * 100).toFixed(1)}%)`}
        </span>
      )}
    </>
  );
  if (g) return (
    <>
      <span className="block text-xs text-dim">{g.label}</span>
      <span className="num block text-lg font-medium">{fmtSGD(g.value_sgd)}</span>
      <span className="num block text-xs text-dim">{pct(g.weight)}</span>
    </>
  );
  return (
    <>
      <span className="block text-[11px] uppercase tracking-[0.14em] text-faint">Total</span>
      <span className="num block text-lg font-medium">{fmtSGD(a.total_sgd)}</span>
    </>
  );
}

/** Where your money sits now: holdings (outer ring), groups (inner ring) and the plan's mix (thin outer band). */
export function AllocRing({ data }: { data: Allocation }) {
  const reduce = useReducedMotion();
  const visible = usePageVisible();
  const [ref, box] = useBox<HTMLDivElement>();
  const [ready, setReady] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const [want3d, setWant3d] = useState<boolean>(() => {
    try { return localStorage.getItem("pivot.3d") === "1"; } catch { return false; }
  });
  const toggle3d = () => setWant3d((v) => {
    const next = !v;
    try { localStorage.setItem("pivot.3d", next ? "1" : "0"); } catch {}
    if (!next) setReady(false);
    return next;
  });
  const center = useRef<HTMLDivElement | null>(null);
  const label = useMemo(() => summary(data), [data]);
  const can3d = !reduce && box.w > 0 && hasWebGL();
  const use3d = want3d && can3d;
  const flat = <Ring2D a={data} w={box.w} h={box.h} hover={hover} setHover={setHover} />;
  const actual = (key: string) => data.groups.find((g) => g.key === key)?.weight ?? 0;

  return (
    <figure className="m-0">
      <div ref={ref} role="img" aria-label={label} className="relative h-[260px] md:h-[330px]">
        {can3d && (
          <button type="button" onClick={toggle3d}
            className="absolute top-0 right-0 z-10 rounded-full border border-line bg-panel/80 px-2.5 py-0.5 text-[11px] text-faint transition-colors hover:text-fg">
            {want3d ? "2D flat" : "3D view"}
          </button>
        )}
        {use3d ? (
          <Fallback fallback={flat}>
            {!ready && flat}
            <Suspense fallback={null}>
              <div className={`absolute inset-0 transition-opacity duration-500 ${ready ? "opacity-100" : "opacity-0"}`}>
                <AllocRing3D data={data} active={box.seen && visible} hover={hover} setHover={setHover} spin={!reduce}
                  centerRef={center} onReady={() => setReady(true)} />
              </div>
            </Suspense>
          </Fallback>
        ) : flat}
        <div ref={use3d && ready ? center : undefined} aria-hidden
          className={`pointer-events-none absolute text-center leading-tight ${use3d && ready ? "top-0 left-0 opacity-0" : "top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2"}`}>
          <span className="block rounded-xl bg-ink/55 px-3 py-1.5 backdrop-blur-sm"><Readout a={data} hover={hover} /></span>
        </div>
      </div>
      <figcaption className="mt-3 grid gap-1 text-xs 2xl:grid-cols-2">
        {data.groups.map((g) => {
          const t = data.target.find((x) => x.key === g.key);
          return (
            <button key={g.key} type="button" onMouseEnter={() => setHover(`g:${g.key}`)} onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(`g:${g.key}`)} onBlur={() => setHover(null)}
              className={`flex items-center gap-2 rounded-lg px-2 py-1 text-left transition-colors hover:bg-white/[0.04] ${hover === `g:${g.key}` ? "bg-white/[0.05]" : ""}`}>
              <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: GROUP_COLORS[g.key], boxShadow: `0 0 8px ${GROUP_COLORS[g.key]}` }} />
              <span className="min-w-0 flex-1 truncate text-dim">{g.label}</span>
              <span className="num text-fg">{pct(g.weight)}</span>
              {t && <span className="num text-faint">new money {pct(t.weight)}</span>}
            </button>
          );
        })}
        {data.target.filter((t) => !actual(t.key)).map((t) => (
          <span key={t.key} className="flex items-center gap-2 px-2 py-1">
            <span className="h-2.5 w-2.5 shrink-0 rounded-full ring-1" style={{ borderColor: GROUP_COLORS[t.key], boxShadow: `inset 0 0 0 1px ${GROUP_COLORS[t.key]}` }} />
            <span className="min-w-0 flex-1 truncate text-dim">{t.label}</span>
            <span className="num text-fg">0%</span>
            <span className="num text-faint">new money {pct(t.weight)}</span>
          </span>
        ))}
      </figcaption>
      <p className="mt-2 text-[11px] text-faint">Outer ring: current holdings. Inner ring: groups. Thin outer band: how each new monthly deposit is split (not a portfolio target). Hover or tap a slice for details.</p>
    </figure>
  );
}
