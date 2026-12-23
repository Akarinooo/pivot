import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { motion, MotionConfig } from "motion/react";
import { ArrowClockwise, ChartPieSlice, Flask, MagnifyingGlass, PiggyBank, Sun, Warning } from "@phosphor-icons/react";
import { api, prefetchApi, revalidateApi, useApi, useLiveQuotes, useLiveStream, type Portfolio, type Status } from "./api";
import { Skeleton, easeOut } from "./ui";
import { Today, type TodayNavOpts } from "./views/Today";
import { Palette } from "./Palette";
import type { ResearchTab } from "./views/Research";

// Every screen except the home view loads lazily, and preloads on nav hover/focus
const loadOverview = () => import("./views/Overview");
const loadPlan = () => import("./views/Plan");
const loadEvidence = () => import("./views/Evidence");
const loadResearch = () => import("./views/Research");

const Overview = lazy(() => loadOverview().then((m) => ({ default: m.Overview })));
const Plan = lazy(() => loadPlan().then((m) => ({ default: m.Plan })));
const Evidence = lazy(() => loadEvidence().then((m) => ({ default: m.Evidence })));
const Research = lazy(() => loadResearch().then((m) => ({ default: m.Research })));

type View = "today" | "portfolio" | "plan" | "evidence" | "research";
const NAV: { id: View; label: string; Icon: typeof ChartPieSlice }[] = [
  { id: "today", label: "Today", Icon: Sun },
  { id: "portfolio", label: "Portfolio", Icon: ChartPieSlice },
  { id: "plan", label: "Plan", Icon: PiggyBank },
  { id: "evidence", label: "Evidence", Icon: Flask },
  { id: "research", label: "Research", Icon: MagnifyingGlass },
];

function preloadView(id: View) {
  if (id === "today") { prefetchApi("/today"); return; }
  if (id === "portfolio") { void loadOverview(); prefetchApi("/portfolio"); prefetchApi("/exposure"); return; }
  if (id === "plan") { void loadPlan(); prefetchApi("/plan"); prefetchApi("/policy"); return; }
  if (id === "evidence") { void loadEvidence(); prefetchApi("/lookthrough"); prefetchApi("/returns"); return; }
  if (id === "research") { void loadResearch(); prefetchApi("/calendar"); }
}

