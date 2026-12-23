import { Component, lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useReducedMotion } from "motion/react";
import { FAN_COLORS, fanModel, fanSummary, fmtK, type FanModel, type FanPoint } from "./fan";

// three.js stays out of the main bundle; the flat chart shows until it arrives
const GoalFan3D = lazy(() => import("./GoalFan3D"));

let webgl: boolean | null = null;
export function hasWebGL() {
  if (webgl == null) {
    try {
      const c = document.createElement("canvas");
      webgl = !!(c.getContext("webgl2") ?? c.getContext("webgl"));
    } catch { webgl = false; }
  }
  return webgl;
}

export class Fallback extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? this.props.fallback : this.props.children; }
}

export function useBox<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [box, setBox] = useState({ w: 0, h: 0, seen: false });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setBox((b) => ({ ...b, w: el.clientWidth, h: el.clientHeight })));
    const io = new IntersectionObserver(([e]) => setBox((b) => ({ ...b, seen: e.isIntersecting })), { rootMargin: "80px" });
    ro.observe(el); io.observe(el);
    return () => { ro.disconnect(); io.disconnect(); };
  }, []);
  return [ref, box] as const;
}

export function usePageVisible() {
  const [v, setV] = useState(() => !document.hidden);
  useEffect(() => {
    const on = () => setV(!document.hidden);
    document.addEventListener("visibilitychange", on);
    return () => document.removeEventListener("visibilitychange", on);
  }, []);
  return v;
}

/** Flat version of the fan: the loading state, and the whole chart without WebGL or with reduced motion. */
function GoalFan2D({ m, w, h }: { m: FanModel; w: number; h: number }) {
  if (w < 40 || h < 40) return null;
  const pad = { l: 8, r: 104, t: 14, b: 24 };
  const x = (yr: number) => pad.l + ((w - pad.l - pad.r) * yr) / m.years;
  const y = (v: number) => h - pad.b - ((h - pad.t - pad.b) * v) / m.max;
  const line = (k: "p10" | "p50" | "p90" | "deposited") => m.pts.map((p, i) => `${i ? "L" : "M"}${x(p.year).toFixed(1)},${y(p[k] as number).toFixed(1)}`).join("");
  const band = `${line("p90")}${[...m.pts].reverse().map((p) => `L${x(p.year).toFixed(1)},${y(p.p10).toFixed(1)}`).join("")}Z`;
  const end = m.pts[m.pts.length - 1];
  let last = -Infinity;
  const ends = ([["Good", end.p90, false], ["Middle", end.p50, true], ["Poor", end.p10, false]] as const).map(([name, v, mid]) => {
    const py = Math.max(y(v), last + 15); last = py;
    return { name, v, mid, py };
  });
  const { accent, neutral, warn } = FAN_COLORS;
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="absolute inset-0" aria-hidden>
      {m.yearTicks.map((t) => (
        <g key={t.year}>
          <line x1={x(t.year)} x2={x(t.year)} y1={pad.t} y2={h - pad.b} stroke="#fff" strokeOpacity={0.05} />
          <text x={x(t.year)} y={h - 8} textAnchor={t.year === 0 ? "start" : "middle"} fontSize={10} fill="var(--color-faint)" className="num">{t.label}</text>
        </g>
      ))}
      <line x1={pad.l} x2={w - pad.r} y1={h - pad.b} y2={h - pad.b} stroke="#fff" strokeOpacity={0.12} />
      <path d={band} fill={accent} fillOpacity={0.14} />
      <path d={line("p90")} fill="none" stroke={accent} strokeOpacity={0.5} />
      <path d={line("p10")} fill="none" stroke={accent} strokeOpacity={0.4} />
      {m.hasDeposited && <path d={line("deposited")} fill="none" stroke={neutral} strokeDasharray="4 3" />}
      {m.target && (
        <g>
          <line x1={pad.l} x2={w - pad.r} y1={y(m.target)} y2={y(m.target)} stroke={warn} strokeOpacity={0.8} />
          <text x={pad.l} y={y(m.target) - 5} fontSize={11} fill={warn}>Target <tspan className="num">{fmtK(m.target)}</tspan></text>
        </g>
      )}
      <path d={line("p50")} fill="none" stroke="#8cf0c0" strokeWidth={2} strokeLinecap="round" />
      {ends.map((e) => (
        <text key={e.name} x={w - pad.r + 8} y={e.py + 4} fontSize={11}>
          <tspan fill="var(--color-dim)">{e.name}</tspan>
          <tspan dx={6} className="num" fontWeight={500} fill={e.mid ? accent : "var(--color-fg)"}>{fmtK(e.v)}</tspan>
        </text>
      ))}
    </svg>
  );
}

