import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowsLeftRight, FileText, Plus, WarningCircle, X } from "@phosphor-icons/react";
import { api, fmtPct, fmtSGD, useApi, useLiveQuotes, type Bar, type Exposure, type Portfolio, type Position, type Signal } from "../api";
import { AnimatedNumber, Button, Delta, ErrorState, FlashPrice, Panel, Pills, SignalBadge, Skeleton, Sparkline, actionLabel, easeOut, stagger } from "../ui";
import { Metric, SourceLine } from "./parts";
const PriceChart = lazy(() => import("../PriceChart").then((m) => ({ default: m.PriceChart })));

type Sort = "Value" | "P/L" | "Signal";
const MIX_LABEL: Record<Position["signal"], string> = { ADD: "Add (info)", HOLD: "On track", WATCH: "Mixed trend", "TRIM / EXIT": "Weak trend" };

export function Overview({ data, error, reload, go, openSearch, focusTicker, clearFocus }: {
  data: Portfolio | null; error: string | null; reload: () => void;
  go: (view: "report" | "switch", ticker: string) => void; openSearch: () => void;
  focusTicker?: string | null; clearFocus?: () => void;
}) {
  const quotes = useLiveQuotes();
  const [sort, setSort] = useState<Sort>("Value");
  const [openCode, setOpenCode] = useState<string | null>(null);

  useEffect(() => {
    if (focusTicker) {
      setOpenCode(focusTicker);
      clearFocus?.();
    }
  }, [focusTicker, clearFocus]);

  const rows = useMemo(() => {
    if (!data) return [];
    const order = { "TRIM / EXIT": 0, ADD: 1, WATCH: 2, HOLD: 3 };
    const r = [...data.positions];
    if (sort === "Value") r.sort((a, b) => b.value_sgd - a.value_sgd);
    if (sort === "P/L") r.sort((a, b) => (b.pl_pct ?? -Infinity) - (a.pl_pct ?? -Infinity));
    if (sort === "Signal") r.sort((a, b) => order[a.signal] - order[b.signal] || a.score - b.score);
    return r;
  }, [data, sort]);

  // live values: US holdings are re-priced from the price stream; the broker total is the base
  const live = useMemo(() => {
    if (!data) return null;
    const val = (p: Position) => (quotes[p.code] ? p.qty * quotes[p.code] * (p.ccy === "USD" ? data.usdsgd : 1) : p.value_sgd);
    const plPct = (p: Position) => {
      const cost = p.qty * p.cost_price * (p.ccy === "USD" ? data.usdsgd : 1);
      return cost > 0 ? val(p) / cost - 1 : p.pl_pct;
    };
    const delta = data.positions.reduce((s, p) => s + (val(p) - p.value_sgd), 0);
    return { val, plPct, total: data.total_value + delta, pl: data.total_pl + delta };
  }, [data, quotes]);

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data || !live) return <OverviewSkeleton />;

  const counts = { ADD: 0, HOLD: 0, WATCH: 0, "TRIM / EXIT": 0 } as Record<Position["signal"], number>;
  data.positions.forEach((p) => counts[p.signal]++);
  const overCount = data.positions.filter((p) => p.action === "Over limit").length;
  const openPos = openCode ? data.positions.find((p) => p.code === openCode) ?? null : null;

  return (
    <div className="grid gap-5">
      <div className="grid gap-5 lg:grid-cols-[1.6fr_1fr_1fr]">
        <Panel className="lg:row-span-1">
          <p className="text-sm text-dim">Portfolio value</p>
          <AnimatedNumber value={live.total} format={fmtSGD} className="mt-2 block text-4xl font-semibold tracking-tight md:text-5xl" />
          <p className="mt-3 text-sm text-dim">
            Unrealized{" "}
            <AnimatedNumber value={live.pl} format={(v) => `${v >= 0 ? "+" : "-"}${fmtSGD(Math.abs(v))}`}
              className={live.pl >= 0 ? "text-accent" : "text-down"} />
            {data.cash != null && <span className="ml-3 text-faint">Cash <span className="num">{fmtSGD(data.cash)}</span></span>}
            <span className="ml-3 text-faint">USD/SGD <span className="num">{data.usdsgd.toFixed(4)}</span></span>
          </p>
        </Panel>
        <Panel delay={0.08}>
          <p className="text-sm text-dim">Signal mix</p>
          <div className="mt-4 flex h-3 gap-[2px] overflow-hidden rounded-full">
            {(["ADD", "HOLD", "WATCH", "TRIM / EXIT"] as const).map((s) => counts[s] > 0 && (
              <motion.div key={s} initial={{ scaleX: 0 }} animate={{ scaleX: 1 }} transition={{ duration: 0.45, ease: easeOut, delay: 0.05 }}
                style={{ flex: counts[s], transformOrigin: "left" }}
                className={s === "ADD" ? "bg-accent" : s === "HOLD" ? "bg-accent/45" : s === "WATCH" ? "bg-white/25" : "bg-white/12"} />
            ))}
          </div>
          <div className="mt-4 grid grid-cols-4 gap-2 text-sm">
            {(["ADD", "HOLD", "WATCH", "TRIM / EXIT"] as const).map((s) => (
              <div key={s}><p className="num text-2xl font-semibold">{counts[s]}</p><p className="text-xs text-dim">{MIX_LABEL[s]}</p></div>
            ))}
          </div>
        </Panel>
        <Panel delay={0.16} className="flex flex-col justify-between">
          <div>
            <p className="text-sm text-dim">Needs attention</p>
            <p className="mt-2 text-sm leading-relaxed text-fg">
              {overCount > 0
                ? `${overCount} holding${overCount > 1 ? "s" : ""} above your single-stock cap. `
                : ""}
              {overCount === 0 && "No holding is above your single-stock cap."}
            </p>
            {data.flagged > 0 && (
              <p className="mt-1.5 text-xs leading-relaxed text-faint">
                {data.flagged} with a weak price trend. Information only: in Pivot's own test that was no better than a coin flip.
              </p>
            )}
          </div>
          <Button variant="ghost" className="mt-4 self-start" disabled={rows.length === 0}
            onClick={() => { if (rows.length) go("report", rows.find((r) => r.signal !== "HOLD" && r.signal !== "ADD")?.code ?? rows[0].code); }}>
            <FileText size={16} /> Open reports
          </Button>
        </Panel>
      </div>

      <Panel delay={0.2} className="p-0">
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 pt-5">
          <h2 className="text-lg font-semibold tracking-tight">Holdings</h2>
          <Pills id="sort" options={["Value", "P/L", "Signal"] as Sort[]} value={sort} onChange={setSort} />
        </div>
        <div className="hidden px-2 pt-5 pb-2 text-xs text-faint lg:flex">
          <div className="grid min-w-0 flex-1 grid-cols-[1fr_1fr_1fr_0.8fr_120px_130px] gap-4 px-3">
          <span>Ticker</span><span className="text-right">Price</span><span className="text-right">Value</span><span className="text-right">P/L</span><span>60 days</span><span>Signal</span>
          </div>
          <span className="w-[190px] shrink-0 pl-4">Action</span>
        </div>
        <motion.ul layout variants={stagger.parent} initial="hidden" animate="show" className="px-2 pb-2">
          {rows.map((p) => {
            const price = quotes[p.code] ?? p.last;
            const liveVal = live.val(p);
            const livePlPct = live.plPct(p);
            return (
              <motion.li layout key={p.code} variants={stagger.child} transition={{ layout: { type: "spring", stiffness: 200, damping: 26 } }}
                className="flex items-start rounded-xl transition-colors hover:bg-white/[0.035]">
                <button onClick={() => setOpenCode(p.code)}
                  className="grid min-w-0 flex-1 grid-cols-[1fr_auto] items-center gap-4 px-3 py-3 text-left lg:grid-cols-[1fr_1fr_1fr_0.8fr_120px_130px]">
                  <span>
                    <span className="font-medium">{p.code.replace(".SI", "")}</span>
                    <span className="ml-2 text-xs text-faint">{p.ccy}</span>
                    <span className="block text-xs text-dim lg:hidden">{fmtSGD(liveVal)} <Delta v={livePlPct} /> · {actionLabel(p)}</span>
                  </span>
                  <span className="hidden text-right lg:block"><FlashPrice value={price} /> <Delta v={p.day_pct} className="ml-1 text-xs" /></span>
                  <span className="hidden text-right lg:block">
                    <span className="num block">{fmtSGD(liveVal)}</span>
                    <span className="num block text-[11px] text-faint">{live.total > 0 ? `${((liveVal / live.total) * 100).toFixed(1)}%` : ""}</span>
                  </span>
                  <span className="hidden text-right lg:block"><Delta v={livePlPct} /></span>
                  <span className="hidden lg:block"><Sparkline data={p.spark} up={p.spark.length >= 2 ? p.spark[p.spark.length - 1] >= p.spark[0] : true} /></span>
                  <span className="justify-self-end lg:justify-self-start"><SignalBadge signal={p.signal} /></span>
                </button>
                <ActionCell p={p} />
              </motion.li>
            );
          })}
        </motion.ul>
      </Panel>

      <Watchlist quotes={quotes} go={go} openSearch={openSearch} />

      <LookThrough />
      <ExposurePanel />

      <AnimatePresence>{openPos && <HoldingDrawer p={openPos} liveVal={live.val(openPos)} livePlPct={live.plPct(openPos)} onClose={() => setOpenCode(null)} go={go} />}</AnimatePresence>
    </div>
  );
}