export default function App() {
  const [view, setView] = useState<View>("today");
  const [ticker, setTicker] = useState<string | null>(null);
  const [drawerTicker, setDrawerTicker] = useState<string | null>(null);
  const [planTabReq, setPlanTabReq] = useState<{ tab: "month" | "policy" | "history"; seq: number } | null>(null);
  const [tab, setTab] = useState<ResearchTab>("report");
  const [search, setSearch] = useState(false);
  const status = useApi<Status>("/status");
  const pf = useApi<Portfolio>("/portfolio");
  const connected = useLiveStream(!!pf.data, status.data?.live);
  const [spin, setSpin] = useState(false);
  const mountedAt = useRef(Date.now());
  const refreshingRef = useRef(false);
  const hiddenAtRef = useRef<number | null>(null);

  useEffect(() => { window.scrollTo({ top: 0 }); }, [view]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setSearch((s) => !s); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Auto-sync when returning to Pivot after >20s away (e.g. after placing a trade in moomoo)
  useEffect(() => {
    const onHide = () => { hiddenAtRef.current = Date.now(); };
    const onShow = () => {
      if (document.visibilityState === "hidden") { onHide(); return; }
      const awayMs = hiddenAtRef.current ? Date.now() - hiddenAtRef.current : 0;
      hiddenAtRef.current = null;
      if (awayMs > 20_000 && !refreshingRef.current) {
        revalidateApi(true);
      }
    };
    window.addEventListener("blur", onHide);
    window.addEventListener("focus", onShow);
    document.addEventListener("visibilitychange", onShow);
    return () => {
      window.removeEventListener("blur", onHide);
      window.removeEventListener("focus", onShow);
      document.removeEventListener("visibilitychange", onShow);
    };
  }, []);

  // Poll quickly for the first minute when OpenD is still starting so Pivot upgrades seamlessly
  useEffect(() => {
    if (status.data?.live !== false) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const check = async () => {
      const s = await api<Status>("/status").catch(() => null);
      if (!alive) return;
      if (s?.live) {
        revalidateApi();
        return;
      }
      const fast = Date.now() - mountedAt.current < 60_000;
      timer = setTimeout(check, fast ? 4000 : 15000);
    };
    timer = setTimeout(check, 3500);
    return () => { alive = false; clearTimeout(timer); };
  }, [status.data?.live]);

  const go = useCallback((v: "report" | "switch", t: string) => {
    setTicker(t); setTab(v === "report" ? "report" : "replace"); setView("research");
  }, []);
  const open = useCallback((v: View, opts?: string | TodayNavOpts) => {
    const o: TodayNavOpts = typeof opts === "string" ? { ticker: opts } : (opts ?? {});
    if (v === "research" && o.ticker) { setTicker(o.ticker); setTab("report"); }
    if (v === "portfolio" && o.ticker) setDrawerTicker(o.ticker);
    if (v === "plan" && o.planTab) setPlanTabReq((prev) => ({ tab: o.planTab!, seq: (prev?.seq ?? 0) + 1 }));
    setView(v);
  }, []);
  const refresh = async () => {
    if (refreshingRef.current) return;
    refreshingRef.current = true;
    setSpin(true);
    try {
      await api("/refresh", { method: "POST" }).catch(() => {});
      revalidateApi();
    } finally {
      setTimeout(() => { refreshingRef.current = false; setSpin(false); }, 800);
    }
  };

  const live = status.data?.live ?? true;

  return (
    <MotionConfig reducedMotion="user">
      <div className="min-h-[100dvh] lg:grid lg:grid-cols-[220px_1fr]">
        <aside className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-ink/90 backdrop-blur lg:sticky lg:top-0 lg:h-[100dvh] lg:border-t-0 lg:border-r">
          <div className="hidden items-center gap-2.5 px-5 pt-6 pb-8 lg:flex">
            <span className="grid size-8 place-items-center rounded-lg bg-accent text-sm font-bold text-accent-ink shadow-[0_0_20px_rgb(62_207_142/0.22)]">P</span>
            <span className="text-[15px] font-semibold tracking-tight">Pivot</span>
          </div>
          <nav aria-label="Screens" className="flex justify-around px-1 py-2 lg:flex-col lg:gap-1 lg:px-3 lg:py-0">
            {NAV.map(({ id, label, Icon }) => (
              <button key={id} onClick={() => setView(id)} onMouseEnter={() => preloadView(id)} onFocus={() => preloadView(id)}
                aria-current={view === id ? "page" : undefined}
                className={`relative flex flex-col items-center gap-1 rounded-xl px-2 py-2 text-[11px] outline-none transition-colors focus-visible:ring-2 focus-visible:ring-accent/60 lg:flex-row lg:gap-3 lg:px-3 lg:text-sm ${view === id ? "text-fg" : "text-dim hover:text-fg"}`}>
                {view === id && <motion.span layoutId="nav-active" className="absolute inset-0 rounded-xl bg-white/[0.065]" transition={{ type: "spring", stiffness: 380, damping: 32 }} />}
                <Icon size={20} weight={view === id ? "fill" : "regular"} className={`relative transition-colors ${view === id ? "text-accent" : ""}`} />
                <span className="relative">{label}</span>
              </button>
            ))}
          </nav>
          {status.data && (
            <div className="absolute bottom-6 hidden px-5 text-xs text-faint lg:block">
              <p className="flex items-center gap-2">
                {status.data.live && connected && <span className="size-2 rounded-full bg-accent shadow-[0_0_8px_var(--color-accent)]" />}
                {status.data.live ? (connected ? "Live from moomoo" : "Reconnecting...") : "Sample portfolio"}
              </p>
            </div>
          )}
        </aside>

        <div className="min-w-0 pb-24 lg:pb-0">
          <header className="sticky top-0 z-20 border-b border-line bg-ink/80 backdrop-blur">
            <div className="flex h-14 items-center gap-3 px-4 md:px-8">
              <h1 className="min-w-0 flex-1 truncate text-[15px] font-medium tracking-tight">{NAV.find((n) => n.id === view)?.label}</h1>
              <button onClick={() => setSearch(true)} className="flex shrink-0 items-center gap-2 rounded-full border border-line px-3 py-1.5 text-sm text-dim transition-colors hover:bg-white/5 hover:text-fg">
                <MagnifyingGlass size={15} /> <span className="hidden sm:inline">Search</span>
                <kbd className="hidden rounded border border-line px-1 text-[10px] text-faint md:inline">Ctrl K</kbd>
              </button>
              <button onClick={refresh} disabled={spin} aria-label="Refresh data" className="shrink-0 rounded-full p-2 text-dim transition-colors hover:bg-white/5 hover:text-fg disabled:opacity-60">
                <motion.span animate={{ rotate: spin ? 360 : 0 }} transition={{ duration: 0.65, ease: easeOut }} className="block"><ArrowClockwise size={18} /></motion.span>
              </button>
            </div>
          </header>
          {status.data?.live === false && (
            <div role="status" className="flex items-start gap-3 border-b border-warn/25 bg-warn/10 px-4 py-3 text-sm text-warn md:px-8">
              <Warning size={18} weight="fill" className="mt-0.5 shrink-0" />
              <p><span className="font-medium">Sample portfolio</span> — moomoo OpenD isn't logged in, so these numbers aren't yours. Saving plans and logging buys are paused until OpenD connects.</p>
            </div>
          )}
          <main className="mx-auto max-w-[1400px] px-4 py-6 md:px-8 md:py-8">
            <motion.div key={view} initial={{ opacity: 0, y: 5 }} animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.16, ease: easeOut }}>
              <Suspense fallback={<Skeleton className="h-[480px]" />}>
                {view === "today" && <Today go={open} live={live} />}
                {view === "portfolio" && (
                  <>
                    <div className="mb-5 flex h-10 items-center rounded-xl border border-line bg-panel px-2">
                      <Tape portfolio={pf.data} />
                    </div>
                    <Overview data={pf.data} error={pf.error} reload={pf.reload} go={go} openSearch={() => setSearch(true)}
                      focusTicker={drawerTicker} clearFocus={() => setDrawerTicker(null)} />
                  </>
                )}
                {view === "plan" && <Plan live={live} tabReq={planTabReq} />}
                {view === "evidence" && <Evidence telegram={!!status.data?.telegram} live={live} aiOn={!!status.data?.ai} />}
                {view === "research" && <Research portfolio={pf.data} ticker={ticker} setTicker={setTicker} aiOn={!!status.data?.ai} tab={tab} setTab={setTab} />}
              </Suspense>
            </motion.div>
            <p className="mt-10 text-xs text-faint">Rule-based signals and screened ideas. Not financial advice.</p>
          </main>
        </div>
      </div>
      <Palette open={search} onClose={() => setSearch(false)} onPick={(s) => go("report", s)} holdings={pf.data?.positions ?? []} />
    </MotionConfig>
  );
}

