import { useEffect, useMemo, useState, type ChangeEvent, type FormEvent, type ReactNode } from "react";
import { motion } from "motion/react";
import { CalendarCheck, CheckCircle, Circle, Copy, FloppyDisk, Info, ShieldCheck, WarningCircle } from "@phosphor-icons/react";
import { api, fmtDate, fmtDateYear, fmtSGD, fmtSGD2, useApi } from "../api";
import { Button, Delta, ErrorState, GradeBadge, Panel, Pills, Skeleton, stagger } from "../ui";
import { DipCalls, DipStats, NextPreview, SourceLine, SwapList, formatOrderCopy, formatOrderSub, monthLabel, type Dips, type Grade, type NextPlan, type Swap } from "./parts";

// ---------- payload types ----------

type Line = { ticker: string; bucket: string; sgd: number; usd: number | null; price: number | null; shares: number | null; fee_usd: number | null; fee_sgd: number; fx_sgd: number;
  why: string; why_not: string[]; grade: Grade; role?: string; checks?: string[]; swap?: Swap | null };
type Limit = { kind: "stock" | "sector" | "count" | string; name: string; value: number; cap: number; breached: boolean; why: string };
type TradeRow = { ticker: string; sgd: number; fee_sgd: number };
type PlanData = {
  month: string; usdsgd: number; next?: NextPlan | null;
  deposit: { amount_sgd: number; detected: { date: string; sgd: number } | null; source: string; this_month?: boolean; checking?: boolean; overridden?: boolean; fallback_day: number };
  buckets: { key: string; label: string; value_sgd: number; weight: number; target: number | null; gap: number | null; funds: { ticker: string; value_sgd: number; weight: number }[] }[];
  lines: Line[]; total_fees_sgd: number;
  sleeve: { status: string; note: string; share_sgd?: number };
  theme: { mode: "paper" | "off" | string; pick: { etf: string; theme: string; ret_3m: number } | null; why: string };
  limits: Limit[];
  rebalance: { deposits_only_months: number | null; deposits_only: string; trade: { sells: TradeRow[]; buys: TradeRow[]; cost_sgd: number; tax_sgd: number; note: string } };
  saved: boolean; events: { when: string; event: string }[];
};
type GradeRow = { rule: string; grade: Grade; evidence: string; may_direct: string; action: string };
type Policy = {
  profile: { goal: string; horizon_years: number; target_sgd: number | null; max_loss_sgd: number | null; emergency_fund_ok: boolean | null; set_on: string | null };
  targets: { us_share_of_core: number; sleeve_cap: number | null; stock_cap: number; sector_cap: number; band: number; max_stocks: number | null };
  core_funds: { us: string; exus: string };
  deposit: { amount_sgd: number; detect_from_moomoo: boolean; fallback_day: number; min_order_sgd: number };
  theme_tilt: { mode: string; max_share_of_deposit: number };
  dips: { in_sleeve: boolean };
  slice: { share: number; min_order_sgd: number; max_months: number };
  crash_plan: string; sell_rule: string; review_date: string | null;
  cma: { source: string; us: number; exus: number; stocks: number; inflation: number; vol_us: number; vol_exus: number; vol_stocks: number; corr: number };
  fx_cost: number;
};
type PolicyResp = Policy & { grades: GradeRow[] };
type Bought = { ticker: string; qty: number; avg_price: number; ccy?: "USD" | "SGD"; usd: number; sgd: number; date: string; value_now_sgd: number;
  voo_alt_sgd: number; planned_sgd: number | null; status: string; dip?: boolean };
type Month = { month: string; lines: Bought[]; missing: { ticker: string; planned_sgd: number }[]; has_plan: boolean;
  total_sgd: number; value_now_sgd: number; voo_alt_sgd: number; reinvest_usd: number; sells: { code: string; qty: number; price: number }[];
  regular_sgd: number; regular_now_sgd: number; plan_alt_sgd: number | null };
type LogEntry = { month: string; invested: number; plan_now: number; voo_now: number; lines: { ticker: string; sgd: number }[] };
type Following = { months: { month: string; planned_sgd: number; as_planned_sgd: number; followed_pct: number | null; pending?: boolean }[]; score: number | null; purchases_available?: boolean };
type Journal = { month: string; text: string; t: number }[];
type Memo = { month: string; text: string; source: string; generated: string };

type Tab = "This month" | "Policy" | "History";
const TABS: Tab[] = ["This month", "Policy", "History"];
const TAB_KEY = "pivot.plan.tab";
const REQ_MAP: Record<"month" | "policy" | "history", Tab> = { month: "This month", policy: "Policy", history: "History" };

export function Plan({ live = true, tabReq }: { live?: boolean; tabReq?: { tab: "month" | "policy" | "history"; seq: number } | null }) {
  const [tab, setTabState] = useState<Tab>(() => {
    if (tabReq) return REQ_MAP[tabReq.tab];
    try { const t = localStorage.getItem(TAB_KEY) as Tab | null; return t && TABS.includes(t) ? t : "This month"; } catch { return "This month"; }
  });
  useEffect(() => {
    if (tabReq) setTabState(REQ_MAP[tabReq.tab]);
  }, [tabReq?.seq]);
  const setTab = (t: Tab) => { setTabState(t); try { localStorage.setItem(TAB_KEY, t); } catch {} };
  return (
    <div className="grid gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Plan</h2>
          <p className="mt-1 text-sm text-dim">Your rules applied to this month's deposit. You place the orders in moomoo.</p>
        </div>
        <Pills id="plan-tab" options={TABS} value={tab} onChange={setTab} />
      </div>
      {tab === "This month" && <ThisMonth live={live} />}
      {tab === "Policy" && <PolicyTab live={live} />}
      {tab === "History" && <History live={live} />}
    </div>
  );
}

// ---------- This month ----------

