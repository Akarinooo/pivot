import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowSquareOut, Check, Circle, Eye, Sparkle, TrendDown, TrendUp } from "@phosphor-icons/react";
import { api, fmtDate, fmtUSD, useApi, type Portfolio, type Report as R } from "../api";
import { Button, Delta, ErrorState, Panel, SignalBadge, actionLabel, Skeleton, easeOut, stagger } from "../ui";

export function Report({ portfolio, ticker, setTicker, aiOn }: {
  portfolio: Portfolio | null; ticker: string | null; setTicker: (t: string) => void; aiOn: boolean;
}) {
  const positions = portfolio?.positions ?? [];
  const order = { "TRIM / EXIT": 0, ADD: 1, WATCH: 2, HOLD: 3 };
  const sorted = [...positions].sort((a, b) => order[a.signal] - order[b.signal] || a.score - b.score);
  const current = ticker ?? sorted[0]?.code ?? null;
  const { data, error, loading, reload } = useApi<R>(current ? `/report/${encodeURIComponent(current)}` : null);
  const external = current && !positions.some((p) => p.code === current);
  const list = external ? [{ code: current!, signal: data?.position?.signal } as any, ...sorted] : sorted;

  if (!current) {
    return <Panel><p className="text-sm text-dim">No holdings to report on yet. Press Ctrl+K to search any stock or ETF.</p></Panel>;
  }

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[240px_1fr] [&>*]:min-w-0">
      <nav aria-label="Holdings" className="flex gap-2 overflow-x-auto lg:sticky lg:top-20 lg:max-h-[calc(100dvh-6rem)] lg:flex-col lg:overflow-y-auto">
        {list.map((p) => (
          <button key={p.code} onClick={() => setTicker(p.code)}
            className={`relative flex shrink-0 items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left text-sm transition-colors ${p.code === current ? "" : "hover:bg-white/[0.04]"}`}>
            {p.code === current && <motion.span layoutId="report-active" className="absolute inset-0 rounded-xl border border-accent/30 bg-accent/[0.07]" transition={{ type: "spring", stiffness: 200, damping: 26 }} />}
            <span className="relative font-medium">{p.code.replace(".SI", "")}</span>
            <span className="relative">{p.signal ? <SignalBadge signal={p.signal} /> : <span className="text-xs text-faint">{loading ? "Loading" : "No signal"}</span>}</span>
          </button>
        ))}
      </nav>

      <AnimatePresence mode="wait">
        <motion.div key={current} initial={{ opacity: 0, x: 16 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -16 }}
          transition={{ duration: 0.35, ease: easeOut }} className="grid min-w-0 gap-5">
          {error ? <ErrorState message={error} onRetry={reload} /> : !data ? <ReportSkeleton /> : <ReportBody r={data} aiOn={aiOn} />}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}

