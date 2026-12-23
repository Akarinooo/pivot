import { useEffect, useRef, type PointerEvent, type ReactNode } from "react";
import { animate, motion, useMotionValue, useReducedMotion, useSpring, useTransform } from "motion/react";
import { CheckCircle, Minus, Plus, TrendDown, WarningCircle } from "@phosphor-icons/react";
import type { Position } from "./api";

export const spring = { type: "spring" as const, stiffness: 320, damping: 30 };
export const easeOut = [0.16, 1, 0.3, 1] as const;

/** Number that tweens smoothly to its new value; starts at its initial value so tab revisits never count up from 0. */
export function AnimatedNumber({ value, format, className }: { value: number; format: (v: number) => string; className?: string }) {
  const reduce = useReducedMotion();
  const mv = useMotionValue(value);
  const text = useTransform(mv, (v) => format(v));
  useEffect(() => {
    if (reduce) { mv.set(value); return; }
    const c = animate(mv, value, { duration: 0.45, ease: easeOut });
    return () => c.stop();
  }, [value, reduce, mv]);
  return <motion.span className={`num ${className ?? ""}`}>{text}</motion.span>;
}

/** Brief tint when a live price changes, so the eye catches movement. */
export function FlashPrice({ value, digits = 2 }: { value: number | null | undefined; digits?: number }) {
  const prev = useRef(value);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el && value != null && prev.current != null && Number.isFinite(value) && value !== prev.current) {
      const up = value > prev.current;
      el.animate(
        [{ backgroundColor: up ? "rgb(62 207 142 / .25)" : "rgb(240 97 109 / .25)" }, { backgroundColor: "transparent" }],
        { duration: 900, easing: "ease-out" },
      );
    }
    prev.current = value;
  }, [value]);
  if (value == null || !Number.isFinite(value)) return <span className="num text-faint">-</span>;
  return <span ref={ref} className="num rounded px-1 -mx-1">{value.toFixed(digits)}</span>;
}

