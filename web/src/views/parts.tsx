import { Info } from "@phosphor-icons/react";
import { fmtDate, fmtSGD, fmtSGD2, parseLocalDate } from "../api";
import { Delta } from "../ui";

export type Grade = "A" | "B" | "C" | "D" | null;

/** "Source · updated <time>" under a figure, with the API's notes behind a disclosure. */
export function SourceLine({ source, asOf, notes, className = "" }: { source?: string; asOf?: string | null; notes?: string[]; className?: string }) {
  const when = asOf ? new Date(asOf).toLocaleString("en-SG", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : null;
  const head = [source && `Source: ${source}`, when && `updated ${when}`].filter(Boolean).join(" · ");
  if (!head && !notes?.length) return null;
  return (
    <div className={`mt-3 text-xs text-faint ${className}`}>
      {notes && notes.length > 0 ? (
        <details>
          <summary className="cursor-pointer hover:text-dim">{head || "How this is worked out"}{head && " · how this is worked out"}</summary>
          <ul className="mt-1.5 grid list-disc gap-1 pl-4">{notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </details>
      ) : <p>{head}</p>}
    </div>
  );
}

export function Metric({ label, value, sub, warn }: { label: string; value: string; sub?: string; warn?: boolean }) {
  return (
    <div className="rounded-xl bg-raised p-3">
      <p className="text-xs text-dim">{label}</p>
      <p className={`num mt-1 text-xl font-semibold ${warn ? "text-warn" : ""}`}>{value}</p>
      {sub && <p className="text-xs text-faint">{sub}</p>}
    </div>
  );
}

export const monthLabel = (m: string, style: "long" | "short" = "long") =>
  parseLocalDate(m + "-01").toLocaleDateString("en-SG", { month: style, year: "numeric" });

export type OrderPriceFields = { ticker: string; sgd: number; usd: number | null; price?: number | null; shares: number | null; fee_sgd: number };

export function formatOrderSub(l: OrderPriceFields): string {
  const isSg = l.ticker.endsWith(".SI");
  const parts: string[] = [];
  if (isSg && l.price != null && Number.isFinite(l.price) && l.price > 0) {
    // moomoo SG executes SGX ETFs/stocks in whole units (lot size 1 for XWR.SI/XUS.SI; no fractional SGX shares)
    const net = Math.max(0, l.sgd - (l.fee_sgd ?? 0));
    const units = Math.floor(net / l.price);
    const spent = units * l.price;
    const rollover = Math.max(0, l.sgd - spent - (l.fee_sgd ?? 0));
    if (units > 0) {
      parts.push(`${units} whole ${units === 1 ? "unit" : "units"} (≈ ${fmtSGD2(spent)}) at S$${l.price.toFixed(2)}`);
      if (rollover >= 15) parts.push(`~${fmtSGD(rollover)} rolls to next month`);
    } else {
      parts.push(`at S$${l.price.toFixed(2)} (wait for next deposit for 1 unit)`);
    }
    if (l.fee_sgd != null && Number.isFinite(l.fee_sgd)) parts.push(`fee ${fmtSGD2(l.fee_sgd)}`);
    return parts.join(" · ");
  }
  if (!isSg && l.usd != null && Number.isFinite(l.usd)) parts.push(`≈ US$${l.usd.toFixed(2)}`);
  if (l.shares != null && Number.isFinite(l.shares)) {
    const sh = isSg ? (l.shares >= 10 ? l.shares.toFixed(1) : l.shares.toFixed(2)) : l.shares.toFixed(4);
    const px = l.price != null && Number.isFinite(l.price) ? ` at ${isSg ? "S$" : "US$"}${l.price.toFixed(2)}` : "";
    parts.push(`≈ ${sh} ${isSg ? "units" : "shares"}${px}`);
  }
  if (l.fee_sgd != null && Number.isFinite(l.fee_sgd)) parts.push(`fee ${fmtSGD2(l.fee_sgd)}`);
  return parts.join(" · ");
}

export function formatOrderCopy(l: OrderPriceFields): string {
  const isSg = l.ticker.endsWith(".SI");
  if (isSg && l.price != null && Number.isFinite(l.price) && l.price > 0) {
    const net = Math.max(0, l.sgd - (l.fee_sgd ?? 0));
    const units = Math.floor(net / l.price);
    const spent = units * l.price;
    const rollover = Math.max(0, l.sgd - spent - (l.fee_sgd ?? 0));
    const extra = rollover >= 15 ? `, ~${fmtSGD(rollover)} stays in SG cash` : "";
    return `BUY ${l.ticker.replace(".SI", "")}  ${units} ${units === 1 ? "unit" : "units"} @ S$${l.price.toFixed(2)}  (≈ S$${spent.toFixed(2)}${extra})`;
  }
  const details: string[] = [];
  if (!isSg && l.usd != null && Number.isFinite(l.usd)) details.push(`~US$${l.usd.toFixed(2)}`);
  if (l.shares != null && Number.isFinite(l.shares)) {
    const sh = isSg ? l.shares.toFixed(1) : l.shares.toFixed(4);
    const px = l.price != null && Number.isFinite(l.price) ? ` @ ${isSg ? "S$" : "US$"}${l.price.toFixed(2)}` : "";
    details.push(`~${sh} sh${px}`);
  }
  return `BUY ${l.ticker.replace(".SI", "")}  S$${l.sgd.toFixed(2)}${details.length ? `  (${details.join(", ")})` : ""}`;
}

// ---------- dip buys (shared by Plan > This month and Evidence) ----------

export type DipRow = { ticker: string; held: boolean; price: number; high_52w: number; drawdown: number; sma200: number; above_200d: boolean;
  qualifies: boolean; near: boolean; suggested_sgd: number; blocked: string | null; why: string[]; next_earnings: string | null;
  sector: string | null; grade: Grade; rule_met: boolean; as_of: string; live_price: number | null; passed: string | null; held_back?: boolean; cooldown: boolean;
  call: { date: string; until: string; drawdown: number; price: number } | null };
export type DipLog = { ticker: string; date: string; sgd: number; value_now: number; voo_alt: number; vs_voo: number; days: number; judged: boolean;
  id?: string; own?: boolean; note?: string; price: number };
export type DipSug = { ticker: string; date: string; sgd: number; status: "pending" | "followed" | "skipped"; auto?: boolean; bought_sgd?: number; by_choice?: boolean;
  rule_vs_voo?: number; days?: number; drawdown: number };
export type Dips = { rows: DipRow[]; budget_left: number; used_this_month: number; log: DipLog[]; suggestions: DipSug[]; grade: Grade;
  cfg: { trigger: number; tiers: [number, number][]; monthly_cap: number; cooldown_days: number };
  limits: { stock_cap: number; sleeve_cap: number | null; sector_cap: number; in_sleeve: boolean };
  stats: { n: number; median: number; beat: number; worst10: number; best10: number; text: string } };

export function DipStats({ st }: { st: Dips["stats"] }) {
  return (
    <p className="mt-3 flex gap-2 rounded-xl bg-raised px-3 py-2.5 text-xs text-dim"><Info size={15} className="mt-0.5 shrink-0" /><span>{st.text}</span></p>
  );
}

/** Rule calls with what happened, and logged dip buys vs VOO. `onSkip` adds the "Not buying" control (Plan only). */
export function DipCalls({ d, busy, onSkip, onRemove }: { d: Dips; busy?: string | null; onSkip?: (t: string) => void; onRemove?: (id: string) => void }) {
  return (
    <>
      {d.suggestions.length > 0 && (
        <div className="mt-5">
          <h4 className="text-sm text-dim">Rule calls and what you did</h4>
          <p className="mt-1 text-xs text-faint">Checked automatically against your moomoo fills while each call is open; "I bought this" marks it by hand. Skipped calls are still tracked to show what following the rule would have done.</p>
          <ul className="mt-2 grid gap-1.5">
            {d.suggestions.slice().reverse().map((g) => (
              <li key={g.ticker + g.date} className="num flex flex-wrap items-center justify-between gap-2 rounded-lg bg-raised px-3 py-1.5 text-sm">
                <span>{fmtDate(g.date)} {g.ticker} <span className="text-xs text-faint">{Math.round(g.drawdown * 100)}% · rule said {fmtSGD(g.sgd)}</span></span>
                <span className="flex items-center gap-3">
                  {g.rule_vs_voo != null && <span className="text-xs">rule vs VOO <Delta v={g.rule_vs_voo} /></span>}
                  {onSkip && g.status === "pending" && (
                    <button type="button" disabled={busy === g.ticker} onClick={() => onSkip(g.ticker)}
                      className="rounded-full px-2 py-0.5 text-xs text-dim ring-1 ring-line transition hover:text-fg active:scale-[0.97]">Not buying</button>
                  )}
                  <span className={`rounded-full px-2 py-0.5 text-xs ${g.status === "followed" ? "bg-accent/15 text-accent" : g.status === "skipped" ? "bg-white/5 text-dim" : "bg-warn/15 text-warn"}`}>
                    {g.status === "followed" ? `followed${g.bought_sgd ? ` ${fmtSGD(g.bought_sgd)}` : ""}${g.auto === false ? " (marked)" : g.auto ? " (from moomoo)" : ""}` : g.status === "skipped" ? (g.by_choice ? "you passed" : "skipped") : "waiting for a buy"}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {d.log.length > 0 && (
        <div className="mt-5">
          <h4 className="text-sm text-dim">Your dip buys vs the same money in VOO</h4>
          <ul className="mt-2 grid gap-1.5">
            {d.log.slice().reverse().map((e) => (
              <li key={e.id ?? e.ticker + e.date} className="rounded-lg bg-raised px-3 py-1.5 text-sm">
                <div className="num flex flex-wrap items-center justify-between gap-2">
                  <span>{fmtDate(e.date)} {e.ticker} {fmtSGD(e.sgd)}
                    {e.own && <span className="ml-2 rounded-full bg-accent/12 px-2 py-0.5 text-xs text-accent">your pick</span>}</span>
                  <span className="flex items-center gap-2">now {fmtSGD(e.value_now)} vs VOO {fmtSGD(e.voo_alt)} <Delta v={e.vs_voo} className="text-xs" /> <span className="text-xs text-faint">{e.judged ? "judged" : `day ${e.days} of 365`}</span>
                    {onRemove && e.own && e.id && (
                      <button type="button" disabled={busy === e.id} onClick={() => { if (confirm(`Remove the ${e.ticker} entry from ${fmtDate(e.date)}?`)) onRemove(e.id!); }}
                        className="rounded-full px-2 py-0.5 text-xs text-dim ring-1 ring-line transition hover:text-fg active:scale-[0.97]">Remove</button>
                    )}</span>
                </div>
                {e.note && <p className="mt-0.5 text-xs text-faint">Why: {e.note}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

export type Swap = { cap: number; count: number; options: { ticker: string; value_sgd: number; pl_pct: number | null; dip: boolean }[] };
export type NextPlan = { month: string; lines: (OrderPriceFields & { role?: string | null; carry_sgd?: number | null })[]; note: string };

/** At the stock-count cap: the stocks you could sell to make room (you choose; Pivot never sells). */
export function SwapList({ swap }: { swap: Swap }) {
  return (
    <div className="mt-3 rounded-lg bg-white/[0.03] px-3 py-2.5 text-sm ring-1 ring-line">
      <p className="font-medium">Make room first: you hold {swap.count} stocks, your limit is {swap.cap}</p>
      <p className="mt-0.5 text-xs text-faint">Sell one of these in moomoo, your choice. Listed SGX stocks first, then older picks, then dip buys; smallest first.</p>
      <ul className="mt-2 grid gap-1">
        {swap.options.slice(0, 5).map((o) => (
          <li key={o.ticker} className="num flex items-center justify-between gap-3 text-dim">
            <span>{o.ticker.replace(".SI", "")}{o.dip && <span className="ml-1.5 text-xs text-faint">dip buy</span>}</span>
            <span>{fmtSGD(o.value_sgd)}{o.pl_pct != null && <span className={`ml-2 ${o.pl_pct < 0 ? "text-down" : "text-accent"}`}>{o.pl_pct < 0 ? "" : "+"}{(o.pl_pct * 100).toFixed(1)}%</span>}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Once this month's plan is saved: what next month's would be at today's prices. */
export function NextPreview({ next }: { next: NextPlan }) {
  return (
    <div className="mt-4 rounded-xl border border-dashed border-line px-4 py-3 text-sm">
      <p className="text-dim">Next: <span className="text-fg">{monthLabel(next.month)}</span> · {next.lines.map((l) => `${l.ticker} ${fmtSGD(l.sgd)}${l.role ? ` (${l.role.toLowerCase()})` : ""}`).join(" + ")}</p>
      {next.lines.filter((l) => l.ticker.endsWith(".SI")).map((l) => (
        <p key={l.ticker} className="num mt-1 text-xs text-dim">
          {l.carry_sgd ? `${fmtSGD(l.sgd - l.carry_sgd)} deposit + ${fmtSGD(l.carry_sgd)} left over from this month · ` : ""}{formatOrderSub(l)}
        </p>
      ))}
      <p className="mt-1 text-xs text-faint">{next.note}</p>
    </div>
  );
}
