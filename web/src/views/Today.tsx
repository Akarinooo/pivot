import { useEffect, useState, type ReactNode } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, CaretDown, CaretLeft, CaretRight, Check, CheckCircle, Circle, Clock, Copy, Eye, FloppyDisk, Info, ShieldWarning, WarningCircle } from "@phosphor-icons/react";
import { api, fmtDate, fmtPct, fmtSGD, fmtSGD2, parseLocalDate, useApi, type Today as TodayData, type TodayNeed } from "../api";
import { AnimatedNumber, Button, ErrorState, GradeBadge, Panel, Skeleton } from "../ui";
import { GoalFan } from "../three/GoalFan";
import { AllocRing } from "../three/AllocRing";
import { NextPreview, SwapList, formatOrderCopy, formatOrderSub, monthLabel } from "./parts";

export type TodayLink = TodayNeed["link"];
export type TodayNavOpts = { ticker?: string; planTab?: "month" | "policy" | "history" };

const signed = (v: number) => `${v >= 0 ? "+" : "-"}${fmtSGD(Math.abs(v))}`;
const longDate = (s: string) => parseLocalDate(s).toLocaleDateString("en-SG", { day: "numeric", month: "short", year: "numeric" });

function Eyebrow({ children }: { children: ReactNode }) {
  return <h2 className="text-xs font-medium uppercase tracking-[0.14em] text-faint">{children}</h2>;
}

/** A block that could not be computed says so in place; the rest of the page stays up. */
function BlockNote({ what, why }: { what: string; why?: string }) {
  return (
    <p className="flex items-start gap-2 text-sm text-dim">
      <Info size={16} className="mt-0.5 shrink-0 text-faint" />
      <span>{what} isn't available right now.{why ? ` ${why}` : ""}</span>
    </p>
  );
}

const whyFor = (errors: Record<string, string>, key: string) =>
  Object.entries(errors).filter(([k]) => k === key || k.startsWith(`${key}.`)).map(([, v]) => v).join(" ") || undefined;