export function Sparkline({ data, up, w = 112, h = 32 }: { data: number[]; up: boolean; w?: number; h?: number }) {
  if (data.length < 2) return <div style={{ width: w, height: h }} />;
  const min = Math.min(...data), max = Math.max(...data), span = max - min || 1;
  const pts = data.map((v, i) => [(i / (data.length - 1)) * w, h - 2 - ((v - min) / span) * (h - 4)]);
  const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const color = up ? "var(--color-accent)" : "var(--color-down)";
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden>
      <path d={d} fill="none" stroke={color} strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** A weak trend alone asks for nothing, so it reads "Hold"; only a size limit is worth acting on. */
export const actionLabel = (p: Pick<Partial<Position>, "action">) => (p.action === "Review" ? "Hold" : p.action);

/** Price-trend label. Weak and mixed trends stay grey: Pivot's own test found them no better than a coin flip, so they
 *  must not look like something to act on. */
export function SignalBadge({ signal }: { signal: Position["signal"] }) {
  const map = {
    ADD: { cls: "bg-accent/12 text-accent ring-accent/25", Icon: Plus, label: "Add — info" },
    HOLD: { cls: "bg-accent/12 text-accent ring-accent/25", Icon: CheckCircle, label: "On track" },
    WATCH: { cls: "bg-white/[0.04] text-dim ring-line", Icon: Minus, label: "Mixed trend" },
    "TRIM / EXIT": { cls: "bg-white/[0.04] text-dim ring-line", Icon: TrendDown, label: "Weak trend" },
  }[signal];
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-medium ring-1 ${map.cls}`}>
      <map.Icon size={12} weight="bold" /> {map.label}
    </span>
  );
}

const GRADES = {
  A: { cls: "bg-accent text-accent-ink ring-accent", tip: "A: established. Tested over a long history and it held up." },
  B: { cls: "bg-accent/12 text-accent ring-accent/25", tip: "B: supported. The evidence leans this way, with caveats." },
  C: { cls: "bg-warn/12 text-warn ring-warn/25", tip: "C: on trial. Too little evidence yet to rely on it." },
  D: { cls: "bg-white/[0.04] text-faint ring-line", tip: "D: unproven. No test backs this so far." },
};

/** Evidence grade for a rule or suggestion; the letter always shows, colour is secondary. */
export function GradeBadge({ grade, title }: { grade: "A" | "B" | "C" | "D" | null; title?: string }) {
  const g = grade ? GRADES[grade] : null;
  const tip = title ?? (g ? g.tip : "Not graded yet: not enough history.");
  return (
    <span title={tip} aria-label={`Evidence grade ${grade ?? "not available"}. ${tip}`}
      className={`num inline-grid size-5 shrink-0 cursor-help place-items-center rounded-md text-[11px] font-semibold ring-1 ${g ? g.cls : "bg-white/[0.04] text-faint ring-line"}`}>
      {grade ?? "–"}
    </span>
  );
}

export function Delta({ v, className = "" }: { v: number | null | undefined; className?: string }) {
  if (v == null || !Number.isFinite(v)) return <span className="text-faint">-</span>;
  return <span className={`num ${v >= 0 ? "text-accent" : "text-down"} ${className}`}>{v >= 0 ? "+" : "-"}{Math.abs(v * 100).toFixed(1)}%</span>;
}

const tiltSpring = { stiffness: 220, damping: 22, mass: 0.6 };

/** Panel: a quiet card with a static border. `tilt` adds a small pointer-driven perspective tilt (mouse only). */
export function Panel({ children, className = "", delay = 0, tilt = false }: { children: ReactNode; className?: string; delay?: number; tilt?: boolean }) {
  const reduce = useReducedMotion();
  const rx = useSpring(0, tiltSpring), ry = useSpring(0, tiltSpring);
  const on = tilt && !reduce;
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse") return;
    const r = e.currentTarget.getBoundingClientRect();
    const max = Math.min(TILT_MAX, 1800 / r.width);  // wide cards tilt less, so their edges move about the same
    ry.set(((e.clientX - r.left) / r.width - 0.5) * 2 * max);
    rx.set(-((e.clientY - r.top) / r.height - 0.5) * 2 * max);
  };
  const reset = () => { rx.set(0); ry.set(0); };
  return (
    <motion.div
      onPointerMove={on ? onMove : undefined} onPointerLeave={on ? reset : undefined}
      style={on ? { rotateX: rx, rotateY: ry, transformPerspective: 1100 } : undefined}
      initial={{ opacity: 0, y: 7 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.24, delay: Math.min(delay, 0.12), ease: easeOut }}
      className={`card rounded-2xl border border-line p-5 ${className}`}>
      {children}
    </motion.div>
  );
}
const TILT_MAX = 4;

export function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`shimmer rounded-xl ${className}`} />;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="flex flex-col items-start gap-3 rounded-2xl border border-down/25 bg-down/5 p-5 text-sm">
      <div className="flex items-center gap-2 text-down"><WarningCircle size={18} /> Couldn't load this</div>
      <p className="text-dim">{message}</p>
      {onRetry && <Button variant="ghost" onClick={onRetry}>Try again</Button>}
    </div>
  );
}

export function Button({ children, onClick, variant = "primary", disabled, className = "" }: {
  children: ReactNode; onClick?: () => void; variant?: "primary" | "ghost"; disabled?: boolean; className?: string;
}) {
  const base = "inline-flex items-center gap-2 whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium transition-[transform,background-color] duration-200 active:scale-[0.97] disabled:opacity-40 disabled:pointer-events-none";
  const v = variant === "primary"
    ? "bg-accent text-accent-ink hover:bg-[#5ad9a0]"
    : "border border-line text-fg hover:bg-white/5";
  return <motion.button whileHover={{ y: -1 }} onClick={onClick} disabled={disabled} className={`${base} ${v} ${className}`}>{children}</motion.button>;
}

/** Pill selector with a sliding active indicator. */
export function Pills<T extends string>({ options, value, onChange, id, render }: {
  options: T[]; value: T; onChange: (v: T) => void; id: string; render?: (v: T) => ReactNode;
}) {
  return (
    <div className="flex flex-wrap gap-1 rounded-full border border-line bg-panel p-1">
      {options.map((o) => (
        <button key={o} onClick={() => onChange(o)}
          className={`relative rounded-full px-3 py-1.5 text-sm transition-colors ${o === value ? "text-accent-ink" : "text-dim hover:text-fg"}`}>
          {o === value && <motion.span layoutId={`pill-${id}`} transition={spring} className="absolute inset-0 rounded-full bg-accent" />}
          <span className="relative">{render ? render(o) : o}</span>
        </button>
      ))}
    </div>
  );
}

export const stagger = {
  parent: { hidden: {}, show: { transition: { staggerChildren: 0.025 } } },
  child: { hidden: { opacity: 0, y: 8 }, show: { opacity: 1, y: 0, transition: { duration: 0.24, ease: easeOut } } },
};
