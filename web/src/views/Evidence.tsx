import { useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { motion } from "motion/react";
import { ArrowSquareOut, BellRinging, CheckCircle, Info, Newspaper, WarningCircle } from "@phosphor-icons/react";
import { api, fmtDate, fmtDateYear, fmtSGD, fmtSGD2, parseLocalDate, useApi, type Backtest } from "../api";
import { Button, Delta, ErrorState, GradeBadge, Panel, Skeleton, stagger } from "../ui";
import { DipCalls, DipStats, Metric, SourceLine, monthLabel, type Dips, type Grade } from "./parts";

const SECTIONS = [
  { id: "ev-grades", label: "Grades" },
  { id: "ev-returns", label: "Returns" },
  { id: "ev-review", label: "Yearly review" },
  { id: "ev-planbt", label: "Plan backtest" },
  { id: "ev-signal", label: "Signal test" },
  { id: "ev-dips", label: "Dip study" },
  { id: "ev-catalysts", label: "Catalysts" },
  { id: "ev-costs", label: "Costs" },
  { id: "ev-tax", label: "Tax" },
  { id: "ev-risk", label: "Risk" },
  { id: "ev-alerts", label: "Alerts" },
] as const;

/** Every test and track record in one place: what each rule is allowed to do, and how things actually went. */
export function Evidence({ telegram, live = true, aiOn = true }: { telegram: boolean; live?: boolean; aiOn?: boolean }) {
  return (
    <div className="grid gap-8">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">Evidence</h2>
        <p className="mt-1 max-w-[75ch] text-sm text-dim">The tests behind each rule, your real results, and what costs and taxes take. Read this before trusting any suggestion.</p>
        <nav aria-label="Evidence sections" className="mt-4 flex flex-wrap gap-1.5">
          {SECTIONS.map((s) => (
            <a key={s.id} href={`#${s.id}`}
              className="rounded-full border border-line bg-panel px-3 py-1 text-xs text-dim transition-colors hover:border-accent/40 hover:text-fg">
              {s.label}
            </a>
          ))}
        </nav>
      </div>
      <Section id="ev-grades" title="Rule grades"><GradesPanel /></Section>
      <Section id="ev-returns" title="Your real return"><ReturnsPanel live={live} /></Section>
      <Section id="ev-review" title="Yearly review"><YearlyReviewPanel /></Section>
      <Section id="ev-planbt" title="Plan backtest"><PlanBacktestPanel /></Section>
      <Section id="ev-signal" title="Signal test"><SignalTest /></Section>
      <Section id="ev-dips" title="Dip study and calls"><DipStudy /></Section>
      <Section id="ev-catalysts" title="News catalysts"><CatalystPanel aiOn={aiOn} /></Section>
      <Section id="ev-costs" title="Costs"><CostsPanel live={live} /></Section>
      <Section id="ev-tax" title="Tax"><TaxPanel live={live} /></Section>
      <Section id="ev-risk" title="How bad can it get"><RiskPanel /></Section>
      <Section id="ev-alerts" title="Alerts"><AlertsPanel telegram={telegram} /></Section>
    </div>
  );
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} className="min-w-0 scroll-mt-20 space-y-3" aria-label={title}>
      <h3 className="text-lg font-semibold tracking-tight">{title}</h3>
      {children}
    </section>
  );
}

function LiveNeeded({ what }: { what: string }) {
  return (
    <Panel>
      <p className="flex items-start gap-2 text-sm text-dim">
        <Info size={16} className="mt-0.5 shrink-0 text-faint" />
        <span>{what} needs your live moomoo OpenD connection (currently showing sample portfolio).</span>
      </p>
    </Panel>
  );
}

// ---------- 1. rule grades ----------

type GradeRow = { rule: string; grade: Grade; base_grade?: Grade; sunset_applied?: boolean; evidence: string; may_direct: string; action: string };