export function Today({ go, live = true }: {
  go: (view: TodayLink, opts?: string | TodayNavOpts) => void; live?: boolean;
}) {
  const today = useApi<TodayData>("/today");

  if (today.error && !today.data) return <ErrorState message={today.error} onRetry={today.reload} />;
  const d = today.data;
  if (!d) return (
    <div className="grid gap-5">
      <Skeleton className="h-[420px]" /><Skeleton className="h-[220px]" /><Skeleton className="h-[200px]" /><Skeleton className="h-[140px]" />
    </div>
  );
  const errors = d.errors ?? {};

  return (
    <div className="grid gap-5">
      <OnTrack p={d.progress} why={whyFor(errors, "progress")} alloc={d.allocation} allocWhy={whyFor(errors, "allocation")} go={go} />
      <Orders o={d.orders} why={whyFor(errors, "orders")} filledErr={errors["orders.filled"]} go={go} reload={today.reload} live={live} />
      <Needs needs={d.needs} why={whyFor(errors, "needs")} go={go} />
      <Health health={d.health} why={whyFor(errors, "health")} />
      {d.as_of && <p className="text-xs text-faint">Updated {new Date(d.as_of).toLocaleString("en-SG", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</p>}
    </div>
  );
}

function OnTrack({ p, why, alloc, allocWhy, go }: {
  p: TodayData["progress"]; why?: string; alloc: TodayData["allocation"]; allocWhy?: string;
  go: (view: TodayLink, opts?: TodayNavOpts) => void;
}) {
  const [crashOpen, setCrashOpen] = useState(false);
  if (!p) return <Panel><Eyebrow>Am I on track</Eyebrow><div className="mt-3"><BlockNote what="Your progress" why={why} /></div></Panel>;
  const proj = p.projection;
  const paths = proj?.paths ?? [];
  const behind = p.value_sgd != null && p.voo_value_sgd != null ? p.voo_value_sgd - p.value_sgd : null;
  const tone = (v: number | null) => (v == null ? "text-fg" : v < 0 ? "text-down" : "text-accent");

  return (
    <Panel className="md:p-7">
      <div className="grid items-start gap-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-10">
        <div className="min-w-0">
          <Eyebrow>Am I on track</Eyebrow>
          {p.value_sgd != null ? (
            <>
              <p className="mt-4 text-sm text-dim">Your portfolio today</p>
              <AnimatedNumber value={p.value_sgd} format={fmtSGD} className="mt-1 block text-5xl font-medium tracking-tight md:text-6xl" />
              {p.gain_sgd != null && (
                <p className="mt-3 text-sm text-dim">
                  <span className={`num ${tone(p.gain_sgd)}`}>{signed(p.gain_sgd)}</span> {p.gain_sgd < 0 ? "net loss" : "net gain"} so far
                  {p.deposited_sgd != null && <> on <span className="num text-fg">{fmtSGD(p.deposited_sgd)}</span> deposited</>}
                </p>
              )}
              {p.mwr != null ? (
                <div className="mt-6 border-t border-line pt-5">
                  <p className="text-sm text-dim">{p.since ? `Since ${longDate(p.since)}` : "Since your first deposit"}</p>
                  <dl className="mt-3 grid grid-cols-2 gap-4">
                    <div>
                      <dt className="text-xs text-faint">Your return, a year</dt>
                      <dd className={`num mt-1 text-2xl ${tone(p.mwr)}`}>{fmtPct(p.mwr)}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-faint">Same deposits in VOO, a year</dt>
                      <dd className="num mt-1 text-2xl text-fg">{fmtPct(p.voo_mwr)}</dd>
                    </div>
                  </dl>
                  {behind != null && Math.abs(behind) >= 1 && (
                    <p className="mt-4 text-sm leading-relaxed text-dim">
                      {behind > 0
                        ? <>You are <span className="num text-fg">{fmtSGD(behind)}</span> behind where the same deposits in VOO would be (<span className="num">{fmtSGD(p.voo_value_sgd!)}</span>).</>
                        : <>You are <span className="num text-fg">{fmtSGD(Math.abs(behind))}</span> ahead of where the same deposits in VOO would be (<span className="num">{fmtSGD(p.voo_value_sgd!)}</span>).</>}
                    </p>
                  )}
                </div>
              ) : why ? <div className="mt-4"><BlockNote what="Your return history" why={why} /></div> : null}

              {(
                <div className="mt-5 border-t border-line pt-4">
                  <button type="button" onClick={() => setCrashOpen((x) => !x)}
                    className="inline-flex items-center gap-1.5 text-xs text-dim transition-colors hover:text-fg">
                    <ShieldWarning size={14} className="text-warn" />
                    {crashOpen ? "Hide -30% crash check" : "What if markets fall 30%?"}
                  </button>
                  <AnimatePresence initial={false}>
                    {crashOpen && (
                      <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }}
                        transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }} className="overflow-hidden">
                        <div className="mt-3 rounded-xl bg-raised p-3.5 text-xs leading-relaxed">
                          <CrashEstimate />
                          {p.crash_plan && <p className="mt-1.5 text-fg">Your crash plan: {p.crash_plan}</p>}
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                </div>
              )}
            </>
          ) : <div className="mt-4"><BlockNote what="Your return so far" why={why} /></div>}
        </div>

        <Carousel slides={[
          { key: "now", title: "Your money now", node: alloc && alloc.holdings.length > 0
              ? <AllocRing data={alloc} /> : <BlockNote what="Your allocation" why={allocWhy} /> },
          { key: "future", title: `Where this could be in ${proj?.years ?? 10} years`, node: (
            <div className="min-w-0">
              {proj?.monthly_sgd != null && <p className="text-xs text-faint">Adding <span className="num">{fmtSGD(proj.monthly_sgd)}</span> a month (starting from your current holdings mix)</p>}
              <div className="mt-2">
                {proj ? <GoalFan paths={paths} target={proj.target_sgd} /> : <BlockNote what="The projection" why={why} />}
              </div>
              {proj?.target_sgd != null && proj.prob_reach_target != null ? (
                <p className="mt-3 text-sm text-dim">
                  Chance of reaching <span className="num text-fg">{fmtSGD(proj.target_sgd)}</span>: about <span className="num text-fg">{Math.round(proj.prob_reach_target * 100)} in 100</span>.
                </p>
              ) : proj && (
                <p className="mt-3 text-xs text-dim">
                  No goal amount set yet.{" "}
                  <button type="button" onClick={() => go("plan", { planTab: "policy" })} className="text-accent underline-offset-2 hover:underline">Set one in Policy</button>
                </p>
              )}
              {proj && (
                <p className="mt-2 text-xs leading-relaxed text-faint">
                  Today's dollars, after estimated dividend withholding drag. Assumptions: {proj.source ?? "the return assumptions in your policy"}. Not a promise.
                </p>
              )}
            </div>
          ) },
        ]} />
      </div>
    </Panel>
  );
}