function ThisMonth({ live }: { live: boolean }) {
  const [depOverride, setDepOverride] = useState<number | null>(null);
  const plan = useApi<PlanData>(depOverride ? `/plan?deposit_sgd=${depOverride}` : "/plan");
  const pol = useApi<PolicyResp>("/policy");
  const purch = useApi<Month[]>("/purchases?months=1");
  const [saving, setSaving] = useState(false);
  const [actErr, setActErr] = useState<string | null>(null);
  const [memoSeq, setMemoSeq] = useState(0);
  const [copied, setCopied] = useState<string | null>(null);

  if (plan.error) return <ErrorState message={plan.error} onRetry={plan.reload} />;
  const p = plan.data;
  if (!p) return <div className="grid gap-5"><Skeleton className="h-72" /><Skeleton className="h-40" /></div>;

  const boughtAmts: Record<string, number> = {};
  (purch.data?.find((m) => m.month === p.month)?.lines ?? []).filter((l) => !l.dip).forEach((l) => {
    boughtAmts[l.ticker] = (boughtAmts[l.ticker] ?? 0) + l.sgd;
  });
  const fillsKnown = !!purch.data;
  const allBought = fillsKnown && p.lines.length > 0 && p.lines.every((l) => (boughtAmts[l.ticker] ?? 0) >= 0.5 * l.sgd && (boughtAmts[l.ticker] ?? 0) > 0);
  const total = p.lines.reduce((s, l) => s + l.sgd, 0);
  const d = p.deposit;

  const save = async () => {
    setSaving(true); setActErr(null);
    try {
      const qs = depOverride ? `?deposit_sgd=${depOverride}` : "";
      await api(`/plan/log${qs}`, { method: "POST" });
      setDepOverride(null);
      plan.reload();
      setMemoSeq((n) => n + 1);
    } catch (e: any) { setActErr(e.message); }
    finally { setSaving(false); }
  };
  const skipSlice = async (ticker: string) => {
    setSaving(true); setActErr(null);
    try {
      await api("/plan/slice/skip", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ticker }) });
      plan.reload();
      setMemoSeq((n) => n + 1);
    } catch (e: any) { setActErr(e.message); }
    finally { setSaving(false); }
  };
  const copy = async () => {
    const text = [`Orders for ${monthLabel(p.month)} (place them in moomoo):`,
      ...p.lines.map(formatOrderCopy)].join("\n");
    setCopied(await copyText(text) ? "Copied" : "Copy failed: select the orders and copy them by hand");
    setTimeout(() => setCopied(null), 2500);
  };
  const limits = [...p.limits].sort((a, b) => Number(b.breached) - Number(a.breached));
  const showDetectOverride = d.this_month && d.detected && Math.abs(d.detected.sgd - d.amount_sgd) >= 1 && depOverride == null;

  return (
    <div className="grid gap-5">
      <div className="grid items-start gap-5 xl:grid-cols-[1.45fr_1fr]">
        <div className="grid content-start gap-5">
          <Panel>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2.5">
                  <h3 className="font-semibold">Orders for {monthLabel(p.month)}</h3>
                  {allBought && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-accent/15 px-2.5 py-0.5 text-xs font-medium text-accent">
                      <CheckCircle size={13} weight="fill" /> Done
                    </span>
                  )}
                </div>
                <p className="mt-1 text-sm text-dim">
                  {d.checking ? <>Checking moomoo for deposits... </>
                    : d.this_month && d.detected ? <>moomoo shows a deposit of <span className="num">{fmtSGD(d.detected.sgd)}</span> on {fmtDate(d.detected.date)}. </>
                    : allBought ? <>Orders filled in moomoo (today's deposit posts after end-of-day clearing). </>
                    : d.source === "fallback day" ? <>Scheduled for day {d.fallback_day} (moomoo deposit detection is off or disconnected). </>
                    : d.detected ? <>No deposit seen yet this month (last seen: <span className="num">{fmtSGD(d.detected.sgd)}</span> on {fmtDate(d.detected.date)}). </>
                    : <>No deposit seen in moomoo yet this month. </>}
                  {d.overridden
                    ? <>Sized to <span className="num text-fg">{fmtSGD(d.amount_sgd)}</span> (override).</>
                    : <>The plan uses your policy amount of <span className="num">{fmtSGD(d.amount_sgd)}</span>.</>}
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {showDetectOverride && (
                    <button type="button" onClick={() => setDepOverride(d.detected!.sgd)}
                      className="rounded-full border border-accent/35 bg-accent/10 px-2.5 py-0.5 text-xs text-accent hover:bg-accent/15">
                      Size to detected {fmtSGD(d.detected!.sgd)}
                    </button>
                  )}
                  {depOverride != null && (
                    <button type="button" onClick={() => setDepOverride(null)}
                      className="rounded-full border border-line px-2.5 py-0.5 text-xs text-dim hover:text-fg">
                      Back to policy amount
                    </button>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="ghost" onClick={copy}><Copy size={16} /> Copy orders</Button>
                {live && (!p.saved || depOverride != null) && (
                  <Button onClick={save} disabled={saving}><FloppyDisk size={16} /> {saving ? "Saving..." : p.saved ? "Re-save plan" : "Save as this month's plan"}</Button>
                )}
              </div>
            </div>
            {copied && <p role="status" className="mt-2 text-xs text-dim">{copied}</p>}
            {actErr && <p role="alert" className="mt-2 text-sm text-down">{actErr}</p>}

            <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-5 grid gap-3">
              {p.lines.map((l) => {
                const gotSgd = boughtAmts[l.ticker] ?? 0;
                const done = fillsKnown && gotSgd >= 0.5 * l.sgd && gotSgd > 0;
                const partial = fillsKnown && !done && gotSgd > 0;
                return (
                  <motion.li key={l.ticker} variants={stagger.child} className="rounded-xl bg-raised p-4">
                    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                      <span className="flex items-center gap-3">
                        {fillsKnown && (done
                          ? <CheckCircle size={20} weight="fill" className="shrink-0 text-accent" aria-label="Bought this month" />
                          : <Circle size={20} className={`shrink-0 ${partial ? "text-warn" : "text-faint"}`} aria-label={partial ? "Partially bought" : "Not bought yet"} />)}
                        <span className="text-lg font-medium">{l.ticker}</span>
                        <GradeBadge grade={l.grade} />
                        {l.role && <span className="rounded-full bg-white/[0.06] px-2 py-0.5 text-xs text-dim">{l.role}</span>}
                        <span className="num text-2xl font-semibold">{fmtSGD(l.sgd)}</span>
                      </span>
                      <span className="num text-xs text-dim">{formatOrderSub(l)}</span>
                    </div>
                    <p className="num mt-1 text-xs text-faint">
                      Fee {fmtSGD2(l.fee_sgd)}{l.fx_sgd > 0 ? ` including ${fmtSGD2(l.fx_sgd)} currency cost` : " (SGD, no FX conversion)"}
                      {fillsKnown && <> · {done ? `bought ${fmtSGD2(gotSgd)} this month` : partial ? `partial (${fmtSGD(gotSgd)} of ${fmtSGD(l.sgd)})` : "not bought yet"}</>}
                    </p>
                    <p className="mt-2 text-sm leading-relaxed text-dim">{l.why}</p>
                    {!!l.checks?.length && (
                      <div className="mt-3 rounded-lg bg-warn/[0.06] px-3 py-2.5 text-sm ring-1 ring-warn/15">
                        <p className="font-medium">Before you buy</p>
                        <ul className="mt-1 grid gap-1 text-dim">{l.checks.map((c) => <li key={c}>{c}</li>)}</ul>
                        {l.role === "Dip slice" && !done && (
                          <Button variant="ghost" className="mt-2" disabled={saving} onClick={() => skipSlice(l.ticker)}>
                            Not buying {l.ticker}: keep the money saved
                          </Button>
                        )}
                      </div>
                    )}
                    {l.swap && !done && <SwapList swap={l.swap} />}
                    {l.why_not.length > 0 && (
                      <details className="mt-2 text-sm">
                        <summary className="cursor-pointer text-dim hover:text-fg">Why not something else?</summary>
                        <ul className="mt-2 grid gap-1.5">{l.why_not.map((w) => <li key={w} className="rounded-lg bg-white/[0.03] px-3 py-1.5 text-dim">{w}</li>)}</ul>
                      </details>
                    )}
                  </motion.li>
                );
              })}
            </motion.ul>
            {p.saved && p.next && <NextPreview next={p.next} />}
            <p className="num mt-4 text-xs text-faint">Total {fmtSGD(total)} · estimated fees {fmtSGD2(p.total_fees_sgd)} · USD/SGD {p.usdsgd.toFixed(4)}{p.saved ? " · saved as this month's plan" : ""}</p>
            <SourceLine source={`deposit from ${d.source}; prices from moomoo and Yahoo${fillsKnown ? "; ticks from your moomoo fills" : ""}`} />
            {purch.error && <p className="mt-1 text-xs text-faint">Ticks for bought orders need moomoo: {purch.error}</p>}
          </Panel>

          <Panel delay={0.08}>
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="font-semibold">Rebalancing &amp; target progress</h3>
              {p.rebalance.deposits_only_months != null && p.rebalance.deposits_only_months > 0 && (
                <span className="num rounded-full bg-raised px-2.5 py-0.5 text-xs text-dim">
                  ~{p.rebalance.deposits_only_months} mo by deposits alone
                </span>
              )}
            </div>
            {p.buckets.length > 0 && (
              <ul className="mt-4 grid gap-3">
                {p.buckets.filter((b) => b.value_sgd > 0 || (b.target ?? 0) > 0).map((b) => {
                  const pct = Math.round(b.weight * 100);
                  const tgt = b.target != null ? Math.round(b.target * 100) : null;
                  const isOverSleeve = b.key === "sleeve" && b.target != null && b.weight > b.target;
                  const diffPts = tgt != null ? pct - tgt : null;
                  return (
                    <li key={b.key} className="grid gap-1.5 rounded-xl bg-raised px-3.5 py-2.5 text-sm">
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <span className="font-medium">{b.label}</span>
                        <span className="num text-xs">
                          <span className={`font-medium ${isOverSleeve ? "text-warn" : "text-fg"}`}>{pct}%</span>
                          {tgt != null && <span className="text-faint"> / target {tgt}%</span>}
                          {diffPts != null && Math.abs(diffPts) >= 1 && (
                            <span className={`ml-1.5 ${isOverSleeve ? "text-warn" : "text-dim"}`}>
                              ({diffPts > 0 ? `+${diffPts}` : diffPts} pts)
                            </span>
                          )}
                          <span className="ml-2 text-faint">{fmtSGD(b.value_sgd)}</span>
                        </span>
                      </div>
                      <div className="relative h-1.5 rounded-full bg-white/[0.06]">
                        <div className={`h-full rounded-full transition-all ${isOverSleeve ? "bg-warn" : "bg-accent/75"}`}
                          style={{ width: `${Math.min(100, b.weight * 100)}%` }} />
                        {b.target != null && (
                          <span className="absolute -top-1 h-3.5 w-px bg-fg/70" style={{ left: `${Math.min(100, b.target * 100)}%` }} aria-hidden />
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
            <p className="mt-3 text-sm text-dim">{p.rebalance.deposits_only}.</p>
            <p className="mt-1 text-xs text-faint">
              Your policy lets new deposits dilute limits over time and only trims at the yearly review{pol.data?.review_date ? ` (${fmtDateYear(pol.data.review_date)})` : ""}.
            </p>
            {p.rebalance.trade.sells?.length > 0 && (
              <details className="mt-3 rounded-xl bg-raised px-3.5 py-2.5 text-xs">
                <summary className="cursor-pointer font-medium text-dim hover:text-fg">
                  Yearly-review rebalance simulation (if trimming now · est. cost {fmtSGD2(p.rebalance.trade.cost_sgd)})
                </summary>
                <p className="mt-2 text-dim">Sell: {p.rebalance.trade.sells.map((s) => `${s.ticker} ${fmtSGD(s.sgd)}`).join(", ")}</p>
                {p.rebalance.trade.buys?.length > 0 && (
                  <p className="mt-1 text-dim">Buy: {p.rebalance.trade.buys.map((b) => `${b.ticker} ${fmtSGD(b.sgd)}`).join(", ")}</p>
                )}
                <p className="mt-1.5 text-faint">{p.rebalance.trade.note}</p>
              </details>
            )}
          </Panel>

          <MemoPanel month={p.month} seq={memoSeq} />
        </div>

        <div className="grid content-start gap-5">
          <Panel delay={0.06}>
            <h3 className="flex items-center gap-2 font-semibold"><ShieldCheck size={18} /> Limits</h3>
            <ul className="mt-3 grid gap-2 text-sm">
              {limits.map((l) => (
                <li key={l.kind + l.name} className={`rounded-xl px-3 py-2 ${l.breached ? "bg-warn/[0.08] ring-1 ring-warn/20" : "bg-raised"}`}>
                  <p className="flex items-start gap-2">{l.breached && <WarningCircle size={16} className="mt-0.5 shrink-0 text-warn" />}<span>{l.why}</span></p>
                  {l.breached && pol.data && <p className="mt-1 text-xs text-dim">Your sell rule: {pol.data.sell_rule}</p>}
                </li>
              ))}
            </ul>
            {pol.data && !limits.some((l) => l.breached) && <p className="mt-2 text-xs text-faint">Your sell rule: {pol.data.sell_rule}</p>}
          </Panel>
          <Panel delay={0.1}>
            <h3 className="font-semibold">Stocks and themes</h3>
            <p className="mt-2 text-sm text-dim">{p.sleeve.note}</p>
            <div className="mt-3 rounded-xl bg-raised px-3 py-2.5 text-sm">
              {p.theme.mode === "paper" ? <>
                <p className="flex items-center gap-2 font-medium">Theme tilt: paper only, not funded <GradeBadge grade="C" /></p>
                {p.theme.pick && <p className="mt-1 text-dim">Would-be pick: {p.theme.pick.theme} ({p.theme.pick.etf}), <Delta v={p.theme.pick.ret_3m} /> over 3 months.</p>}
                <p className="mt-1 text-xs text-faint">{p.theme.why}</p>
              </> : <p className="text-dim">{p.theme.why || "Theme tilt is off."}</p>}
            </div>
          </Panel>
          <Panel delay={0.14}>
            <h3 className="flex items-center gap-2 font-semibold"><CalendarCheck size={18} /> Coming up</h3>
            <p className="mt-1 text-xs text-faint">For awareness only. The plan does not wait for events; timing around news has not reliably helped.</p>
            {p.events.length === 0 ? <p className="mt-3 text-sm text-dim">No big releases in the next weeks.</p> : (
              <ul className="mt-3 grid gap-1.5 text-sm">
                {p.events.slice(0, 6).map((e) => <li key={e.event + e.when} className="flex justify-between gap-3"><span>{e.event}</span><span className="num shrink-0 text-xs text-dim">{fmtDate(e.when)}</span></li>)}
              </ul>
            )}
          </Panel>
        </div>
      </div>

      <DipPanel live={live} onMutate={plan.reload} />
    </div>
  );
}

async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return true; } catch {}
  try {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch { return false; }
}

function MemoPanel({ month, seq = 0 }: { month: string; seq?: number }) {
  const [open, setOpen] = useState(false);
  const memo = useApi<Memo>(open ? `/memo?month=${month}` : null);
  useEffect(() => { if (open && seq > 0) memo.reload(); }, [seq]);
  return (
    <Panel delay={0.2}>
      <details onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary className="cursor-pointer font-semibold">Monthly memo</summary>
        <p className="mt-1 text-sm text-dim">The month's decision in plain words: what to buy, what was left out and why.</p>
        {memo.error ? <div className="mt-3"><ErrorState message={memo.error} onRetry={memo.reload} /></div> : !memo.data ? <Skeleton className="mt-3 h-40" /> : <>
          <p className="mt-3 max-w-[80ch] whitespace-pre-line text-sm leading-relaxed">{memo.data.text}</p>
          <SourceLine source={memo.data.source === "ai" ? "written by Claude from the plan" : "built from the plan"} asOf={memo.data.generated} />
        </>}
      </details>
    </Panel>
  );
}

function DipPanel({ live, onMutate }: { live: boolean; onMutate?: () => void }) {
  const { data, error, reload } = useApi<Dips>("/dips");
  const [busy, setBusy] = useState<string | null>(null);
  const [actErr, setActErr] = useState<string | null>(null);
  const [amt, setAmt] = useState<Record<string, string>>({});
  const bought = async (t: string, fallback: number) => {
    const val = amt[t] != null && amt[t].trim() !== "" ? Number(amt[t]) : fallback;
    if (!Number.isFinite(val) || val <= 0) { setActErr("Enter an amount above S$0."); return; }
    setBusy(t); setActErr(null);
    try {
      await api(`/dips/${encodeURIComponent(t)}/bought`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sgd: val }) });
      reload(); onMutate?.();
    } catch (e: any) { setActErr(e.message); }
    finally { setBusy(null); }
  };
  const skip = async (t: string) => {
    setBusy(t); setActErr(null);
    try { await api(`/dips/${encodeURIComponent(t)}/skip`, { method: "POST" }); reload(); }
    catch (e: any) { setActErr(e.message); }
    finally { setBusy(null); }
  };
  const remove = async (id: string) => {
    setBusy(id); setActErr(null);
    try { await api(`/dips/own/${encodeURIComponent(id)}`, { method: "DELETE" }); reload(); onMutate?.(); }
    catch (e: any) { setActErr(e.message); }
    finally { setBusy(null); }
  };
  if (error) return <ErrorState message={error} onRetry={reload} />;
  // A card is a call you can act on. A dip with no room under your limits stays in the table, with the reason below it.
  const isCall = (r: Dips["rows"][number]) => r.qualifies && (r.call != null || r.suggested_sgd > 0);
  const qual = data?.rows.filter(isCall) ?? [];
  const watch = data?.rows.filter((r) => !isCall(r)) ?? [];
  const noRoom = watch.filter((r) => r.qualifies && r.blocked);
  const lim = data?.limits;
  const trigPct = data ? Math.abs(Math.round(data.cfg.trigger * 100)) : 25;
  const coolMo = data ? Math.round(data.cfg.cooldown_days / 30) : 6;
  return (
    <Panel delay={0.22}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-[72ch]">
          <h3 className="flex items-center gap-2 font-semibold">Dip buys (extra savings, outside the monthly deposit) {data && <GradeBadge grade={data.grade} />}</h3>
          <p className="mt-1 text-sm text-dim">Rule: a stock {trigPct}%+ below its 52-week high that is still above its 200-day average, checked once a day after the US close. A call then stays open for at least 10 days. Amount scales with depth
            {data && <> ({data.cfg.tiers.slice().reverse().map(([d, a]) => `S$${a} at ${Math.round(d * 100)}%`).join(", ")})</>}, one buy per stock per {coolMo} months. Grade C: see the test result below.</p>
          {data && lim && (
            <p className="mt-2 text-xs text-dim">Limits in force: at most {fmtSGD(data.cfg.monthly_cap)} a month in dip buys; no stock over {Math.round(lim.stock_cap * 100)}% of your portfolio; no sector over {Math.round(lim.sector_cap * 100)}% counting what is inside your funds.
              {lim.in_sleeve && lim.sleeve_cap != null ? ` Dip buys also count against your ${Math.round(lim.sleeve_cap * 100)}% stock sleeve.` : ""}</p>
          )}
        </div>
        {data && <span className="num rounded-full bg-raised px-3 py-1.5 text-sm">This month left {fmtSGD(data.budget_left)}</span>}
      </div>
      {data?.stats && <DipStats st={data.stats} />}
      {actErr && <p role="alert" className="mt-3 text-sm text-down">{actErr}</p>}
      {!data ? <Skeleton className="mt-4 h-32" /> : (
        <>
          {qual.length === 0 ? <p className="mt-4 text-sm text-dim">No open dip calls.</p> : (
            <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-4 grid gap-3 md:grid-cols-2">
              {qual.map((r) => (
                <motion.li key={r.ticker} variants={stagger.child} className="rounded-xl bg-raised p-4 ring-1 ring-line">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="flex items-center gap-2 text-lg font-semibold">{r.ticker} <GradeBadge grade={r.grade} />
                      <span className="text-xs font-normal text-dim">{r.held ? "you hold" : "watchlist"}{r.sector ? ` · ${r.sector}` : ""}</span></span>
                    <span className="num text-sm"><Delta v={r.drawdown} /> <span className="text-faint">from high</span></span>
                  </div>
                  <p className="mt-1 text-sm text-dim">{r.call ? <>Called {fmtDate(r.call.date)}, <span className="text-fg">open until {fmtDate(r.call.until)}</span>. </> : null}At the {fmtDate(r.as_of)} close: US${r.price.toFixed(2)}, 52-week high US${r.high_52w.toFixed(2)}, 200-day average US${r.sma200.toFixed(2)}.{r.live_price != null && <> Now US${r.live_price.toFixed(2)}.</>}</p>
                  {!r.rule_met && <p className="mt-1 text-xs text-dim">{r.above_200d ? "It has since risen out of the dip range" : "It has since slipped below its 200-day average"}. The call stays open: in past data, these quick changes made no clear difference to results.</p>}
                  {r.why.filter((w) => w.startsWith("At your ")).map((w) => <p key={w} className="mt-1 text-xs text-warn">{w}</p>)}
                  {r.next_earnings && <p className="mt-1 text-xs text-warn">Next earnings {fmtDate(r.next_earnings)}: prices often swing sharply around reports.</p>}
                  {r.blocked && <p className="mt-1 text-xs text-warn">{r.blocked}</p>}
                  {r.suggested_sgd > 0 && live && (
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <span className="num text-2xl font-semibold">{fmtSGD(r.suggested_sgd)}</span>
                      <label className="text-xs text-dim">Bought S$
                        <input type="number" min={1} aria-label={`Amount bought of ${r.ticker}`} value={amt[r.ticker] ?? String(r.suggested_sgd)}
                          onChange={(e) => setAmt({ ...amt, [r.ticker]: e.target.value })}
                          className="num ml-1 w-24 rounded-lg border border-line bg-raised px-2 py-1 text-fg outline-none focus:border-accent/60" />
                      </label>
                      <Button variant="ghost" disabled={busy === r.ticker} onClick={() => bought(r.ticker, r.suggested_sgd)}>{busy === r.ticker ? "Saving..." : "I bought this"}</Button>
                      <Button variant="ghost" disabled={busy === r.ticker} onClick={() => skip(r.ticker)}>Not buying</Button>
                    </div>
                  )}
                </motion.li>
              ))}
            </motion.ul>
          )}
          <div className="overflow-x-auto">
            <table className="mt-5 w-full text-sm">
              <thead className="text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Stock</th><th className="text-right font-normal">From high</th><th className="text-right font-normal">Trend</th><th className="hidden text-right font-normal sm:table-cell">Earnings</th><th className="text-right font-normal">Status</th></tr></thead>
              <tbody>
                {watch.map((r) => (
                  <tr key={r.ticker} className="border-t border-line">
                    <td className="py-1.5">{r.ticker} {!r.held && <span className="text-xs text-faint">watch</span>}</td>
                    <td className="text-right"><Delta v={r.drawdown} /></td>
                    <td className="text-right text-xs text-dim">{r.above_200d ? "above 200-day" : "below 200-day"}</td>
                    <td className="num hidden text-right text-xs text-dim sm:table-cell">{r.next_earnings ? fmtDate(r.next_earnings) : "-"}</td>
                    <td className="text-right text-xs text-dim">{r.qualifies ? (r.cooldown ? "already dip-bought" : "dip, but no room") : r.passed ? `you passed ${fmtDate(r.passed)}` : r.held_back ? "held back: price check" : r.near ? "close: within 5% of trigger" : r.above_200d ? "no dip" : "trend broken, skipped"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {noRoom.map((r) => <p key={r.ticker} className="mt-2 text-xs text-dim">{r.ticker} meets the rule, but gets no amount. {r.blocked!.replace("Blocked: ", "")}.</p>)}
          <OwnDipForm onSaved={() => { reload(); onMutate?.(); }} coolMo={coolMo} />
          <DipCalls d={data} busy={busy} onSkip={skip} onRemove={remove} />
        </>
      )}
    </Panel>
  );
}

const localDay = (offset = 0) => {
  const d = new Date(); d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

/** A dip buy you chose yourself: tracked vs VOO like the rule's buys, shares the 6-month cooldown, not the rule's budget. */
function OwnDipForm({ onSaved, coolMo = 6 }: { onSaved: () => void; coolMo?: number }) {
  const [f, setF] = useState({ ticker: "", sgd: "", date: localDay(), price: "", note: "" });
  const [state, setState] = useState<{ busy?: boolean; err?: string; ok?: string }>({});
  const set = (k: keyof typeof f) => (e: ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setState({ busy: true });
    try {
      await api("/dips/own", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ticker: f.ticker, sgd: Number(f.sgd), date: f.date, price: f.price ? Number(f.price) : null, note: f.note }) });
      setState({ ok: `Logged ${f.ticker.toUpperCase().replace("$", "")}` });
      setF({ ticker: "", sgd: "", date: localDay(), price: "", note: "" });
      onSaved();
    } catch (err) { setState({ err: (err as Error).message }); }
  };
  const field = "num rounded-lg border border-line bg-raised px-2.5 py-1.5 text-sm text-fg outline-none focus:border-accent/60";
  return (
    <form onSubmit={save} className="mt-5 rounded-xl border border-dashed border-line p-4">
      <h4 className="text-sm font-medium">Log your own dip buy</h4>
      <p className="mt-0.5 text-xs text-faint">For buys from your own strategy. Tracked against the same money in VOO, and the stock is paused from rule calls for {coolMo} months. It does not use this month's rule budget.</p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="grid gap-1 text-xs text-dim">Ticker<input required value={f.ticker} onChange={set("ticker")} placeholder="NVDA" className={`${field} w-24 uppercase`} /></label>
        <label className="grid gap-1 text-xs text-dim">Amount S$<input required type="number" min={1} step="any" value={f.sgd} onChange={set("sgd")} placeholder="300" className={`${field} w-24`} /></label>
        <label className="grid gap-1 text-xs text-dim">Date<input required type="date" max={localDay()} value={f.date} onChange={set("date")} className={field} /></label>
        <label className="grid gap-1 text-xs text-dim">Price paid (optional)<input type="number" min={0} step="any" value={f.price} onChange={set("price")} placeholder="auto" className={`${field} w-36`} /></label>
        <label className="grid min-w-[12rem] flex-1 gap-1 text-xs text-dim">Why (optional)<input value={f.note} maxLength={300} onChange={set("note")} placeholder="e.g. sold off after earnings, thesis intact" className={`${field} w-full`} /></label>
        <Button variant="ghost" disabled={state.busy}>{state.busy ? "Saving..." : "Log buy"}</Button>
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        <button type="button" onClick={() => setF({ ...f, date: localDay(-1) })} className="rounded-full px-2 py-0.5 text-xs text-dim ring-1 ring-line hover:text-fg">Yesterday</button>
        <button type="button" onClick={() => setF({ ...f, date: localDay() })} className="rounded-full px-2 py-0.5 text-xs text-dim ring-1 ring-line hover:text-fg">Today</button>
      </div>
      {state.err && <p className="mt-2 text-xs text-warn">{state.err}</p>}
      {state.ok && <p className="mt-2 text-xs text-accent">{state.ok}. It appears in "Your dip buys" below.</p>}
    </form>
  );
}

// ---------- Policy ----------

const pctOf = (v: number) => `${+(v * 100).toFixed(1)}%`;

function policySummary(p: Policy): string[] {
  const us = p.targets.us_share_of_core;
  const out = [
    us >= 1 ? (p.slice?.share > 0 ? `The rest of each deposit goes to ${p.core_funds.us}.` : `All new money goes to ${p.core_funds.us}.`)
      : `New money fills ${p.core_funds.us} (${pctOf(us)} of the core) and ${p.core_funds.exus} (${pctOf(1 - us)}), whichever is furthest below its target.`,
    p.slice?.share > 0
      ? `${pctOf(p.slice.share)} of each deposit is saved toward a dip buy, spent once it reaches ${fmtSGD(p.slice.min_order_sgd)} and a stock qualifies; after ${p.slice.max_months} months with no dip it goes to ${p.core_funds.us}.`
      : p.targets.sleeve_cap == null ? "Individual stocks get no new money." : `Individual stocks may make up to ${pctOf(p.targets.sleeve_cap)} of the portfolio.`,
    `No single stock over ${pctOf(p.targets.stock_cap)} and no sector over ${pctOf(p.targets.sector_cap)}, counting what is inside your funds.`,
    `You put in ${fmtSGD(p.deposit.amount_sgd)} a month${p.deposit.detect_from_moomoo ? `, picked up from moomoo when it arrives (day ${p.deposit.fallback_day} if none is seen)` : ` on day ${p.deposit.fallback_day}`}.`,
    `Selling: ${p.sell_rule}`,
    `In a crash: ${p.crash_plan}`,
  ];
  return out;
}

function PolicyTab({ live }: { live: boolean }) {
  const pol = useApi<PolicyResp>("/policy");
  const plan = useApi<PlanData>("/plan");
  const [form, setForm] = useState<Policy | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<"save" | "preview" | "resave" | null>(null);
  const [preview, setPreview] = useState<PlanData | null>(null);

  const saved = useMemo(() => {
    if (!pol.data) return null;
    const { grades: _g, ...rest } = pol.data;
    return rest as Policy;
  }, [pol.data]);
  useEffect(() => { if (saved) setForm(structuredClone(saved)); }, [saved]);

  if (pol.error) return <ErrorState message={pol.error} onRetry={pol.reload} />;
  if (!saved || !form) return <Skeleton className="h-[600px]" />;

  const dirty = JSON.stringify(form) !== JSON.stringify(saved);
  const set = <K extends keyof Policy>(k: K, v: Partial<Policy[K]> | Policy[K]) => {
    setForm((f) => f && ({ ...f, [k]: typeof v === "object" && v !== null && !Array.isArray(v) ? { ...(f[k] as object), ...v } : v }));
    setMsg(null); setPreview(null);
  };

  const doPreview = async () => {
    setBusy("preview"); setErr(null);
    try { setPreview(await api<PlanData>("/policy/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(form) })); }
    catch (e: any) { setErr(e.message); } finally { setBusy(null); }
  };
  const doSave = async () => {
    setBusy("save"); setErr(null);
    const body = { ...form, profile: { ...form.profile, set_on: new Date().toLocaleDateString("en-CA") } };
    try {
      await api("/policy", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      setMsg(plan.data?.saved
        ? "Policy saved. This month's plan was already locked — click 'Recalculate this month's plan' below if you haven't placed orders yet, otherwise it takes effect next month."
        : "Policy saved. This month's plan now follows it.");
      setPreview(null);
      pol.reload(); plan.reload();
    } catch (e: any) { setErr(e.message); } finally { setBusy(null); }
  };
  const doResaveMonth = async () => {
    setBusy("resave"); setErr(null);
    try {
      await api("/plan/log", { method: "POST" });
      setMsg("This month's saved plan has been updated to match your new policy.");
      plan.reload();
    } catch (e: any) { setErr(e.message); } finally { setBusy(null); }
  };

  const sleeveOn = form.targets.sleeve_cap != null;
  return (
    <div className="grid gap-5">
      <Panel>
        <h3 className="font-semibold">Your policy</h3>
        <ul className="mt-3 grid gap-1.5 text-sm leading-relaxed">{policySummary(saved).map((s) => <li key={s}>{s}</li>)}</ul>
        <p className="mt-3 text-xs text-faint">{saved.profile.set_on ? `Last confirmed ${fmtDate(saved.profile.set_on)}.` : "Not confirmed yet: review the answers below and save."}
          {saved.review_date ? ` Next review ${fmtDateYear(saved.review_date)}.` : " No review date set."}</p>
        {pol.data!.grades.length > 0 && (
          <details className="mt-3 text-sm">
            <summary className="cursor-pointer text-dim hover:text-fg">Which rules may direct money</summary>
            <ul className="mt-2 grid gap-1.5">
              {pol.data!.grades.map((g) => (
                <li key={g.rule} className="flex items-start gap-2"><GradeBadge grade={g.grade} /><span><span className="font-medium">{g.rule}</span> <span className="text-dim">· {g.may_direct}</span></span></li>
              ))}
            </ul>
          </details>
        )}
      </Panel>

      <Panel delay={0.05}>
        <div className="grid items-start gap-x-10 gap-y-8 lg:grid-cols-2">
          <Group title="You">
            <Field label="Goal" help="What this money is for. It shapes the review, not the orders.">
              <TextInput value={form.profile.goal} onChange={(v) => set("profile", { goal: v })} />
            </Field>
            <Field label="Years until you need it" help="Used for the projection range and how much a fall matters.">
              <NumInput value={form.profile.horizon_years} onChange={(v) => set("profile", { horizon_years: Math.round(v ?? 1) })} min={1} max={80} step={1} />
            </Field>
            <Field label="Target amount (S$, optional)" help="Shown on Today as how likely you are to reach it. Leave empty if you have no target.">
              <NumInput value={form.profile.target_sgd} onChange={(v) => set("profile", { target_sgd: v })} min={0} nullable prefix="S$" />
            </Field>
            <Field label="Largest drop you could sit through without selling (S$)"
              help={`Picture it: "Your S$20,000 is now S$12,000 and the news is bad." What loss in dollars could you live with and keep going? Compared with the worst historical drop on Evidence.`}>
              <NumInput value={form.profile.max_loss_sgd} onChange={(v) => set("profile", { max_loss_sgd: v })} min={0} nullable prefix="S$" />
            </Field>
            <Check label="I have an emergency fund of 3 to 6 months' spending outside this account"
              help="Money you may need soon should not be in shares; a fall could force you to sell at the worst time."
              checked={!!form.profile.emergency_fund_ok} onChange={(v) => set("profile", { emergency_fund_ok: v })} />
          </Group>

          <Group title="Where new money goes">
            <Field label="Core fund" help={`Currently ${saved.core_funds.us}. Supports US ETFs (VOO, QQQ, VT) and SGX Ireland UCITS ETFs in SGD: XUS.SI (S&P 500, 15% US tax, no FX/estate tax), XWR.SI (MSCI World), EUS.SI (Equal Weight), XND.SI (Nasdaq-100).`}>
              <div className="flex flex-wrap items-center gap-2">
                <TextInput value={form.core_funds.us} onChange={(v) => set("core_funds", { us: v.toUpperCase() })} className="w-32 uppercase" />
                {(["VOO", "XUS.SI", "XWR.SI", "EUS.SI"] as const).map((t) => (
                  <button key={t} type="button" onClick={() => set("core_funds", { us: t })}
                    className={`rounded-full px-2.5 py-1 text-xs ring-1 transition-colors ${form.core_funds.us === t ? "bg-accent/15 text-accent ring-accent/40" : "text-dim ring-line hover:text-fg"}`}>{t}</button>
                ))}
              </div>
            </Field>
            <Field label={`US share of the core: ${pctOf(form.targets.us_share_of_core)}`} help={`How much of the core sits in US shares; the rest goes to a rest-of-world fund. 100% means all US (or a single global fund like XWR.SI / VT). Currently ${pctOf(saved.targets.us_share_of_core)}.`}>
              <input type="range" min={50} max={100} step={5} value={Math.round(form.targets.us_share_of_core * 100)}
                onChange={(e) => set("targets", { us_share_of_core: Number(e.target.value) / 100 })} className="w-full max-w-sm accent-[var(--color-accent)]"
                aria-label="US share of the core, in percent" />
            </Field>
            {form.targets.us_share_of_core < 1 && (
              <Field label="Rest-of-world fund" help="Fills the non-US part of the core, e.g. VXUS (US-listed) or XWR.SI (SGX MSCI World UCITS, SGD).">
                <TextInput value={form.core_funds.exus} onChange={(v) => set("core_funds", { exus: v.toUpperCase() })} className="w-32 uppercase" />
              </Field>
            )}
            <Check label="Have a stock sleeve" help={`Lets individual stocks be a set share of the portfolio. Currently ${saved.targets.sleeve_cap == null ? "off (stocks get no new money and are not capped as a group)" : `on (capped at ${pctOf(saved.targets.sleeve_cap)})`}.`}
              checked={sleeveOn} onChange={(v) => set("targets", { sleeve_cap: v ? 0.1 : null })} />
            {sleeveOn && (
              <Field label="Stock sleeve cap (%)" help="The most individual stocks together may be of the portfolio, between 5% and 50%. Above it, no new money goes to stocks.">
                <PctInput value={form.targets.sleeve_cap!} onChange={(v) => set("targets", { sleeve_cap: v })} min={5} max={50} />
              </Field>
            )}
          </Group>

          <Group title="Limits">
            <Field label="Most individual stocks" help="At this many, a new dip buy comes with a shortlist of stocks to sell first (you choose). Empty means no limit.">
              <NumInput value={form.targets.max_stocks} onChange={(v) => set("targets", { max_stocks: v == null ? null : Math.round(v) })} min={1} max={60} step={1} nullable />
            </Field>
            <Field label="Largest single stock (%)" help="No one company over this share of your portfolio, counting what is inside your funds. At most 25%.">
              <PctInput value={form.targets.stock_cap} onChange={(v) => set("targets", { stock_cap: v })} min={0} max={25} />
            </Field>
            <Field label="Largest sector (%)" help="No one sector (such as technology) over this share, counting what is inside your funds.">
              <PctInput value={form.targets.sector_cap} onChange={(v) => set("targets", { sector_cap: v })} min={10} max={100} />
            </Field>
          </Group>

          <Group title="Deposits">
            <Field label="Monthly amount (S$)" help="What the plan splits each month.">
              <NumInput value={form.deposit.amount_sgd} onChange={(v) => set("deposit", { amount_sgd: v ?? 0 })} min={0} prefix="S$" />
            </Field>
            <Check label="Detect the deposit from moomoo" help="Starts the month's plan when moomoo shows your deposit, instead of on a fixed day."
              checked={form.deposit.detect_from_moomoo} onChange={(v) => set("deposit", { detect_from_moomoo: v })} />
            <Field label="Fallback day of the month" help="The plan is saved and you are reminded on this day if no deposit has been seen (1 to 28).">
              <NumInput value={form.deposit.fallback_day} onChange={(v) => set("deposit", { fallback_day: Math.round(v ?? 1) })} min={1} max={28} step={1} />
            </Field>
            <Field label="Minimum order (S$)" help="Smaller orders are folded into the core fund, because each order pays a fixed fee.">
              <NumInput value={form.deposit.min_order_sgd} onChange={(v) => set("deposit", { min_order_sgd: v ?? 0 })} min={0} prefix="S$" />
            </Field>
          </Group>

          <Group title="Dip buys">
            <Field label="Dip slice: share of each deposit (%)" help="Saved toward buying a stock that qualifies on the dip rule; 0 turns it off. Evidence lists the test result for each size: a few big winners carry it and most single picks lag VOO.">
              <PctInput value={form.slice.share} onChange={(v) => set("slice", { share: v })} min={0} max={50} />
            </Field>
            <Field label="Dip slice: smallest stock order (S$)" help="The slice saves until it has at least this much, so fees stay small (one S$100 order costs about 1.1%).">
              <NumInput value={form.slice.min_order_sgd} onChange={(v) => set("slice", { min_order_sgd: v ?? 200 })} min={50} max={5000} prefix="S$" />
            </Field>
            <Field label="Dip slice: months before it goes to the core" help="If no stock qualifies by the time this many months of slice money has built up, it all goes to your core fund.">
              <NumInput value={form.slice.max_months} onChange={(v) => set("slice", { max_months: Math.round(v ?? 3) })} min={1} max={12} step={1} />
            </Field>
            <Check label="Count dip buys inside the stock sleeve" disabled={!sleeveOn}
              help={sleeveOn ? "Dip buys then also count against the stock sleeve cap, not only their own monthly limit." : "Only matters when the stock sleeve is on. Currently dip buys have only their own monthly limit."}
              checked={form.dips.in_sleeve} onChange={(v) => set("dips", { in_sleeve: v })} />
          </Group>

          <Group title="Your rules in writing">
            <Field label="Crash plan" help="What you will do if the portfolio falls 30%. Shown on Evidence and in each monthly memo.">
              <TextArea value={form.crash_plan} onChange={(v) => set("crash_plan", v)} />
            </Field>
            <Field label="Sell rule" help="When you will sell. Shown next to any limit you go over.">
              <TextArea value={form.sell_rule} onChange={(v) => set("sell_rule", v)} />
            </Field>
            <Field label="Next review date" help="A yearly check of this policy. Today reminds you when it is due.">
              <input type="date" value={form.review_date ?? ""} onChange={(e) => set("review_date", e.target.value || null)}
                className="num rounded-xl border border-line bg-raised px-3 py-2 text-fg outline-none focus:border-accent/60 focus:ring-2 focus:ring-accent/25" />
            </Field>
          </Group>

          <details className="lg:col-span-2 border-t border-line pt-6">
            <summary className="cursor-pointer text-sm font-semibold">Advanced: return assumptions</summary>
            <p className="mt-1 text-sm text-dim">Used only for the projection range on Today. They do not change any order.</p>
            <div className="mt-4 grid gap-5 sm:grid-cols-2">
              <Field label="Source" help="Where these numbers come from."><TextInput value={form.cma.source} onChange={(v) => set("cma", { source: v })} /></Field>
              <Field label="US shares, return a year (%)" help="Expected yearly return before inflation."><PctInput value={form.cma.us} onChange={(v) => set("cma", { us: v })} min={-20} max={30} step={0.1} /></Field>
              <Field label="Rest of world, return a year (%)" help="Expected yearly return before inflation."><PctInput value={form.cma.exus} onChange={(v) => set("cma", { exus: v })} min={-20} max={30} step={0.1} /></Field>
              <Field label="Single stocks, return a year (%)" help="Expected yearly return before inflation."><PctInput value={form.cma.stocks} onChange={(v) => set("cma", { stocks: v })} min={-20} max={30} step={0.1} /></Field>
              <Field label="Inflation (%)" help="Used to show amounts in today's money."><PctInput value={form.cma.inflation} onChange={(v) => set("cma", { inflation: v })} min={-5} max={20} step={0.1} /></Field>
              <Field label="US volatility (%)" help="How much a year's return typically swings."><PctInput value={form.cma.vol_us} onChange={(v) => set("cma", { vol_us: v })} min={0} max={100} /></Field>
              <Field label="Rest-of-world volatility (%)" help="How much a year's return typically swings."><PctInput value={form.cma.vol_exus} onChange={(v) => set("cma", { vol_exus: v })} min={0} max={100} /></Field>
              <Field label="Single-stock volatility (%)" help="How much a year's return typically swings."><PctInput value={form.cma.vol_stocks} onChange={(v) => set("cma", { vol_stocks: v })} min={0} max={200} /></Field>
              <Field label="Correlation" help="How closely the parts move together, from -1 to 1.">
                <NumInput value={form.cma.corr} onChange={(v) => set("cma", { corr: v ?? 0 })} min={-1} max={1} step={0.05} />
              </Field>
              <Field label="Currency cost (%)" help="Estimated SGD to USD conversion cost on each deposit."><PctInput value={form.fx_cost} onChange={(v) => set("fx_cost", v)} min={0} max={5} step={0.01} /></Field>
            </div>
          </details>
        </div>

        <div className="mt-8 flex flex-wrap items-center gap-2 border-t border-line pt-5">
          <Button variant="ghost" onClick={doPreview} disabled={busy != null}>{busy === "preview" ? "Working it out..." : "Preview effect"}</Button>
          <Button onClick={doSave} disabled={busy != null}>{busy === "save" ? "Saving..." : "Save policy"}</Button>
          {!dirty && live && plan.data?.saved && (
            <Button variant="ghost" onClick={doResaveMonth} disabled={busy != null}>
              {busy === "resave" ? "Updating..." : "Recalculate this month's plan"}
            </Button>
          )}
          {dirty && <Button variant="ghost" onClick={() => { setForm(structuredClone(saved)); setPreview(null); setErr(null); }}>Undo changes</Button>}
          {dirty && !err && <span className="text-xs text-dim">Unsaved changes</span>}
        </div>
        {err && <p role="alert" className="mt-3 flex gap-2 text-sm text-down"><WarningCircle size={16} className="mt-0.5 shrink-0" />{err}</p>}
        {msg && <p role="status" className="mt-3 flex gap-2 text-sm text-accent"><CheckCircle size={16} className="mt-0.5 shrink-0" />{msg}</p>}
        {preview && <PreviewDiff now={plan.data} next={preview} />}
      </Panel>
    </div>
  );
}

function PreviewDiff({ now, next }: { now: PlanData | null; next: PlanData }) {
  const before = Object.fromEntries((now?.lines ?? []).map((l) => [l.ticker, l.sgd]));
  const after = Object.fromEntries(next.lines.map((l) => [l.ticker, l.sgd]));
  const tickers = [...new Set([...Object.keys(after), ...Object.keys(before)])];
  const same = tickers.every((t) => Math.abs((after[t] ?? 0) - (before[t] ?? 0)) < 0.5);
  return (
    <div className="mt-5 rounded-xl bg-raised p-4">
      <h4 className="text-sm font-medium">This month's orders with these changes</h4>
      {same && <p className="mt-1 text-xs text-dim">No change to this month's orders.</p>}
      <table className="mt-3 w-full text-sm">
        <thead className="text-left text-xs text-faint"><tr><th className="py-1 font-normal">Fund or stock</th><th className="text-right font-normal">Now</th><th className="text-right font-normal">With changes</th><th className="text-right font-normal">Difference</th></tr></thead>
        <tbody>
          {tickers.map((t) => {
            const a = after[t] ?? 0, b = before[t] ?? 0, diff = a - b;
            return (
              <tr key={t} className="border-t border-line">
                <td className="py-1.5 font-medium">{t}</td>
                <td className="num text-right text-dim">{b ? fmtSGD(b) : "-"}</td>
                <td className="num text-right">{a ? fmtSGD(a) : "-"}</td>
                <td className="num text-right text-dim">{Math.abs(diff) < 0.5 ? "same" : `${diff > 0 ? "+" : "-"}${fmtSGD(diff)}`}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="num mt-2 text-xs text-faint">Estimated fees S${(now?.total_fees_sgd ?? 0).toFixed(2)} now, S${next.total_fees_sgd.toFixed(2)} with changes.</p>
      {next.limits.some((l) => l.breached) && (
        <ul className="mt-2 grid gap-1 text-xs text-dim">{next.limits.filter((l) => l.breached).map((l) => <li key={l.kind + l.name} className="flex gap-1.5"><WarningCircle size={14} className="shrink-0 text-warn" />{l.why}</li>)}</ul>
      )}
      <p className="mt-2 text-xs text-dim">{next.sleeve.note}</p>
    </div>
  );
}

// ---------- form pieces ----------

const inputCls = "num rounded-xl border border-line bg-raised px-3 py-2 text-fg outline-none focus:border-accent/60 focus:ring-2 focus:ring-accent/25";

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <fieldset className="grid gap-5">
      <legend className="mb-1 text-base font-semibold">{title}</legend>
      {children}
    </fieldset>
  );
}

function Field({ label, help, children }: { label: string; help: string; children: ReactNode }) {
  return (
    <label className="grid max-w-xl gap-1.5 text-sm">
      <span className="text-fg">{label}</span>
      {children}
      <span className="text-xs text-dim">{help}</span>
    </label>
  );
}

function Check({ label, help, checked, onChange, disabled }: { label: string; help: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label className={`flex max-w-xl gap-3 text-sm ${disabled ? "opacity-50" : ""}`}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 size-4 shrink-0 accent-[var(--color-accent)]" />
      <span className="grid gap-1"><span className="text-fg">{label}</span><span className="text-xs text-dim">{help}</span></span>
    </label>
  );
}

function TextInput({ value, onChange, className = "" }: { value: string; onChange: (v: string) => void; className?: string }) {
  return <input type="text" value={value} onChange={(e) => onChange(e.target.value)} className={`${inputCls} ${className}`} />;
}

function TextArea({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return <textarea value={value} rows={2} maxLength={500} onChange={(e) => onChange(e.target.value)} className={`${inputCls} font-sans`} />;
}

function NumInput({ value, onChange, min, max, step = 1, nullable, prefix }: {
  value: number | null; onChange: (v: number | null) => void; min?: number; max?: number; step?: number; nullable?: boolean; prefix?: string;
}) {
  const [text, setText] = useState(value == null ? "" : String(value));
  useEffect(() => {
    const num = text.trim() === "" ? null : Number(text);
    if (num !== value) setText(value == null ? "" : String(value));
  }, [value]);
  return (
    <span className="flex items-center gap-2">
      {prefix && <span className="text-dim">{prefix}</span>}
      <input type="number" value={text} min={min} max={max} step={step}
        onChange={(e) => {
          const s = e.target.value;
          setText(s);
          if (s.trim() === "") { if (nullable) onChange(null); return; }
          const n = Number(s);
          if (Number.isFinite(n)) onChange(n);
        }}
        onBlur={() => { if (text.trim() === "" && !nullable) { setText(String(value ?? 0)); } }}
        className={`${inputCls} w-40`} />
    </span>
  );
}

/** Edits a fraction (0.25) as a percentage (25) without fighting typing/backspacing. */
function PctInput({ value, onChange, min, max, step = 1 }: { value: number; onChange: (v: number) => void; min: number; max: number; step?: number }) {
  const pctStr = (v: number) => String(+(v * 100).toFixed(2));
  const [text, setText] = useState(() => pctStr(value));
  useEffect(() => {
    const cur = Number(text);
    if (!Number.isFinite(cur) || Math.abs(cur / 100 - value) > 1e-6) setText(pctStr(value));
  }, [value]);
  return (
    <span className="flex items-center gap-2">
      <input type="number" value={text} min={min} max={max} step={step}
        onChange={(e) => {
          const s = e.target.value;
          setText(s);
          const n = Number(s);
          if (s.trim() !== "" && Number.isFinite(n)) onChange(n / 100);
        }}
        onBlur={() => setText(pctStr(value))}
        className={`${inputCls} w-28`} />
      <span className="text-dim">%</span>
    </span>
  );
}

// ---------- History ----------

function History({ live }: { live: boolean }) {
  const log = useApi<LogEntry[]>("/plan/log");
  const fol = useApi<Following>("/plan/following");
  const jr = useApi<Journal>("/journal");
  return (
    <div className="grid gap-5">
      <div className="grid items-start gap-5 xl:grid-cols-2">
        <FollowingPanel fol={fol} jr={jr} />
        <Panel delay={0.05}>
          <h3 className="font-semibold">Track record of your plans</h3>
          <p className="mt-1 text-sm text-dim">Each saved month compared with putting the same money into VOO. Saved automatically when the deposit arrives.</p>
          {log.error ? <div className="mt-4"><ErrorState message={log.error} onRetry={log.reload} /></div> : !log.data ? <Skeleton className="mt-4 h-32" /> : log.data.length === 0 ? <p className="mt-4 text-sm text-dim">No months saved yet.</p> : (
            <table className="mt-4 w-full text-sm">
              <thead className="text-left text-xs text-faint"><tr><th className="py-1.5 font-normal">Month</th><th className="pl-4 text-right font-normal">Put in</th><th className="pl-4 text-right font-normal">Plan now</th><th className="pl-4 text-right font-normal">All VOO</th></tr></thead>
              <tbody>
                {[...log.data].reverse().map((e) => (
                  <tr key={e.month} className="border-t border-line">
                    <td className="py-2">{monthLabel(e.month, "short")}<span className="block text-xs text-faint">{e.lines.map((l) => `${l.ticker} ${fmtSGD(l.sgd)}`).join(" · ")}</span></td>
                    <td className="num pl-4 text-right text-dim">{fmtSGD(e.invested)}</td>
                    <td className="num pl-4 text-right">{fmtSGD(e.plan_now)}<span className="block text-xs"><Delta v={e.invested > 0 ? e.plan_now / e.invested - 1 : null} /></span></td>
                    <td className="num pl-4 text-right text-dim">{fmtSGD(e.voo_now)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
      </div>
      <PurchaseLog live={live} />
    </div>
  );
}

function FollowingPanel({ fol, jr }: { fol: { data: Following | null; error: string | null; reload: () => void }; jr: { data: Journal | null; reload: () => void } }) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const add = async (month: string) => {
    setErr(null);
    try {
      await api("/journal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ month, text: draft[month] ?? "" }) });
      setDraft({ ...draft, [month]: "" }); jr.reload();
    } catch (e: any) { setErr(e.message); }
  };
  if (fol.error) return <ErrorState message={fol.error} onRetry={fol.reload} />;
  const f = fol.data;
  return (
    <Panel>
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h3 className="font-semibold">Did you follow the plan?</h3>
        {f && <span className="num text-sm text-dim">Score {f.score == null ? "not yet" : `${Math.round(f.score * 100)}%`}</span>}
      </div>
      <p className="mt-1 text-sm text-dim">The share of each month's planned money that went where the plan said, from your moomoo fills. Dip buys and other picks do not count. The current month is left out of the score.</p>
      {!f ? <Skeleton className="mt-4 h-24" /> : f.months.length === 0 ? <p className="mt-4 text-sm text-dim">No saved plans yet.</p> : (
        <ul className="mt-4 grid gap-2">
          {f.months.map((m) => {
            const differs = m.followed_pct != null && m.followed_pct < 0.95;
            const notes = (jr.data ?? []).filter((j) => j.month === m.month);
            return (
              <li key={m.month} className="rounded-xl bg-raised px-3 py-2.5 text-sm">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-medium">{monthLabel(m.month)}{m.pending && <span className="ml-2 text-xs font-normal text-faint">in progress</span>}</span>
                  <span className="num text-dim">{fmtSGD(m.as_planned_sgd)} of {fmtSGD(m.planned_sgd)} as planned
                    <span className={`ml-2 ${differs ? "text-warn" : "text-fg"}`}>{m.followed_pct == null ? "-" : `${Math.round(m.followed_pct * 100)}%`}</span></span>
                </div>
                {notes.map((n) => <p key={n.t} className="mt-1.5 flex gap-1.5 text-xs text-dim"><Info size={13} className="mt-0.5 shrink-0" />Your note: {n.text}</p>)}
                {differs && (
                  <form className="mt-2 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); add(m.month); }}>
                    <input type="text" maxLength={1000} placeholder="Why this month went differently (one line)" aria-label={`Note for ${monthLabel(m.month)}`}
                      value={draft[m.month] ?? ""} onChange={(e) => setDraft({ ...draft, [m.month]: e.target.value })}
                      className="min-w-0 flex-1 rounded-lg border border-line bg-panel px-3 py-1.5 text-sm text-fg outline-none focus:border-accent/60" />
                    <Button variant="ghost" disabled={!(draft[m.month] ?? "").trim()}>Add note</Button>
                  </form>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {err && <p role="alert" className="mt-2 text-sm text-down">{err}</p>}
      {f && f.purchases_available === false && <p className="mt-3 text-xs text-faint">moomoo is not connected, so purchases could not be checked.</p>}
    </Panel>
  );
}

const STATUS: Record<string, string> = { "as planned": "text-accent", "differs from plan": "text-warn", "not in plan": "text-dim",
  "your own pick": "text-fg", "dip buy (savings)": "text-accent" };

function PurchaseLog({ live }: { live: boolean }) {
  const { data, error, reload } = useApi<Month[]>(live ? "/purchases?months=12" : null);
  return (
    <Panel delay={0.1}>
      <h3 className="font-semibold">What you bought each month</h3>
      <p className="mt-1 text-sm text-dim">Read from your moomoo fills (read-only). US fills under US$5 are dividend reinvestments and are counted separately.</p>
      {!live ? <p className="mt-4 text-sm text-dim">Connect moomoo OpenD to view your monthly purchase history.</p>
        : error ? <div className="mt-4"><ErrorState message={error} onRetry={reload} /></div> : !data ? <Skeleton className="mt-4 h-40" /> :
        data.length === 0 ? <p className="mt-4 text-sm text-dim">No purchases found in moomoo for the last 12 months.</p> : (
        <motion.div variants={stagger.parent} initial="hidden" animate="show" className="mt-4 grid gap-4">
          {data.map((m) => (
            <motion.div key={m.month} variants={stagger.child} className="rounded-xl bg-raised p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="font-medium">{monthLabel(m.month)}</p>
                {m.total_sgd > 0 ? (
                  <p className="num text-sm text-dim">
                    Put in {fmtSGD(m.total_sgd)} · now {fmtSGD(m.value_now_sgd)} <Delta v={m.value_now_sgd / m.total_sgd - 1} className="text-xs" />
                    <span className="ml-2 text-faint">all-VOO would be {fmtSGD(m.voo_alt_sgd)}</span>
                  </p>
                ) : (
                  <p className="text-xs text-faint">No new regular buys this month</p>
                )}
              </div>
              {m.lines.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="mt-3 w-full text-sm">
                    <thead className="text-left text-xs text-faint"><tr><th className="py-1 font-normal">Bought</th><th className="text-right font-normal">Shares</th><th className="text-right font-normal">Avg price</th><th className="text-right font-normal">Spent</th><th className="text-right font-normal">Plan</th><th className="hidden text-right font-normal sm:table-cell">Status</th></tr></thead>
                    <tbody>
                      {m.lines.map((l) => (
                        <tr key={l.ticker} className="border-t border-line">
                          <td className="py-1.5 font-medium">{l.ticker}</td>
                          <td className="num text-right text-dim">{l.qty.toFixed(4)}</td>
                          <td className="num text-right text-dim">{(l.ccy === "SGD" || l.ticker.endsWith(".SI") ? "S$" : "US$")}{l.avg_price.toFixed(2)}</td>
                          <td className="num text-right">{fmtSGD(l.sgd)}</td>
                          <td className="num text-right text-dim">{l.planned_sgd != null ? fmtSGD(l.planned_sgd) : "-"}</td>
                          <td className={`hidden text-right text-xs sm:table-cell ${STATUS[l.status] ?? "text-dim"}`}>{m.has_plan || l.dip ? l.status : "no plan saved"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {m.missing.length > 0 && <p className="mt-2 text-xs text-warn">Planned but not bought: {m.missing.map((x) => `${x.ticker} (${fmtSGD(x.planned_sgd)})`).join(", ")}</p>}
              {m.plan_alt_sgd != null && m.plan_alt_sgd > 0 && m.lines.some((l) => l.status === "your own pick" || l.status === "differs from plan") && (
                <p className="num mt-2 text-xs text-dim">
                  Your picks: {fmtSGD(m.regular_sgd)} is now {fmtSGD(m.regular_now_sgd)}. Pivot's plan with the same money would be {fmtSGD(m.plan_alt_sgd)}{" "}
                  (<Delta v={m.regular_now_sgd / m.plan_alt_sgd - 1} className="text-xs" /> for your choice). Dip buys are left out.
                </p>
              )}
              {(m.reinvest_usd > 0 || m.sells.length > 0) && (
                <p className="mt-2 text-xs text-faint">
                  {m.reinvest_usd > 0 && `Dividend reinvestments US$${m.reinvest_usd.toFixed(2)}. `}
                  {m.sells.length > 0 && `Sold: ${m.sells.map((x) => `${x.code} ${x.qty}`).join(", ")}.`}
                </p>
              )}
            </motion.div>
          ))}
        </motion.div>
      )}
    </Panel>
  );
}