function Key({ children, swatch }: { children: ReactNode; swatch: ReactNode }) {
  return <span className="inline-flex items-center gap-1.5">{swatch}{children}</span>;
}

/** Goal projection: poor / middle / good range by year, in today's dollars. Calm 2D flat by default; 3D optional. */
export function GoalFan({ paths, target }: { paths: FanPoint[]; target: number | null }) {
  const reduce = useReducedMotion();
  const visible = usePageVisible();
  const [ref, box] = useBox<HTMLDivElement>();
  const compact = box.w > 0 && box.w < 440;
  const [ready, setReady] = useState(false);
  const [want3d, setWant3d] = useState<boolean>(() => {
    try { return localStorage.getItem("pivot.3d") === "1"; } catch { return false; }
  });
  const toggle3d = () => setWant3d((v) => {
    const next = !v;
    try { localStorage.setItem("pivot.3d", next ? "1" : "0"); } catch {}
    if (!next) setReady(false);
    return next;
  });
  const m = useMemo(() => fanModel(paths, target, compact), [paths, target, compact]);
  if (!m) return <p className="text-sm text-dim">Not enough data to draw a projection yet.</p>;
  const flat = <GoalFan2D m={m} w={box.w} h={box.h} />;
  const show3d = ready;
  const can3d = !reduce && box.w > 0 && hasWebGL();
  const use3d = want3d && can3d;
  return (
    <figure className="m-0">
      <div ref={ref} role="img" aria-label={fanSummary(m)} className="relative h-[240px] md:h-[360px]">
        {can3d && (
          <button type="button" onClick={toggle3d}
            className="absolute top-0 right-0 z-10 rounded-full border border-line bg-panel/80 px-2.5 py-0.5 text-[11px] text-faint transition-colors hover:text-fg">
            {want3d ? "2D flat" : "3D view"}
          </button>
        )}
        {use3d
          ? (
            <Fallback fallback={flat}>
              {/* the flat chart holds the space until the 3D one has drawn its first frame */}
              {!show3d && flat}
              <Suspense fallback={null}>
                <div className={`absolute inset-0 transition-opacity duration-500 ${show3d ? "opacity-100" : "opacity-0"}`}>
                  <GoalFan3D model={m} active={box.seen && visible} compact={compact} onReady={() => setReady(true)} />
                </div>
              </Suspense>
            </Fallback>
          )
          : flat}
      </div>
      <figcaption className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-dim">
        <Key swatch={<span className="h-2.5 w-4 rounded-sm bg-accent/25 ring-1 ring-accent/40" />}>Range: 8 in 10 outcomes land here</Key>
        <Key swatch={<span className="h-0.5 w-4 rounded bg-[#8cf0c0]" />}>Middle outcome</Key>
        {m.hasDeposited && <Key swatch={<span className="w-4 border-t border-dashed border-dim" />}>Money you put in (today's S$)</Key>}
        {m.target && <Key swatch={<span className="h-0.5 w-4 rounded bg-warn" />}>Your target</Key>}
      </figcaption>
    </figure>
  );
}