function HoldingDrawer({ p, liveVal, livePlPct, onClose, go }: { p: Position; liveVal: number; livePlPct: number | null; onClose: () => void; go: (v: "report" | "switch", t: string) => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const [period, setPeriod] = useState<"3mo" | "6mo" | "1y" | "2y">("2y");
  const { data } = useApi<Bar[]>(`/history/${encodeURIComponent(p.code)}?period=${period}`);
  const series = useMemo(() => {
    if (!data) return null;
    const pick = (k: "close" | "sma50" | "sma200") => data.filter((b) => b[k] != null).map((b) => ({ t: b.t, v: b[k] as number }));
    return { main: pick("close"), overlays: [{ name: "50d", data: pick("sma50") }, { name: "200d", data: pick("sma200") }] };
  }, [data]);

  return (
    <>
      <motion.div className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm" onClick={onClose}
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} />
      <motion.aside role="dialog" aria-modal="true" aria-label={`${p.code} detail`}
        className="fixed inset-y-0 right-0 z-50 flex w-full max-w-xl flex-col gap-5 overflow-y-auto border-l border-line bg-panel p-6"
        initial={{ x: "100%" }} animate={{ x: 0 }} exit={{ x: "100%" }} transition={{ type: "spring", stiffness: 160, damping: 24 }}>
        <div className="flex items-start justify-between">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight">{p.code}</h2>
            <p className="mt-1 text-sm text-dim"><span className="num">{p.qty}</span> shares at <span className="num">{p.cost_price.toFixed(2)}</span> {p.ccy}</p>
          </div>
          <button onClick={onClose} aria-label="Close" className="rounded-full p-2 text-dim hover:bg-white/5 hover:text-fg"><X size={20} /></button>
        </div>
        <div className="grid grid-cols-3 gap-3">
          <Stat label="Value" value={fmtSGD(liveVal)} />
          <Stat label="P/L" value={fmtPct(livePlPct)} tone={livePlPct == null ? undefined : livePlPct >= 0 ? "up" : "down"} />
          <Stat label="Score" value={`${p.score > 0 ? "+" : ""}${p.score}`} />
        </div>
        <div>
          <div className="mb-3 flex items-center justify-between">
            <SignalBadge signal={p.signal} />
            <Pills id="period" options={["3mo", "6mo", "1y", "2y"] as const as unknown as ("3mo" | "6mo" | "1y" | "2y")[]} value={period} onChange={setPeriod} />
          </div>
          {series ? <Suspense fallback={<Skeleton className="h-[260px]" />}><PriceChart main={series.main} overlays={series.overlays} up={(livePlPct ?? 0) >= 0} height={260} /></Suspense> : <Skeleton className="h-[260px]" />}
          <p className="mt-2 text-xs text-faint">Price with 50-day and 200-day averages (lighter line is 200-day)</p>
        </div>
        <div className={`rounded-xl p-4 ring-1 ${needsLook(p) ? "bg-warn/[0.07] ring-warn/20" : "bg-raised ring-line"}`}>
          <p className="text-xs text-dim">Action</p>
          <p className="mt-1 text-lg font-semibold">{actionLabel(p)}</p>
          <p className="mt-1 text-sm text-dim">{p.why} · {(p.weight * 100).toFixed(1)}% of portfolio{p.vol != null && ` · ${Math.round(p.vol * 100)}% yearly volatility`}</p>
          {needsLook(p) && p.checklist && p.checklist.length > 0 && (
            <ul className="mt-3 grid gap-1 text-sm">{p.checklist.map((c) => <li key={c} className="flex gap-2"><span className="text-faint">·</span>{c}</li>)}</ul>
          )}
        </div>
        <div>
          <h3 className="mb-2 text-sm font-medium text-dim">Why this signal</h3>
          <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="grid gap-2">
            {p.reasons.map((r) => <motion.li key={r} variants={stagger.child} className="rounded-xl bg-raised px-3 py-2 text-sm">{r}</motion.li>)}
          </motion.ul>
        </div>
        <div className="mt-auto flex flex-wrap gap-2">
          <Button onClick={() => go("report", p.code)}><FileText size={16} /> Full report</Button>
          {!p.code.endsWith(".SI") && <Button variant="ghost" onClick={() => go("switch", p.code)}><ArrowsLeftRight size={16} /> Find replacements</Button>}
        </div>
      </motion.aside>
    </>
  );
}