function GradesPanel() {
  const { data, error, reload } = useApi<GradeRow[]>("/grades");
  if (error) return <ErrorState message={error} onRetry={reload} />;
  return (
    <Panel>
      <p className="max-w-[75ch] text-sm text-dim">Each rule is graded on the evidence behind it. A is established (core money), B is supported with caveats (stock sleeve), C is on trial (default cap 5% unless you override it in Policy) and D is unproven (information or paper tracking only). Any rule that trails its benchmark after 20 judged live calls drops one grade automatically.</p>
      {!data ? <Skeleton className="mt-4 h-48" /> : (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Rule</th><th className="font-normal">Grade</th><th className="font-normal">Evidence</th><th className="font-normal">May direct</th><th className="font-normal">What it does</th></tr></thead>
            <tbody>
              {data.map((g) => (
                <tr key={g.rule} className="border-t border-line align-top">
                  <td className="py-2 pr-3 font-medium">
                    {g.rule}
                    {g.sunset_applied && <span className="mt-1 block text-xs text-warn">Sunset downgrade ({g.base_grade} → {g.grade})</span>}
                  </td>
                  <td className="py-2 pr-3"><GradeBadge grade={g.grade} /></td>
                  <td className="py-2 pr-3 text-dim">{g.evidence}</td>
                  <td className="py-2 pr-3 text-dim">{g.may_direct}</td>
                  <td className="py-2 text-dim">{g.action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

// ---------- 2. real return vs benchmarks ----------

type Returns = {
  since: string; days: number; twr: number; twr_annual: number | null; mwr: number | null; mwr_basis?: string;
  invested_sgd: number; deposited_sgd?: number; value_sgd: number; gain_sgd: number;
  benchmarks: { name: string; key: string; value_sgd: number; mwr: number | null; gain_sgd: number }[];
  series: { date: string; you: number; voo: number; world: number; policy: number }[];
  notes: string[]; as_of: string;
};

const SERIES = [
  { key: "you", label: "You", color: "var(--color-accent)", width: 2 },
  { key: "voo", label: "All VOO", color: "var(--color-fg)", width: 1.25 },
  { key: "world", label: "World fund (VT)", color: "var(--color-dim)", width: 1.25 },
  { key: "policy", label: "Your policy mix", color: "var(--color-warn)", width: 1.25, dash: "4 3" },
] as const;

function ReturnsPanel({ live }: { live: boolean }) {
  const { data, error, reload } = useApi<Returns>(live ? "/returns" : null);
  if (!live) return <LiveNeeded what="Your real return vs benchmarks" />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Skeleton className="h-96" />;
  const r = data;
  return (
    <Panel>
      <p className="max-w-[75ch] text-sm text-dim">What your money has actually done since {parseLocalDate(r.since).toLocaleDateString("en-SG", { day: "numeric", month: "short", year: "numeric" })} ({Math.round(r.days / 30.4)} months), next to the same deposits put into simple funds on the same days.</p>
      <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Metric label="Value now" value={fmtSGD(r.value_sgd)} sub={`deposited ${fmtSGD(r.deposited_sgd ?? r.invested_sgd)}`} />
        <Metric label="Net gain" value={signed(r.gain_sgd)} sub="after fees & cash dividends" />
        <Metric label="Your return on your money" value={pct(r.mwr)} sub="money-weighted, a year" />
        <Metric label="Your choices' return" value={pct(r.twr)} sub={`time-weighted, total${r.twr_annual != null ? ` · ${pct(r.twr_annual)} a year` : ""}`} />
      </div>
      <p className="mt-2 text-xs text-faint">Money-weighted counts when you put money in; time-weighted shows how the holdings did regardless of timing.</p>

      <div className="mt-5 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Same deposits into</th><th className="text-right font-normal">Value now</th><th className="text-right font-normal">Gain</th><th className="text-right font-normal">Return a year</th></tr></thead>
          <tbody>
            <tr className="border-t border-line"><td className="py-2 font-medium">You</td><td className="num text-right">{fmtSGD(r.value_sgd)}</td><td className="num text-right">{signed(r.gain_sgd)}</td><td className="text-right"><Delta v={r.mwr} /></td></tr>
            {r.benchmarks.map((b) => (
              <tr key={b.key} className="border-t border-line"><td className="py-2 text-dim">{b.name}</td><td className="num text-right">{fmtSGD(b.value_sgd)}</td><td className="num text-right text-dim">{signed(b.gain_sgd)}</td><td className="text-right"><Delta v={b.mwr} /></td></tr>
            ))}
          </tbody>
        </table>
      </div>

      {r.series.length > 1 && <>
        <h4 className="mt-6 text-sm text-dim">Value at each month end, S$</h4>
        <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-dim">
          {SERIES.map((s) => (
            <li key={s.key} className="flex items-center gap-1.5">
              <svg width="18" height="6" aria-hidden><line x1="0" y1="3" x2="18" y2="3" stroke={s.color} strokeWidth={2} strokeDasharray={"dash" in s ? s.dash : undefined} /></svg>{s.label}
            </li>
          ))}
        </ul>
        <LineChart rows={r.series} />
      </>}
      <SourceLine source="moomoo fills and cash flows, Yahoo prices" asOf={r.as_of} notes={r.notes} />
    </Panel>
  );
}

const pct = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "-" : `${v >= 0 ? "+" : "-"}${Math.abs(v * 100).toFixed(1)}%`);
const signed = (v: number) => `${v >= 0 ? "+" : "-"}${fmtSGD(Math.abs(v))}`;

// ---------- 2b. yearly review ----------

type YearlyReview = {
  generated: string; review_date: string | null;
  following: { score: number | null };
  costs: { total_sgd: number; pct_of_money: number | null } | null;
  tax: { portfolio_drag_pct: number; portfolio_drag_sgd_year: number; estate: { us_situs_usd: number; exemption_usd: number; share: number } } | null;
  limits: { name: string; breached: boolean; why: string }[];
  top_sector: { sector: string; weight: number } | null;
  top_company: { ticker: string; weight: number } | null;
  questions: { id: string; q: string; context: string }[];
};

function YearlyReviewPanel() {
  const [open, setOpen] = useState(false);
  const { data, error, reload } = useApi<YearlyReview>(open ? "/review/yearly" : null);
  return (
    <Panel>
      <details onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary className="cursor-pointer font-semibold">Open adviser yearly review checklist</summary>
        <p className="mt-1 text-sm text-dim">Once a year, review concentration, costs, dividend tax, plan adherence and whether your goal or crash tolerance changed. Selling happens only here to restore breached policy limits.</p>
        {error ? <div className="mt-3"><ErrorState message={error} onRetry={reload} /></div> : !data ? <Skeleton className="mt-3 h-40" /> : (
          <div className="mt-4 grid gap-4">
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Metric label="Plan following" value={data.following.score != null ? `${Math.round(data.following.score * 100)}%` : "Not yet"} sub="behaviour gap check" />
              <Metric label="All-time costs" value={data.costs ? fmtSGD2(data.costs.total_sgd) : "-"} sub={data.costs?.pct_of_money != null ? `${(data.costs.pct_of_money * 100).toFixed(2)}% of deposits` : undefined} />
              <Metric label="Dividend tax drag" value={data.tax ? `${(data.tax.portfolio_drag_pct * 100).toFixed(2)}%/yr` : "-"} sub={data.tax ? `${fmtSGD2(data.tax.portfolio_drag_sgd_year)}/yr est.` : undefined} />
              <Metric label="Largest sector" value={data.top_sector ? `${Math.round(data.top_sector.weight * 100)}%` : "-"} sub={data.top_sector?.sector} />
            </div>
            {data.limits.some((l) => l.breached) && (
              <ul className="grid gap-1.5">
                {data.limits.filter((l) => l.breached).map((l) => (
                  <li key={l.name} className="flex gap-2 rounded-xl bg-warn/[0.08] px-3 py-2 text-sm ring-1 ring-warn/20">
                    <WarningCircle size={16} className="mt-0.5 shrink-0 text-warn" /><span>{l.why}</span>
                  </li>
                ))}
              </ul>
            )}
            <ol className="grid gap-2">
              {data.questions.map((q, i) => (
                <li key={q.id} className="rounded-xl bg-raised px-3.5 py-2.5 text-sm">
                  <p className="font-medium">{i + 1}. {q.q}</p>
                  <p className="mt-0.5 text-xs text-dim">{q.context}</p>
                </li>
              ))}
            </ol>
            <p className="text-xs text-faint">Next scheduled review: {data.review_date ? fmtDateYear(data.review_date) : "Not set (set under Plan > Policy)"}.</p>
          </div>
        )}
      </details>
    </Panel>
  );
}

/** Four-line S$ chart, sized to its container; hover shows the month's values. */
function LineChart({ rows, height = 240 }: { rows: Returns["series"]; height?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(600);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    if (!box.current) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, e.contentRect.width)));
    ro.observe(box.current);
    return () => ro.disconnect();
  }, []);
  const pad = { l: 56, r: 8, t: 8, b: 22 };
  const vals = rows.flatMap((r) => SERIES.map((s) => r[s.key]));
  const max = Math.max(...vals), min = 0;
  const x = (i: number) => pad.l + (i / (rows.length - 1)) * (w - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - min) / (max - min || 1)) * (height - pad.t - pad.b);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => min + f * (max - min));
  const xEvery = Math.max(1, Math.ceil(rows.length / Math.floor((w - pad.l) / 70)));
  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.round(((e.clientX - r.left - pad.l) / (w - pad.l - pad.r)) * (rows.length - 1));
    setHover(i >= 0 && i < rows.length ? i : null);
  };
  const h = hover != null ? rows[hover] : null;
  return (
    <div ref={box} className="relative mt-3 w-full">
      <svg width={w} height={height} onPointerMove={onMove} onPointerLeave={() => setHover(null)} role="img"
        aria-label="Month-end value of your portfolio against all VOO, a world fund and your policy mix, in Singapore dollars">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={w - pad.r} y1={y(t)} y2={y(t)} stroke="rgba(255,255,255,0.05)" />
            <text x={pad.l - 6} y={y(t) + 3} textAnchor="end" className="num" fontSize="10" fill="var(--color-faint)">S${Math.round(t).toLocaleString("en-SG")}</text>
          </g>
        ))}
        {rows.map((r, i) => i % xEvery === 0 && (
          <text key={r.date} x={x(i)} y={height - 6} textAnchor="middle" fontSize="10" fill="var(--color-faint)">
            {new Date(r.date).toLocaleDateString("en-SG", { month: "short", year: "2-digit" })}
          </text>
        ))}
        {[...SERIES].reverse().map((s) => (
          <path key={s.key} fill="none" stroke={s.color} strokeWidth={s.width} strokeDasharray={"dash" in s ? s.dash : undefined} strokeLinejoin="round"
            d={rows.map((r, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(r[s.key]).toFixed(1)}`).join("")} />
        ))}
        {hover != null && <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={height - pad.b} stroke="rgba(255,255,255,0.2)" />}
      </svg>
      {h && (
        <div className="pointer-events-none absolute top-1 rounded-lg border border-line bg-panel px-3 py-2 text-xs"
          style={{ left: Math.min(x(hover!) + 10, w - 170) }}>
          <p className="text-dim">{fmtDate(h.date)}</p>
          {SERIES.map((s) => <p key={s.key} className="num flex justify-between gap-4"><span style={{ color: s.color }}>{s.label}</span><span>{fmtSGD(h[s.key])}</span></p>)}
        </div>
      )}
    </div>
  );
}

// ---------- 3. plan backtest ----------

type PlanBT = {
  rows: { window: string; engine_irr: number; voo_irr: number; old_irr: number; engine_dd: number | null; voo_dd: number | null; old_dd: number | null;
    engine_final: number; voo_final: number; old_final: number; invested: number; engine_fees: number; voo_fees: number; old_fees: number }[];
  conclusion: string;
  assumptions: { period: string; withholding: number; fx_cost: number; fee_model: string; deposit_sgd: number; deposit_day: number; notes: string[] };
};

function PlanBacktestPanel() {
  const { data, error, reload } = useApi<PlanBT>("/plan/backtest");
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Skeleton className="h-72" />;
  const a = data.assumptions;
  const irr = (v: number) => `${(v * 100).toFixed(1)}%`;
  const dd = (v: number | null) => (v == null ? "–" : `${(v * 100).toFixed(0)}%`);
  return (
    <Panel>
      <p className="max-w-[75ch] text-sm text-dim">Your policy's core fund rules replayed from an empty account: {fmtSGD(a.deposit_sgd)} on day {a.deposit_day} of every month, {a.period}, after dividend tax, {a.fee_model} fees and currency costs. Note: this tests the core funds only (the dip slice has its own point-in-time test below).</p>
      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[640px] text-sm">
          <thead className="text-left text-xs text-faint">
            <tr><th className="py-1.5 font-normal">Period</th><th className="text-right font-normal">Your policy</th><th className="text-right font-normal">All VOO</th><th className="text-right font-normal">Old rules</th>
              <th className="text-right font-normal">Worst drop (policy / VOO / old)</th><th className="text-right font-normal">Fees (policy / VOO / old)</th></tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={r.window} className="border-t border-line">
                <td className="py-2">{r.window}<span className="block text-xs text-faint">put in {fmtSGD(r.invested)}</span></td>
                <td className="num text-right">{irr(r.engine_irr)}/yr<span className="block text-xs text-faint">{fmtSGD(r.engine_final)}</span></td>
                <td className="num text-right text-dim">{irr(r.voo_irr)}/yr<span className="block text-xs text-faint">{fmtSGD(r.voo_final)}</span></td>
                <td className="num text-right text-dim">{irr(r.old_irr)}/yr<span className="block text-xs text-faint">{fmtSGD(r.old_final)}</span></td>
                <td className="num text-right text-dim">{dd(r.engine_dd)} / {dd(r.voo_dd)} / {dd(r.old_dd)}</td>
                <td className="num text-right text-dim">{fmtSGD(r.engine_fees)} / {fmtSGD(r.voo_fees)} / {fmtSGD(r.old_fees)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-4 flex gap-2 rounded-xl bg-raised px-3 py-2.5 text-sm text-dim"><Info size={16} className="mt-0.5 shrink-0" />{data.conclusion}</p>
      <SourceLine source="Yahoo total-return prices" notes={a.notes} />
    </Panel>
  );
}

// ---------- 4. signal test (moved from Insights) ----------

function SignalTest() {
  const bt = useApi<Backtest>("/backtest");
  if (bt.error) return <ErrorState message={bt.error} onRetry={bt.reload} />;
  if (!bt.data) return <Skeleton className="h-[420px]" />;
  return <BacktestPanel b={bt.data} />;
}

function BacktestPanel({ b }: { b: Backtest }) {
  const trim = b.overall["TRIM / EXIT"], hold = b.overall.HOLD;
  const trimWorks = trim?.avg_excess != null && trim.avg_excess < 0;
  const holdWorks = hold?.avg_excess != null && hold.avg_excess > 0;
  return (
    <Panel>
      <h4 className="font-semibold">Did the price signals work?</h4>
      <p className="mt-1 text-sm text-dim">Signals replayed weekly on your holdings over about 2 years. Each is scored by the next {b.horizon_days} trading days vs. SPY or STI.</p>
      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        <Verdict label="After Weak trend (TRIM / EXIT)" s={trim} good={trimWorks} goodText="Stocks then lagged, so trimming helped" badText="Stocks then beat the market on average" />
        <Verdict label="After On track (HOLD)" s={hold} good={holdWorks} goodText="Stocks then beat the market" badText="Stocks then lagged the market" />
      </div>
      <div className="mt-4 flex gap-2 rounded-xl bg-raised px-3 py-2.5 text-sm text-dim">
        <Info size={16} className="mt-0.5 shrink-0" />
        {trimWorks ? "The weak-trend signal has added value on your holdings in this test. It is still a short test on few stocks: treat it as a prompt to review, not a reason to sell."
          : "On your holdings, the weak-trend signal has not reliably predicted underperformance. Use it as a prompt to check the news and facts, not as an automatic sell."}
      </div>
      <div className="mt-4 max-h-56 overflow-y-auto">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-panel text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Stock</th><th className="text-right font-normal">Weak-trend count</th><th className="text-right font-normal">After</th><th className="text-right font-normal">Last</th></tr></thead>
          <tbody>
            {b.holdings.map((h) => (
              <tr key={h.ticker} className="border-t border-line">
                <td className="py-1.5">{h.ticker.replace(".SI", "")}</td>
                <td className="num text-right text-dim">{h.trim_exit.n}</td>
                <td className="text-right"><Delta v={h.trim_exit.avg_excess} /></td>
                <td className="text-right text-dim">{fmtDate(h.last_trim)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function Verdict({ label, s, good, goodText, badText }: { label: string; s?: { n: number; avg_excess: number | null; hit_rate: number | null }; good: boolean; goodText: string; badText: string }) {
  if (!s || !s.n) return <div className="rounded-xl bg-raised p-3 text-sm text-dim">{label}: no cases</div>;
  return (
    <div className="rounded-xl bg-raised p-3 ring-1 ring-line">
      <p className="text-xs text-dim">{label}</p>
      <p className="mt-1 flex items-baseline gap-2"><Delta v={s.avg_excess} className="text-xl font-semibold" /><span className="text-xs text-faint">avg vs market</span></p>
      <p className="mt-1 text-xs text-dim">Right <span className="num text-fg">{Math.round((s.hit_rate ?? 0) * 100)}%</span> of {s.n} times</p>
      <p className="mt-2 flex gap-1.5 text-xs">{good ? <CheckCircle size={14} className="shrink-0 text-accent" /> : <WarningCircle size={14} className="shrink-0 text-warn" />}{good ? goodText : badText}</p>
    </div>
  );
}

// ---------- 5. dip study (read-only) ----------

function DipStudy() {
  const { data, error, reload } = useApi<Dips>("/dips");
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Skeleton className="h-48" />;
  const trigPct = Math.abs(Math.round(data.cfg.trigger * 100));
  return (
    <Panel>
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="font-semibold">Dip-buy rule</h4><GradeBadge grade={data.grade} />
      </div>
      <p className="mt-1 max-w-[75ch] text-sm text-dim">A stock {trigPct}% or more below its 52-week high that is still above its 200-day average. Live calls are on the Plan page; this is the record.</p>
      <DipStats st={data.stats} />
      {data.suggestions.length === 0 && data.log.length === 0 ? <p className="mt-4 text-sm text-dim">No rule calls yet.</p> : <DipCalls d={data} />}
    </Panel>
  );
}

// ---------- 6. news catalysts (moved from Insights) ----------

type Flag = { ticker: string; flagged: string; title: string; link: string | null; source: string | null; kind: string; materiality: string;
  why: string; trading_days: number; matured: boolean; excess: number | null };
type Cat = { summary: { flags: number; matured: number; avg_excess: number | null; hit_rate: number | null; last_scan: string | null }; flags: Flag[] };

function CatalystPanel({ aiOn }: { aiOn: boolean }) {
  const { data, error, reload } = useApi<Cat>("/catalysts");
  const [busy, setBusy] = useState(false);
  const [scanMsg, setScanMsg] = useState<string | null>(null);
  const scan = async () => {
    setBusy(true); setScanMsg(null);
    try {
      const res = await api<{ new_flags: number }>("/catalysts/scan", { method: "POST" });
      setScanMsg(res.new_flags > 0 ? `Found ${res.new_flags} new catalyst flag${res.new_flags > 1 ? "s" : ""}.` : "Scan complete — no new material catalysts.");
      reload();
    } catch (e: any) { setScanMsg(e.message); }
    finally { setBusy(false); }
  };
  if (error) return <ErrorState message={error} onRetry={reload} />;
  const s = data?.summary;
  return (
    <Panel>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-[70ch]">
          <h4 className="flex items-center gap-2 font-semibold"><Newspaper size={18} /> News catalysts (paper tracking)</h4>
          <p className="mt-1 text-sm text-dim">Once a day Claude reads new headlines for your stocks and flags material partnerships, contracts, launches and approvals.
            Each flag is checked against SPY after 60 trading days. Flags do not change your plan until this record shows they work.</p>
        </div>
        <Button variant="ghost" onClick={scan} disabled={busy || !aiOn}>{busy ? "Reading news..." : !aiOn ? "Needs Claude API key" : "Scan now"}</Button>
      </div>
      {scanMsg && <p className="mt-2 text-xs text-dim">{scanMsg}</p>}
      {!data ? <Skeleton className="mt-4 h-24" /> : (
        <>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Flags logged</p><p className="num mt-1 text-xl font-semibold">{s!.flags}</p></div>
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Judged (60 days)</p><p className="num mt-1 text-xl font-semibold">{s!.matured}</p></div>
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Avg vs SPY</p><p className="mt-1 text-xl font-semibold">{s!.avg_excess == null ? <span className="text-faint">-</span> : <Delta v={s!.avg_excess} />}</p></div>
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Beat SPY</p><p className="num mt-1 text-xl font-semibold">{s!.hit_rate == null ? <span className="text-faint">-</span> : `${Math.round(s!.hit_rate * 100)}%`}</p></div>
          </div>
          <p className="mt-2 text-xs text-faint">Last scan {s!.last_scan ?? "not yet"}. Needs about 20 judged flags before the numbers mean much.</p>
          {data.flags.length === 0 ? <p className="mt-4 text-sm text-dim">No catalysts flagged yet.</p> : (
            <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-4 grid gap-2">
              {data.flags.slice(0, 12).map((f) => (
                <motion.li key={f.ticker + f.title} variants={stagger.child} className="grid gap-1 rounded-xl bg-raised px-3 py-2.5 text-sm sm:grid-cols-[1fr_auto] sm:items-center sm:gap-4">
                  <span className="min-w-0">
                    <span className="font-medium">{f.ticker}</span>
                    <span className="ml-2 rounded-full bg-white/5 px-2 py-0.5 text-xs text-dim">{f.kind} · {f.materiality}</span>
                    {f.link ? (
                      <a href={f.link} target="_blank" rel="noreferrer" className="mt-1 flex items-start gap-1.5 text-dim hover:text-accent">{f.title}<ArrowSquareOut size={13} className="mt-1 shrink-0" /></a>
                    ) : (
                      <span className="mt-1 block text-dim">{f.title}</span>
                    )}
                    <span className="block text-xs text-faint">{f.why} · flagged {fmtDate(f.flagged)}</span>
                  </span>
                  <span className="text-right text-xs">
                    {f.excess == null ? <span className="text-faint">waiting</span> : <><Delta v={f.excess} /> <span className="text-faint">vs SPY</span></>}
                    <span className="block text-faint">{f.matured ? "judged" : `day ${f.trading_days} of 60`}</span>
                  </span>
                </motion.li>
              ))}
            </motion.ul>
          )}
        </>
      )}
    </Panel>
  );
}

// ---------- 7. costs (moved from Plan) ----------

type CostMonth = { month: string; orders: number; traded_usd: number; fee_usd: number; fee_sgd: number; fx_cost_sgd: number;
  converted_sgd: number; deposited_sgd: number; total_sgd: number; pct_of_money: number | null; small_orders: number };
type Costs = {
  since: string; fee_schedule: string; fx_days_covered: number; fx_days_total: number;
  scan: { running: boolean; done: number; total: number };
  total: CostMonth & { platform_usd: number; tax_usd: number; other_usd: number; fee_pct_traded: number | null; avg_fx_cost_pct: number | null };
  months: CostMonth[];
  fx: { date: string; sgd: number; usd: number; rate: number; market_rate: number; cost_sgd: number; cost_pct: number }[];
};

function CostsPanel({ live }: { live: boolean }) {
  const { data, error, reload } = useApi<Costs>(live ? "/costs" : null);
  // keep refreshing while the one-time conversion scan fills in
  useEffect(() => {
    if (!data?.scan?.running) return;
    const id = setTimeout(reload, 15000);
    return () => clearTimeout(id);
  }, [data, reload]);
  if (!live) return <LiveNeeded what="Trading fees and FX costs" />;
  const t = data?.total;
  const fxPending = data && data.fx_days_covered < data.fx_days_total;
  return (
    <Panel>
      <h4 className="font-semibold">What trading has cost you</h4>
      <p className="mt-1 text-sm text-dim">Every order since {data ? fmtDate(data.since) : "your first trade"}: fees exactly as moomoo charged them (US and SGX), and the currency-conversion cost versus the market rate that day.</p>
      {error ? <div className="mt-4"><ErrorState message={error} onRetry={reload} /></div> : !data || !t ? <Skeleton className="mt-4 h-40" /> : (
        <>
          <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Total cost</p><p className="num mt-1 text-2xl font-semibold text-warn">{fmtSGD2(t.total_sgd)}</p>
              <p className="text-xs text-faint">{t.pct_of_money != null ? `${(t.pct_of_money * 100).toFixed(2)}% of money put in` : ""}</p></div>
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Trading fees</p><p className="num mt-1 text-xl font-semibold">{fmtSGD2(t.fee_sgd)}</p>
              <p className="text-xs text-faint">on {t.orders} orders{t.fee_pct_traded != null ? ` · ${(t.fee_pct_traded * 100).toFixed(2)}% of traded` : ""}</p></div>
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Currency conversion</p><p className="num mt-1 text-xl font-semibold">{fmtSGD2(t.fx_cost_sgd)}</p>
              <p className="text-xs text-faint">{t.avg_fx_cost_pct != null ? `${(t.avg_fx_cost_pct * 100).toFixed(2)}% avg vs market rate` : "no conversions found yet"}</p></div>
            <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">High-fee small orders</p><p className="num mt-1 text-xl font-semibold">{t.small_orders} of {t.orders}</p>
              <p className="text-xs text-faint">under ~US$99 with ≥0.5% fee drag</p></div>
          </div>
          {fxPending && (
            <p className="mt-3 text-xs text-dim">Reading conversion history from moomoo ({data.fx_days_covered} of {data.fx_days_total} days, one-time, about 10 minutes at moomoo's speed limit). Conversion costs fill in as it goes.</p>
          )}
          <p className="mt-3 text-xs text-faint">Fee breakdown (USD equiv): platform US${t.platform_usd.toFixed(2)} · GST US${t.tax_usd.toFixed(2)} · other US${t.other_usd.toFixed(2)}. {data.fee_schedule} Conversion cost is an estimate: moomoo's rate vs the market's daily closing rate.</p>

          <table className="mt-4 w-full text-sm">
            <thead className="text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Month</th><th className="text-right font-normal">Orders</th><th className="text-right font-normal">Fees</th><th className="text-right font-normal">Conversion</th><th className="text-right font-normal">Total</th><th className="hidden text-right font-normal sm:table-cell">% of money</th></tr></thead>
            <tbody>
              {data.months.map((m) => (
                <tr key={m.month} className="border-t border-line">
                  <td className="py-1.5">{monthLabel(m.month, "short")}</td>
                  <td className="num text-right text-dim">{m.orders}</td>
                  <td className="num text-right">{fmtSGD2(m.fee_sgd)}</td>
                  <td className="num text-right">{fmtSGD2(m.fx_cost_sgd)}</td>
                  <td className="num text-right font-medium">{fmtSGD2(m.total_sgd)}</td>
                  <td className="num hidden text-right text-dim sm:table-cell">{m.pct_of_money != null ? `${(m.pct_of_money * 100).toFixed(2)}%` : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {data.fx.length > 0 && (
            <details className="mt-3 text-sm">
              <summary className="cursor-pointer text-dim hover:text-fg">Each currency conversion ({data.fx.length})</summary>
              <ul className="mt-2 grid gap-1">
                {data.fx.map((f, idx) => (
                  <li key={`${f.date}-${idx}`} className="num flex flex-wrap justify-between gap-2 rounded-lg bg-raised px-3 py-1.5 text-xs">
                    <span>{fmtDate(f.date)}: S${f.sgd.toFixed(2)} ↔ US${f.usd.toFixed(2)} at {f.rate}</span>
                    <span className="text-dim">market {f.market_rate.toFixed(4)} · cost {fmtSGD2(f.cost_sgd)} ({(f.cost_pct * 100).toFixed(2)}%)</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
          <SourceLine source="moomoo order fees and cash flows" />
        </>
      )}
    </Panel>
  );
}

// ---------- 8. tax ----------

type Tax = {
  dividends: { year: number; ticker: string; currency: string; gross: number; gross_usd: number; withheld_usd: number }[];
  totals: { gross_usd: number; withheld_usd: number; withheld_sgd: number };
  drag: { ticker: string; yield: number | null; withholding: number; drag_pct: number; drag_sgd_year: number; value_sgd: number; fund: boolean }[];
  portfolio_drag_pct: number; portfolio_drag_sgd_year: number; exus_fund_drag_pct: number; exus_fund: string;
  estate: { us_situs_usd: number; exemption_usd: number; share: number; note: string };
  notes: string[]; as_of: string;
};

function TaxPanel({ live }: { live: boolean }) {
  const { data, error, reload } = useApi<Tax>(live ? "/tax" : null);
  if (!live) return <LiveNeeded what="Dividend tax and US estate-tax summary" />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Skeleton className="h-80" />;
  const years = [...new Set(data.dividends.map((d) => d.year))].sort((a, b) => b - a);
  const e = data.estate;
  return (
    <Panel>
      <p className="max-w-[75ch] text-sm text-dim">The US keeps 30% of dividends paid by US-listed securities to Singapore investors (15% internally inside Ireland-domiciled SGX UCITS ETFs like XUS.SI / XWR.SI; 0% on local Singapore shares). General information, not tax advice.</p>
      <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Metric label="Dividends received" value={`US$${data.totals.gross_usd.toFixed(2)}`} sub="before tax, all years" />
        <Metric label="Tax withheld" value={fmtSGD2(data.totals.withheld_sgd)} sub={`US$${data.totals.withheld_usd.toFixed(2)}`} />
        <Metric label="Expected drag a year" value={`${(data.portfolio_drag_pct * 100).toFixed(2)}%`} sub={`about ${fmtSGD2(data.portfolio_drag_sgd_year)} a year`} />
        <Metric label={`If you held ${data.exus_fund}`} value={`${(data.exus_fund_drag_pct * 100).toFixed(2)}%`} sub="its drag a year, for comparison" />
      </div>

      <div className="mt-5 grid items-start gap-5 lg:grid-cols-2">
        <div>
          <h4 className="text-sm text-dim">Dividends by year</h4>
          {years.length === 0 ? <p className="mt-2 text-sm text-dim">No dividends found yet.</p> : (
            <table className="mt-2 w-full text-sm">
              <thead className="text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Year</th><th className="font-normal">Holding</th><th className="text-right font-normal">Received</th><th className="text-right font-normal">Withheld</th></tr></thead>
              <tbody>
                {years.map((y) => data.dividends.filter((d) => d.year === y).sort((a, b) => b.gross_usd - a.gross_usd).map((d, i) => (
                  <tr key={`${y}${d.ticker}`} className={i === 0 ? "border-t border-line" : ""}>
                    <td className="py-1 text-dim">{i === 0 ? y : ""}</td>
                    <td>{d.ticker.replace(".SI", "")}</td>
                    <td className="num text-right">{d.currency === "SGD" ? "S$" : "US$"}{d.gross.toFixed(2)}</td>
                    <td className="num text-right text-dim">{d.withheld_usd > 0 ? `US$${d.withheld_usd.toFixed(2)}` : "-"}</td>
                  </tr>
                )))}
              </tbody>
            </table>
          )}
        </div>
        <div>
          <h4 className="text-sm text-dim">Expected tax drag per holding</h4>
          <table className="mt-2 w-full text-sm">
            <thead className="text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Holding</th><th className="text-right font-normal">Yield</th><th className="text-right font-normal">Drag a year</th><th className="text-right font-normal">S$ a year</th></tr></thead>
            <tbody>
              {[...data.drag].sort((a, b) => b.drag_sgd_year - a.drag_sgd_year).map((r) => (
                <tr key={r.ticker} className="border-t border-line">
                  <td className="py-1">{r.ticker.replace(".SI", "")} {r.fund && <span className="text-xs text-faint">fund</span>}</td>
                  <td className="num text-right text-dim">{r.yield != null ? `${(r.yield * 100).toFixed(2)}%` : "-"}</td>
                  <td className="num text-right text-dim">{(r.drag_pct * 100).toFixed(2)}%</td>
                  <td className="num text-right">S${r.drag_sgd_year.toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="mt-6 rounded-xl bg-raised p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h4 className="text-sm font-medium">US estate-tax meter</h4>
          <span className="num text-sm">US${Math.round(e.us_situs_usd).toLocaleString()} <span className="text-faint">of US${e.exemption_usd.toLocaleString()} exempt</span></span>
        </div>
        <div className="mt-3 h-2 overflow-hidden rounded-full bg-white/[0.06]" role="meter" aria-valuemin={0} aria-valuemax={e.exemption_usd} aria-valuenow={Math.round(e.us_situs_usd)} aria-label="US-situs assets against the US$60,000 exemption">
          <div className={`h-full rounded-full ${e.share >= 1 ? "bg-warn" : "bg-accent/70"}`} style={{ width: `${Math.min(100, e.share * 100)}%` }} />
        </div>
        <p className="mt-2 text-xs text-dim">{Math.round(e.share * 100)}% of the exemption used. {e.note}</p>
      </div>
      <SourceLine source="moomoo cash flows, Yahoo yields" asOf={data.as_of} notes={data.notes} />
    </Panel>
  );
}

// ---------- 9. how bad can it get ----------

type Risk = {
  market_beta: number | null; crash_30_pct: number; after_30_sgd: number;
  worst_drop_pct: number; worst_drop_sgd: number; peak: string; trough: string; recovered: string | null;
  window: { start: string; end: string }; value_sgd: number;
  proxies: Record<string, { proxy: string; how: string; beta?: number }>; episodes: { name: string; drop_pct: number }[];
  notes: string[]; as_of: string;
};

function RiskPanel() {
  const { data, error, reload } = useApi<Risk>("/risk");
  const pol = useApi<{ crash_plan: string; profile: { max_loss_sgd: number | null } }>("/policy");
  const [scenario, setScenario] = useState(false);
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Skeleton className="h-64" />;
  const yr = (s: string) => new Date(s).getFullYear();
  const maxLoss = pol.data?.profile.max_loss_sgd;
  const proxies = Object.entries(data.proxies);
  return (
    <Panel>
      <p className="max-w-[75ch] text-sm text-dim">Your current mix replayed through market history from {yr(data.window.start)} to {yr(data.window.end)}, to show the largest fall it would have taken.</p>
      <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Metric label="Worst drop" value={`${(data.worst_drop_pct * 100).toFixed(0)}%`} sub={`${fmtDate(data.peak)} ${yr(data.peak)} to ${fmtDate(data.trough)} ${yr(data.trough)}`} />
        <Metric label="In today's money" value={`-${fmtSGD(data.worst_drop_sgd)}`} sub={`on ${fmtSGD(data.value_sgd)}`} warn={maxLoss != null && Math.abs(data.worst_drop_sgd) > maxLoss} />
        <Metric label="Back to the old high" value={data.recovered ? `${yr(data.recovered)}` : "not yet"} sub={data.recovered ? fmtDate(data.recovered) : undefined} />
        <Metric label="Largest drop you said you could sit through" value={maxLoss != null ? fmtSGD(maxLoss) : "not set"} sub={maxLoss == null ? "set it under Plan > Policy" : undefined} />
      </div>
      <h4 className="mt-5 text-sm text-dim">Past falls with this mix</h4>
      <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
        {data.episodes.map((ep) => (
          <li key={ep.name} className="num flex justify-between gap-3 rounded-lg bg-raised px-3 py-1.5 text-sm">
            <span>{ep.name}</span><span className="text-down">{(ep.drop_pct * 100).toFixed(0)}% · -{fmtSGD(ep.drop_pct * data.value_sgd)}</span>
          </li>
        ))}
      </ul>
      {proxies.length > 0 && (
        <details className="mt-3 text-xs text-dim">
          <summary className="cursor-pointer hover:text-fg">Stand-ins for holdings with short histories ({proxies.length})</summary>
          <ul className="mt-1.5 grid gap-1 pl-4">{proxies.map(([t, p]) => <li key={t}>{t.replace(".SI", "")}: {p.how}</li>)}</ul>
        </details>
      )}

      <div className="mt-5 rounded-xl bg-raised p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h4 className="text-sm font-medium">Your crash plan</h4>
            <p className="mt-1 text-sm text-dim">{pol.data?.crash_plan ?? "…"}</p>
          </div>
          <Button variant="ghost" onClick={() => setScenario((s) => !s)}>What if markets fall 30%?</Button>
        </div>
        {scenario && (
          <div className="mt-4 grid gap-3 border-t border-line pt-4 sm:grid-cols-3">
            <Metric label="Today" value={fmtSGD(data.value_sgd)} />
            <Metric label="After a 30% market fall" value={fmtSGD(data.after_30_sgd)} sub={`about ${Math.round(Math.abs(data.crash_30_pct) * 100)}% down${data.market_beta != null ? `: this mix moves ${data.market_beta.toFixed(1)}x the market` : ""}`} />
            <div className="rounded-xl bg-panel p-3 ring-1 ring-line">
              <p className="text-xs text-dim">What you wrote you would do</p>
              <p className="mt-1 text-sm">{pol.data?.crash_plan ?? "No crash plan written yet."}</p>
            </div>
          </div>
        )}
      </div>
      <SourceLine source="Yahoo total-return history" asOf={data.as_of} notes={data.notes} />
    </Panel>
  );
}

// ---------- 10. alerts (moved from Insights) ----------

function AlertsPanel({ telegram }: { telegram: boolean }) {
  const al = useApi<{ t: number; title: string; body: string }[]>("/alerts");
  const [err, setErr] = useState<string | null>(null);
  const sendTest = async () => {
    setErr(null);
    try { await api("/alerts/test", { method: "POST" }); al.reload(); }
    catch (e: any) { setErr(e.message); }
  };
  return (
    <Panel>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h4 className="font-semibold">Alerts</h4>
          <p className="mt-1 text-sm text-dim">Windows notification when your monthly plan is ready on deposit day, a dip-buy rule triggers, or a major CPI, jobs, GDP, PCE or FOMC release is within 24 hours. Checked every 10 minutes while Pivot is open.
            {!telegram && " Add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to .env to also get them on your phone."}</p>
        </div>
        <Button variant="ghost" onClick={sendTest}><BellRinging size={16} /> Send test alert</Button>
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-down">{err}</p>}
      {al.data && al.data.length > 0 && (
        <ul className="mt-4 grid gap-2">
          {al.data.slice(0, 8).map((a) => (
            <li key={a.t} className="rounded-xl bg-raised px-3 py-2 text-sm">
              <span className="font-medium">{a.title}</span>
              <span className="ml-2 text-xs text-faint">{new Date(a.t * 1000).toLocaleString("en-SG", { dateStyle: "medium", timeStyle: "short" })}</span>
              <p className="text-dim">{a.body}</p>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