type CrashRisk = { market_beta: number | null; crash_30_pct: number; crash_30_sgd: number; after_30_sgd: number; episodes: { name: string; drop_pct: number }[] };

/** Loaded only when opened: it needs decades of prices. */
function CrashEstimate() {
  const { data, error } = useApi<CrashRisk>("/risk");
  if (error) return <p className="text-dim">The estimate isn't available right now. {error}</p>;
  if (!data) return <Skeleton className="h-12" />;
  const worst = data.episodes.length ? data.episodes.reduce((a, b) => (b.drop_pct < a.drop_pct ? b : a)) : null;
  return (
    <p className="text-dim">
      {data.market_beta != null && <>Your mix has moved about <span className="num text-fg">{data.market_beta.toFixed(1)}x</span> the US market. </>}
      If it fell 30%, your holdings would drop about <span className="num text-down">{Math.round(Math.abs(data.crash_30_pct) * 100)}%</span> (<span className="num text-down">{fmtSGD(Math.abs(data.crash_30_sgd))}</span>), leaving <span className="num text-fg">{fmtSGD(data.after_30_sgd)}</span>.
      {worst && <> Hardest past test for this mix: <span className="num text-fg">{Math.round(worst.drop_pct * 100)}%</span> in {worst.name}.</>}
    </p>
  );
}

/** Tabbed / arrow-controlled cards; keeps text selectable on desktop and only mounts the active view. */
function Carousel({ slides }: { slides: { key: string; title: string; node: ReactNode }[] }) {
  const [[i, dir], set] = useState<[number, number]>([0, 0]);
  const go = (n: number) => set([(n + slides.length) % slides.length, n > i ? 1 : -1]);
  const s = slides[i];
  return (
    <section className="min-w-0" aria-roledescription="carousel" aria-label="Your money now and in the future">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-fg" aria-live="polite">{s.title}</p>
        <div className="flex items-center gap-1">
          <button type="button" onClick={() => go(i - 1)} aria-label="Previous card"
            className="rounded-full p-1.5 text-dim transition-colors hover:bg-white/[0.06] hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/60 outline-none">
            <CaretLeft size={16} weight="bold" />
          </button>
          {slides.map((x, n) => (
            <button key={x.key} type="button" onClick={() => go(n)} aria-label={x.title} aria-current={n === i}
              className="grid h-6 w-5 place-items-center outline-none focus-visible:ring-2 focus-visible:ring-accent/60 rounded">
              <span className={`h-1.5 rounded-full transition-all duration-300 ${n === i ? "w-4 bg-accent shadow-[0_0_8px_var(--color-accent)]" : "w-1.5 bg-white/25"}`} />
            </button>
          ))}
          <button type="button" onClick={() => go(i + 1)} aria-label="Next card"
            className="rounded-full p-1.5 text-dim transition-colors hover:bg-white/[0.06] hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/60 outline-none">
            <CaretRight size={16} weight="bold" />
          </button>
        </div>
      </div>
      <div className="relative mt-3 overflow-hidden">
        <AnimatePresence mode="wait" initial={false} custom={dir}>
          <motion.div key={s.key} custom={dir}
            initial={{ opacity: 0, x: dir * 32 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: dir * -32 }}
            transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}>
            {s.node}
          </motion.div>
        </AnimatePresence>
      </div>
    </section>
  );
}

async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* older webviews: fall through */ }
  const ta = document.createElement("textarea");
  ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  return ok;
}