function Watchlist({ quotes, go, openSearch }: { quotes: Record<string, number>; go: (v: "report" | "switch", t: string) => void; openSearch: () => void }) {
  const { data, reload } = useApi<Signal[]>("/watchlist");
  const [err, setErr] = useState<string | null>(null);
  const remove = async (t: string) => {
    setErr(null);
    try { await api(`/watchlist/${encodeURIComponent(t)}`, { method: "DELETE" }); reload(); }
    catch (e: any) { setErr(e.message); }
  };
  return (
    <Panel delay={0.25} className="p-0">
      <div className="flex items-center justify-between gap-3 px-5 pt-5">
        <h2 className="text-lg font-semibold tracking-tight">Watchlist</h2>
        <Button variant="ghost" onClick={openSearch}><Plus size={16} /> Add stock</Button>
      </div>
      {!data ? <div className="p-5"><Skeleton className="h-16" /></div> : data.length === 0 ? (
        <p className="px-5 pt-3 pb-5 text-sm text-dim">Nothing here yet. Search any stock with Ctrl+K and press "Watch" on its report.</p>
      ) : (
        <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="grid gap-1 px-2 pt-3 pb-2 sm:grid-cols-2">
          <AnimatePresence>
            {data.map((w) => (
              <motion.li key={w.code} layout variants={stagger.child} exit={{ opacity: 0, scale: 0.96 }} className="group flex items-center gap-3 rounded-xl px-3 py-2.5 hover:bg-white/[0.035]">
                <button onClick={() => go("report", w.code)} className="flex min-w-0 flex-1 items-center gap-4 text-left">
                  <span className="w-16 font-medium">{w.code}</span>
                  {w.error ? <span className="text-sm text-faint">No data</span> : <>
                    <span className="text-sm"><FlashPrice value={quotes[w.code] ?? w.last} /> <Delta v={w.day_pct} className="text-xs" /></span>
                    <span className="hidden sm:block"><Sparkline data={w.spark} up={w.spark.at(-1)! >= w.spark[0]} w={80} h={26} /></span>
                    <span className="ml-auto"><SignalBadge signal={w.signal} /></span>
                  </>}
                </button>
                <button onClick={() => remove(w.code)} aria-label={`Remove ${w.code}`} className="rounded-full p-1.5 text-faint opacity-0 transition-opacity hover:text-fg group-hover:opacity-100 focus:opacity-100"><X size={14} /></button>
              </motion.li>
            ))}
          </AnimatePresence>
        </motion.ul>
      )}
    </Panel>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: "up" | "down" }) {
  return (
    <div className="rounded-xl bg-raised p-3">
      <p className="text-xs text-dim">{label}</p>
      <p className={`num mt-1 text-lg font-semibold ${tone === "up" ? "text-accent" : tone === "down" ? "text-down" : ""}`}>{value}</p>
    </div>
  );
}