/** Scrolling strip of holdings with live prices. Subscribes directly so SSE ticks never re-render App. */
function Tape({ portfolio }: { portfolio: Portfolio | null }) {
  const quotes = useLiveQuotes();
  if (!portfolio) return <div className="shimmer h-5 flex-1 rounded" />;
  if (!portfolio.positions.length) return <span className="px-3 text-xs text-faint">No holdings yet</span>;
  const items = portfolio.positions.map((p) => ({ code: p.code.replace(".SI", ""), price: quotes[p.code] ?? p.last, day: p.day_pct }));
  const row = items.map((i) => (
    <span key={i.code} className="flex items-center gap-2 px-5 text-sm">
      <span className="font-medium">{i.code}</span>
      <span className="num text-dim">{i.price != null && Number.isFinite(i.price) ? i.price.toFixed(2) : "-"}</span>
      <span className={`num ${i.day >= 0 ? "text-accent" : "text-down"}`}>{i.day >= 0 ? "+" : "-"}{Math.abs(i.day * 100).toFixed(2)}%</span>
    </span>
  ));
  return (
    <div className="relative min-w-0 flex-1 overflow-hidden [mask-image:linear-gradient(90deg,transparent,black_6%,black_94%,transparent)]">
      <div className="tape flex w-max">{row}{row}</div>
    </div>
  );
}