function Orders({ o, why, filledErr, go, reload, live }: {
  o: TodayData["orders"]; why?: string; filledErr?: string;
  go: (view: TodayLink, opts?: TodayNavOpts) => void; reload: () => void; live: boolean;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [actErr, setActErr] = useState<string | null>(null);
  const pass = async (ticker: string) => {
    setBusy(ticker); setActErr(null);
    try {
      await api("/plan/slice/skip", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ticker }) });
      reload();
    } catch (e: any) { setActErr(e.message); }
    finally { setBusy(null); }
  };
  const savePlan = async () => {
    setBusy("__save__"); setActErr(null);
    try {
      await api("/plan/log", { method: "POST" });
      reload();
    } catch (e: any) { setActErr(e.message); }
    finally { setBusy(null); }
  };
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);
  useEffect(() => {
    if (!copied) return;
    const id = setTimeout(() => setCopied(null), 2200);
    return () => clearTimeout(id);
  }, [copied]);
  if (!o) return <Panel tilt><Eyebrow>This month's orders</Eyebrow><div className="mt-3"><BlockNote what="This month's plan" why={why} /></div></Panel>;

  const fillsKnown = o.filled != null;
  const filled = o.filled ?? {};
  const filledSgd = o.filled_sgd ?? {};
  const allBought = fillsKnown && o.lines.length > 0 && o.lines.every((l) => filled[l.ticker]);
  const dep = o.deposit;
  const copy = async () => setCopied((await copyText(o.lines.map(formatOrderCopy).join("\n"))) ? "yes" : "no");

  return (
    <Panel tilt delay={0.05} className="md:p-7">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Eyebrow>This month's orders</Eyebrow>
          <div className="mt-2 flex items-center gap-2.5">
            <p className="text-lg font-medium tracking-tight">{monthLabel(o.month)}</p>
            {allBought && (
              <span className="inline-flex items-center gap-1 rounded-full bg-accent/15 px-2.5 py-0.5 text-xs font-medium text-accent">
                <CheckCircle size={13} weight="fill" /> Done
              </span>
            )}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {o.lines.length > 0 && (
            <Button variant="ghost" onClick={copy}>
              {copied === "yes" ? <><Check size={15} weight="bold" className="text-accent" /> Copied</> : copied === "no" ? <>Couldn't copy</> : <><Copy size={15} /> Copy orders</>}
            </Button>
          )}
          {!o.saved && live && o.lines.length > 0 && (
            <Button onClick={savePlan} disabled={busy != null}>
              <FloppyDisk size={15} /> {busy === "__save__" ? "Saving..." : "Save plan"}
            </Button>
          )}
        </div>
      </div>
      <span className="sr-only" role="status">{copied === "yes" ? "Orders copied" : ""}</span>

      {dep && (
        <p className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-dim">
          {dep.checking ? (
            <><Clock size={16} className="shrink-0 text-faint" /><span>Checking moomoo for this month's deposit...</span></>
          ) : dep.this_month && dep.detected ? (
            <><CheckCircle size={16} weight="fill" className="shrink-0 text-accent" /><span><span className="num text-fg">{fmtSGD(dep.detected.sgd)}</span> deposit detected {fmtDate(dep.detected.date)}</span></>
          ) : allBought ? (
            <><CheckCircle size={16} weight="fill" className="shrink-0 text-accent" /><span>Orders filled in moomoo · today's deposit posts after end-of-day clearing</span></>
          ) : dep.source === "fallback day" ? (
            <><Clock size={16} className="shrink-0 text-faint" /><span>Scheduled for day {dep.fallback_day ?? 1} (moomoo deposit check not active)</span></>
          ) : dep.detected ? (
            <><Clock size={16} className="shrink-0 text-faint" /><span>Waiting for this month's deposit (last seen: {fmtSGD(dep.detected.sgd)} on {fmtDate(dep.detected.date)})</span></>
          ) : (
            <><Clock size={16} className="shrink-0 text-faint" /><span>Waiting for this month's deposit</span></>
          )}
          {(!dep.this_month || !dep.detected || Math.abs(dep.detected.sgd - dep.amount_sgd) >= 1) && (
            <span className="text-faint">· sized for <span className="num">{fmtSGD(dep.amount_sgd)}</span></span>
          )}
        </p>
      )}
      {actErr && <p role="alert" className="mt-3 text-sm text-down">{actErr}</p>}

      {o.lines.length === 0 ? (
        <p className="mt-5 text-sm text-dim">No orders this month.</p>
      ) : (
        <ul className="mt-5 grid gap-3">
          {o.lines.map((l) => {
            const bought = !!filled[l.ticker];
            const gotAmt = filledSgd[l.ticker] ?? 0;
            const partial = fillsKnown && !bought && gotAmt > 0;
            return (
              <li key={l.ticker} className="rounded-xl bg-raised/70 p-4 ring-1 ring-line">
                <div className="flex items-start gap-3">
                  {fillsKnown && (
                    <span className="mt-0.5 shrink-0" title={bought ? "Bought: moomoo shows this order filled" : partial ? `Partially filled: ${fmtSGD(gotAmt)} of ${fmtSGD(l.sgd)}` : "Not bought yet"}>
                      {bought ? <CheckCircle size={22} weight="fill" className="text-accent" /> : <Circle size={22} className={partial ? "text-warn" : "text-faint"} />}
                    </span>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span className="text-base font-semibold tracking-tight">{l.ticker.replace(".SI", "")}</span>
                      <GradeBadge grade={l.grade} />
                      {l.role && <span className="rounded-full bg-white/[0.06] px-2 py-0.5 text-xs text-dim">{l.role}</span>}
                      {fillsKnown && (
                        <span className={`num text-xs ${bought ? "text-accent" : partial ? "text-warn" : "text-faint"}`}>
                          {bought ? (gotAmt > 0 ? `Bought ${fmtSGD2(gotAmt)}` : "Bought") : partial ? `Partial (${fmtSGD(gotAmt)})` : o.done ? "Not bought (your choice)" : "Not bought yet"}
                        </span>
                      )}
                      <span className="num ml-auto text-xl font-medium">{fmtSGD(l.sgd)}</span>
                    </div>
                    <p className="num mt-1 text-xs text-dim">{formatOrderSub(l)}</p>
                    <p className="mt-3 max-w-[70ch] text-sm leading-relaxed text-dim">{l.why}</p>
                    {l.swap && !bought && <div className="max-w-[70ch]"><SwapList swap={l.swap} /></div>}
                    {!!l.checks?.length && (
                      <div className="mt-3 max-w-[70ch] rounded-lg bg-warn/[0.06] px-3 py-2.5 text-sm ring-1 ring-warn/15">
                        <p className="font-medium">Before you buy</p>
                        <ul className="mt-1 grid gap-1 text-dim">{l.checks.map((c) => <li key={c}>{c}</li>)}</ul>
                        {l.role === "Dip slice" && !bought && (
                          <Button variant="ghost" className="mt-2" disabled={busy != null} onClick={() => pass(l.ticker)}>
                            {busy === l.ticker ? "Passing..." : `Not buying ${l.ticker}: keep the money saved`}
                          </Button>
                        )}
                      </div>
                    )}
                    {l.why_not?.length > 0 && (
                      <details className="group mt-3">
                        <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 rounded text-sm text-fg/90 outline-none hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/60 [&::-webkit-details-marker]:hidden">
                          <CaretDown size={13} weight="bold" className="-rotate-90 text-faint transition-transform duration-200 group-open:rotate-0" />
                          Why not something else?
                        </summary>
                        <ul className="mt-2 grid max-w-[70ch] gap-1.5 border-l border-line pl-4 text-sm leading-relaxed text-dim">
                          {l.why_not.map((w, i) => <li key={i}>{w}</li>)}
                        </ul>
                      </details>
                    )}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {o.saved && o.next && <NextPreview next={o.next} />}
      {filledErr && <p className="mt-3 text-xs text-faint">Order fill ticks unavailable: {filledErr}</p>}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-xs text-faint">
        <span>
          {o.total_fees_sgd != null && o.lines.length > 0 && <>Fees this month <span className="num text-dim">{fmtSGD2(o.total_fees_sgd)}</span>. </>}
          {allBought ? "All bought. Nothing more to do this month." : "Pivot never places orders. Enter them in moomoo yourself."}
        </span>
        <button onClick={() => go("plan", { planTab: "month" })} className="inline-flex items-center gap-1 rounded text-dim outline-none transition-colors hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/60">
          See the full plan <ArrowRight size={12} />
        </button>
      </div>
    </Panel>
  );
}

const SEVERITY = {
  action: { rank: 0, label: "Do", cls: "text-accent", Icon: () => <span className="grid size-4 place-items-center"><span className="size-2 rounded-full bg-accent" /></span> },
  review: { rank: 1, label: "Review", cls: "text-warn", Icon: () => <Eye size={16} /> },
  info: { rank: 2, label: "Info", cls: "text-dim", Icon: () => <Info size={16} /> },
};
const LINK_LABEL: Record<TodayLink, string> = { plan: "Plan", portfolio: "Portfolio", evidence: "Evidence", research: "Research" };

function Needs({ needs, why, go }: { needs: TodayData["needs"]; why?: string; go: (view: TodayLink, opts?: TodayNavOpts) => void }) {
  if (!needs) return <Panel tilt><Eyebrow>Needs a decision</Eyebrow><div className="mt-3"><BlockNote what="The list of decisions" why={why} /></div></Panel>;
  const rows = [...needs].sort((a, b) => (SEVERITY[a.severity]?.rank ?? 3) - (SEVERITY[b.severity]?.rank ?? 3));
  return (
    <Panel tilt delay={0.1} className="md:p-7">
      <div className="flex items-baseline justify-between gap-3">
        <Eyebrow>Needs a decision</Eyebrow>
        {rows.length > 0 && <span className="num text-xs text-faint">{rows.length}</span>}
      </div>
      {why && <p className="mt-2 text-xs text-warn">Some checks could not run: {why}</p>}
      {rows.length === 0 ? (
        <p className="mt-4 flex items-center gap-2 text-sm text-dim">
          <CheckCircle size={16} className="text-accent" />
          {why ? "No issues found in the checks that ran." : "Nothing needs a decision. That is the normal state."}
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-line">
          {rows.map((n, i) => {
            const s = SEVERITY[n.severity] ?? SEVERITY.info;
            return (
              <li key={`${n.kind}-${n.ticker ?? ""}-${i}`}>
                <button onClick={() => go(n.link, { ticker: n.ticker ?? undefined, planTab: n.plan_tab })}
                  className="group -mx-2 flex w-[calc(100%+1rem)] items-start gap-3 rounded-lg px-2 py-3 text-left outline-none transition-colors hover:bg-white/[0.03] focus-visible:ring-2 focus-visible:ring-accent/60">
                  <span className={`mt-0.5 flex w-[74px] shrink-0 items-center gap-1.5 text-xs font-medium ${s.cls}`}><s.Icon /> {s.label}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium text-fg">{n.title}</span>
                    <span className="mt-0.5 block max-w-[75ch] text-sm leading-relaxed text-dim">{n.detail}</span>
                  </span>
                  <span className="mt-0.5 hidden shrink-0 items-center gap-1 text-xs text-faint transition-colors group-hover:text-fg sm:flex">
                    {LINK_LABEL[n.link] ?? "Open"} <ArrowRight size={12} />
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}

const healthValue = (v: number) => `${(v * 100).toFixed(Math.abs(v) < 0.1 ? 2 : 0)}%`;

function Health({ health, why }: { health: TodayData["health"]; why?: string }) {
  if (!health) return <Panel><Eyebrow>Health</Eyebrow><div className="mt-3"><BlockNote what="The health check" why={why} /></div></Panel>;
  return (
    <section aria-label="Health">
      <div className="mb-3 flex items-baseline justify-between gap-3 px-1">
        <Eyebrow>Health</Eyebrow>
        <span className="text-xs text-faint">A is best, D needs attention</span>
      </div>
      {why && <p className="mb-2 px-1 text-xs text-faint">Some health scores unavailable right now: {why}</p>}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {health.map((h, i) => (
          <Panel key={h.key} tilt delay={0.12 + i * 0.04}>
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm text-dim">{h.label}</h3>
              <GradeBadge grade={h.grade} />
            </div>
            {h.grade == null || h.value == null ? (
              <p className="mt-3 flex items-center gap-1.5 text-sm text-fg/80"><WarningCircle size={15} className="text-faint" /> Not enough history yet</p>
            ) : (
              <p className="num mt-3 text-2xl font-medium tracking-tight">{healthValue(h.value)}</p>
            )}
            <p className="mt-2 text-xs leading-relaxed text-faint">{h.detail}</p>
          </Panel>
        ))}
      </div>
    </section>
  );
}