function OverviewSkeleton() {
  return (
    <div className="grid gap-5">
      <div className="grid gap-5 lg:grid-cols-[1.6fr_1fr_1fr]"><Skeleton className="h-40" /><Skeleton className="h-40" /><Skeleton className="h-40" /></div>
      <Skeleton className="h-[480px]" />
    </div>
  );
}

const needsLook = (p: Position) => p.action === "Review" || p.action === "Over limit";

/** Action for a holding, with a short checklist where there is one. Never a sell amount. */
function ActionCell({ p }: { p: Position }) {
  const list = needsLook(p) ? p.checklist ?? [] : [];
  return (
    <div className="hidden w-[190px] shrink-0 py-5 pr-3 pl-4 text-sm lg:block">
      {list.length === 0 ? <span className={p.action === "Over limit" ? "text-fg" : "text-faint"}>{actionLabel(p)}</span> : (
        <details>
          <summary className={`cursor-pointer ${p.action === "Over limit" ? "text-fg" : "text-faint"}`}>{actionLabel(p)}<span className="ml-1 text-xs text-faint">checklist</span></summary>
          <ul className="mt-1.5 grid gap-1 text-xs text-dim">{list.map((c) => <li key={c}>{c}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

type LT = {
  sectors: { sector: string; weight: number; sgd: number }[];
  regions: { us: number; exus: number };
  top_companies: { ticker: string; name: string; weight: number; direct: number; via: { fund: string; weight: number }[] }[];
  overlap: { a: string; b: string; shared_pct: number; shared_names: string[]; weight_overlap: number; b_top_covers: number }[];
  notes: string[]; as_of: string;
};

/** Sectors, companies and regions counted through the funds, so VOO's NVIDIA adds to the NVIDIA you hold directly. */
function LookThrough() {
  const { data, error, reload } = useApi<LT>("/lookthrough");
  const pol = useApi<{ targets: { sector_cap: number } }>("/policy");
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Skeleton className="h-96" />;
  const cap = pol.data?.targets.sector_cap ?? 0.6;
  const isVQ = (o: LT["overlap"][number]) => Number(o.a === "QQQ" && o.b === "VOO");
  const pairs = data.overlap.filter((o) => o.a < o.b).sort((x, y) => isVQ(y) - isVQ(x) || y.weight_overlap - x.weight_overlap);
  return (
    <Panel delay={0.28}>
      <h2 className="text-lg font-semibold tracking-tight">What's inside your funds</h2>
      <p className="mt-1 max-w-[75ch] text-sm text-dim">Your holdings with each fund opened up, so a company you own directly and through a fund is counted once, in full.</p>
      <div className="mt-5 grid items-start gap-6 xl:grid-cols-2">
        <div>
          <h3 className="text-sm text-dim">By sector</h3>
          <ul className="mt-3 grid gap-2.5">
            {data.sectors.filter((s) => s.weight >= 0.005).map((s) => (
              <li key={s.sector} className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 text-sm">
                <span>{s.sector}</span>
                <span className="num text-dim">{(s.weight * 100).toFixed(1)}% <span className="text-faint">· {fmtSGD(s.sgd)}</span></span>
                <span className="relative col-span-2 h-1.5 rounded-full bg-white/[0.05]">
                  <span className={`block h-full rounded-full ${s.weight > cap ? "bg-warn" : "bg-accent/70"}`} style={{ width: `${Math.min(100, s.weight * 100)}%` }} />
                  <span className="absolute -top-1 h-3.5 w-px bg-fg/60" style={{ left: `${cap * 100}%` }} aria-hidden />
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-faint">The thin mark is your {Math.round(cap * 100)}% sector limit.</p>

          <h3 className="mt-6 text-sm text-dim">US and rest of world</h3>
          <div className="mt-2 flex h-2 overflow-hidden rounded-full" aria-hidden>
            <span className="bg-accent/70" style={{ width: `${data.regions.us * 100}%` }} />
            <span className="bg-fg/40" style={{ width: `${data.regions.exus * 100}%` }} />
          </div>
          <p className="num mt-1.5 text-sm">US {(data.regions.us * 100).toFixed(0)}% <span className="text-dim">· rest of world {(data.regions.exus * 100).toFixed(0)}%</span></p>

          {pairs.length > 0 && <>
            <h3 className="mt-6 text-sm text-dim">Funds that overlap</h3>
            <ul className="mt-2 grid gap-1.5 text-sm">
              {pairs.slice(0, 3).map((o) => (
                <li key={o.a + o.b} className="rounded-lg bg-raised px-3 py-1.5">
                  <span className="font-medium">{o.a} and {o.b}</span>
                  <span className="text-dim">: about {Math.round(o.weight_overlap * 100)}% of their money is in the same companies ({o.shared_names.slice(0, 5).join(", ")}{o.shared_names.length > 5 ? "…" : ""}).</span>
                </li>
              ))}
            </ul>
          </>}
        </div>

        <div>
          <h3 className="text-sm text-dim">Largest companies, all routes counted</h3>
          <ul className="mt-3 grid gap-1.5">
            {data.top_companies.slice(0, 10).map((c) => (
              <li key={c.ticker} className="rounded-lg bg-raised px-3 py-1.5 text-sm">
                <div className="flex justify-between gap-3">
                  <span className="min-w-0 truncate"><span className="font-medium">{c.ticker}</span> <span className="text-xs text-faint">{c.name}</span></span>
                  <span className="num shrink-0">{(c.weight * 100).toFixed(1)}%</span>
                </div>
                <p className="num text-xs text-faint">
                  {[c.direct > 0 && `${(c.direct * 100).toFixed(1)}% held directly`, ...c.via.map((v) => `${(v.weight * 100).toFixed(1)}% via ${v.fund}`)].filter(Boolean).join(" · ")}
                </p>
              </li>
            ))}
          </ul>
        </div>
      </div>
      <SourceLine source="Yahoo fund data and company profiles" asOf={data.as_of} notes={data.notes} />
    </Panel>
  );
}

/** How many separate bets the holdings add up to once stocks that move together are grouped (moved from Insights). */
function ExposurePanel() {
  const { data: e, error, reload } = useApi<Exposure>("/exposure");
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!e) return <Skeleton className="h-64" />;
  return (
    <Panel delay={0.32}>
      <h2 className="text-lg font-semibold tracking-tight">Correlation & theme concentration</h2>
      <p className="mt-1 text-xs text-faint">Based on 90-day return correlations across your holdings (see "What's inside your funds" above for look-through sector totals).</p>
      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <Metric label="Direct AI / tech holdings" value={`${Math.round(e.ai_share * 100)}%`} warn={e.ai_share > 0.5} />
        <Metric label="Independent bets" value={e.effective_bets ? e.effective_bets.toFixed(1) : "-"} sub={`of ${e.n_holdings} holdings`} warn={!!e.effective_bets && e.effective_bets < e.n_holdings / 3} />
        <Metric label="Avg correlation" value={e.avg_corr != null ? e.avg_corr.toFixed(2) : "-"} warn={e.avg_corr != null && e.avg_corr > 0.5} />
      </div>
      <p className="mt-2 text-xs text-faint">Independent bets: how many truly separate positions you hold once you account for stocks that move together.</p>

      <h3 className="mt-6 text-sm text-dim">By theme (direct holdings)</h3>
      <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-2 grid gap-2">
        {e.by_theme.map((t) => (
          <motion.li key={t.name} variants={stagger.child} className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 text-sm">
            <span>{t.name}</span>
            <span className="num text-dim">{(t.w * 100).toFixed(1)}%</span>
            <span className="col-span-2 h-1.5 overflow-hidden rounded-full bg-white/[0.05]">
              <motion.span className="block h-full rounded-full bg-accent" style={{ transformOrigin: "left" }}
                initial={{ scaleX: 0 }} animate={{ scaleX: t.w }} transition={{ duration: 0.9, ease: easeOut, delay: 0.2 }} />
            </span>
          </motion.li>
        ))}
      </motion.ul>

      {e.warnings.length > 0 && (
        <ul className="mt-5 grid gap-2">
          {e.warnings.map((w) => <li key={w} className="flex gap-2 rounded-xl bg-warn/[0.08] px-3 py-2 text-sm ring-1 ring-warn/20"><WarningCircle size={16} className="mt-0.5 shrink-0 text-warn" />{w}</li>)}
        </ul>
      )}
    </Panel>
  );
}