function ReportBody({ r, aiOn }: { r: R; aiOn: boolean }) {
  const p = r.position;
  const s = r.insider_summary;
  const hasStockMeta = !!s || !!r.earnings.next_date || r.earnings.history.length > 0 || r.analysts.length > 0;
  return (
    <>
      <Panel>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-3xl font-semibold tracking-tight">{r.ticker}</h2>
            {p && <p className="mt-1 text-sm text-dim">Score <span className="num text-fg">{p.score > 0 ? "+" : ""}{p.score}</span>
              {r.held ? <> · P/L <Delta v={p.pl_pct} /> · {actionLabel(p)}</> : <> · Not in your portfolio</>}</p>}
          </div>
          <div className="flex items-center gap-2">
            {!r.held && <WatchButton ticker={r.ticker} />}
            {p && <SignalBadge signal={p.signal} />}
          </div>
        </div>
        {p && (
          <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-5 grid gap-2 sm:grid-cols-2">
            {p.reasons.map((x) => <motion.li key={x} variants={stagger.child} className="rounded-xl bg-raised px-3 py-2.5 text-sm">{x}</motion.li>)}
          </motion.ul>
        )}
        {aiOn ? <AISummary ticker={r.ticker} /> : <p className="mt-5 text-xs text-faint">Add ANTHROPIC_API_KEY to .env to enable AI summaries.</p>}
      </Panel>

      {hasStockMeta ? (
        <>
          <div className="grid items-start gap-5 xl:grid-cols-[1.4fr_1fr] [&>*]:min-w-0">
            <Panel delay={0.05}>
              <h3 className="font-semibold">News, last 14 days</h3>
              {r.news.length === 0 ? <p className="mt-3 text-sm text-dim">No recent headlines found for this stock.</p> : (
                <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-3 grid gap-1">
                  {r.news.map((n) => <NewsRow key={n.title} n={n} />)}
                </motion.ul>
              )}
            </Panel>
            <div className="grid content-start gap-5">
              <Panel delay={0.1}>
                <h3 className="font-semibold">Insider trades, 90 days</h3>
                {!s ? <p className="mt-3 text-sm text-dim">No insider data (common for non-US stocks).</p> : (
                  <div className="mt-4 grid grid-cols-2 gap-3">
                    <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Bought</p><p className="num mt-1 text-lg font-semibold text-accent">{fmtUSD(s.buy.value)}</p><p className="text-xs text-faint">{s.buy.count} trades</p></div>
                    <div className="rounded-xl bg-raised p-3"><p className="text-xs text-dim">Sold</p><p className="num mt-1 text-lg font-semibold text-down">{fmtUSD(s.sell.value)}</p><p className="text-xs text-faint">{s.sell.count} trades</p></div>
                  </div>
                )}
                <p className="mt-3 text-xs text-faint">Open-market trades from SEC Form 4. Awards and gifts excluded.</p>
              </Panel>
              <Panel delay={0.15}>
                <h3 className="font-semibold">Earnings</h3>
                <p className="mt-2 text-sm text-dim">Next report <span className="text-fg">{fmtDate(r.earnings.next_date)}</span></p>
                {r.earnings.history.length > 0 && (
                  <div className="mt-3 grid grid-cols-4 gap-2">
                    {r.earnings.history.map((h) => (
                      <div key={h.quarter} className="rounded-xl bg-raised p-2 text-center">
                        <p className="text-[11px] text-faint">{fmtDate(h.quarter)}</p>
                        <Delta v={h.surprisePercent} className="text-sm" />
                      </div>
                    ))}
                  </div>
                )}
                <p className="mt-2 text-xs text-faint">EPS vs. analyst estimate, last four quarters</p>
              </Panel>
            </div>
          </div>

          <Panel delay={0.2}>
            <h3 className="font-semibold">Analyst actions, 90 days</h3>
            {r.analysts.length === 0 ? <p className="mt-3 text-sm text-dim">No analyst rating changes.</p> : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[560px] text-sm">
                  <thead className="text-left text-xs text-faint"><tr><th className="py-2 font-normal">Date</th><th className="font-normal">Firm</th><th className="font-normal">Action</th><th className="font-normal">Rating</th><th className="text-right font-normal">Target</th></tr></thead>
                  <tbody>
                    {r.analysts.map((a, i) => (
                      <tr key={i} className="border-t border-line">
                        <td className="py-2 text-dim">{fmtDate(a.GradeDate)}</td>
                        <td>{a.Firm}</td>
                        <td><ActionTag a={a.Action} /></td>
                        <td className="text-dim">{a.FromGrade ? `${a.FromGrade} to ` : ""}<span className="text-fg">{a.ToGrade}</span></td>
                        <td className="num text-right">{a.priorPriceTarget ? `${a.priorPriceTarget} to ` : ""}{a.currentPriceTarget ?? "-"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </>
      ) : (
        <>
          <Panel delay={0.05}>
            <h3 className="font-semibold">News, last 14 days</h3>
            {r.news.length === 0 ? <p className="mt-3 text-sm text-dim">No recent headlines found for this fund or security.</p> : (
              <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-3 grid gap-1">
                {r.news.map((n) => <NewsRow key={n.title} n={n} />)}
              </motion.ul>
            )}
          </Panel>
          <p className="px-1 text-xs text-faint">SEC Form 4 insider filings, quarterly earnings surprises, and single-stock analyst targets do not apply to index funds or this listing.</p>
        </>
      )}
    </>
  );
}

function WatchButton({ ticker }: { ticker: string }) {
  const { data, reload } = useApi<{ code: string }[]>("/watchlist");
  const [busy, setBusy] = useState(false);
  const on = !!data?.some((w) => w.code === ticker);
  const toggle = async () => {
    setBusy(true);
    try { await api(`/watchlist/${encodeURIComponent(ticker)}`, { method: on ? "DELETE" : "POST" }); reload(); }
    catch {}
    finally { setBusy(false); }
  };
  return <Button variant="ghost" onClick={toggle} disabled={!data || busy}>{on ? <><Check size={16} /> Watching</> : <><Eye size={16} /> Watch</>}</Button>;
}

function ActionTag({ a }: { a: string }) {
  const m: Record<string, [string, string]> = { up: ["Upgrade", "text-accent"], down: ["Downgrade", "text-down"], init: ["Initiated", "text-dim"], main: ["Maintained", "text-dim"], reit: ["Reiterated", "text-dim"] };
  const [label, cls] = m[a] ?? [a, "text-dim"];
  return <span className={cls}>{label}</span>;
}

export function NewsRow({ n }: { n: R["news"][number] }) {
  const Icon = n.tone === "positive" ? TrendUp : n.tone === "negative" ? TrendDown : Circle;
  const cls = n.tone === "positive" ? "text-accent" : n.tone === "negative" ? "text-down" : "text-faint";
  const inner = (
    <>
      <Icon size={16} weight={n.tone === "neutral" ? "regular" : "bold"} className={`mt-0.5 shrink-0 ${cls}`} aria-label={n.tone} />
      <span className="min-w-0 flex-1">
        <span className={`text-sm leading-snug ${n.link ? "group-hover:text-accent" : ""}`}>{n.title}</span>
        <span className="mt-0.5 block text-xs text-faint">{fmtDate(n.date)} · {n.source}</span>
      </span>
      {n.link && <ArrowSquareOut size={14} className="mt-1 shrink-0 text-faint opacity-0 transition-opacity group-hover:opacity-100" />}
    </>
  );
  return (
    <motion.li variants={stagger.child}>
      {n.link ? (
        <a href={n.link} target="_blank" rel="noreferrer" className="group flex gap-3 rounded-xl px-2 py-2.5 transition-colors hover:bg-white/[0.04]">{inner}</a>
      ) : (
        <div className="flex gap-3 rounded-xl px-2 py-2.5">{inner}</div>
      )}
    </motion.li>
  );
}

function AISummary({ ticker }: { ticker: string }) {
  const [state, setState] = useState<{ text?: string; tokens?: string; err?: string; busy?: boolean }>({});
  const run = async () => {
    setState({ busy: true });
    try {
      const r = await api<{ text: string; input_tokens: number; output_tokens: number }>(`/ai/${encodeURIComponent(ticker)}`, { method: "POST" });
      setState({ text: r.text, tokens: `${r.input_tokens.toLocaleString()} in / ${r.output_tokens.toLocaleString()} out tokens` });
    } catch (e: any) { setState({ err: e.message }); }
  };
  return (
    <div className="mt-5">
      {!state.text && <Button onClick={run} disabled={state.busy}><Sparkle size={16} weight="fill" /> {state.busy ? "Reading the facts..." : "AI summary"}</Button>}
      {state.busy && <div className="mt-4 grid gap-2"><div className="shimmer h-3 w-11/12 rounded" /><div className="shimmer h-3 w-4/5 rounded" /><div className="shimmer h-3 w-2/3 rounded" /></div>}
      {state.err && <p className="mt-3 text-sm text-down">{state.err}</p>}
      <AnimatePresence>
        {state.text && (
          <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} transition={{ duration: 0.5, ease: easeOut }}
            className="overflow-hidden rounded-xl border border-accent/20 bg-accent/[0.05] p-4">
            <p className="mb-2 flex items-center gap-2 text-xs text-accent"><Sparkle size={14} weight="fill" /> Claude summary, from the facts on this page</p>
            <div className="whitespace-pre-wrap text-sm leading-relaxed">{state.text}</div>
            <p className="mt-3 text-xs text-faint">{state.tokens}</p>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function ReportSkeleton() {
  return <div className="grid gap-5"><Skeleton className="h-56" /><div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]"><Skeleton className="h-80" /><Skeleton className="h-80" /></div></div>;
}
