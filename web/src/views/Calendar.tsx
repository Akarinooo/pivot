import { motion } from "motion/react";
import { Bank } from "@phosphor-icons/react";
import { fmtDate, useApi, type Calendar as C } from "../api";
import { ErrorState, Panel, Skeleton, stagger } from "../ui";
import { NewsRow } from "./Report";

const BIG = /FOMC|CPI|Nonfarm|Non-Farm|Core PCE|Unemployment Rate|GDP/i;

function countdown(iso: string) {
  const ms = new Date(iso).getTime() - Date.now();
  if (ms < 0) return "released";
  const h = Math.floor(ms / 36e5);
  return h < 24 ? `in ${h}h` : `in ${Math.floor(h / 24)}d`;
}

export function Calendar({ openReport }: { openReport?: (t: string) => void }) {
  const { data, error, reload } = useApi<C>("/calendar");
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <div className="grid gap-5 lg:grid-cols-[1.5fr_1fr]"><Skeleton className="h-[560px]" /><Skeleton className="h-[560px]" /></div>;

  const days = new Map<string, C["economic"]>();
  data.economic.forEach((e) => {
    const k = new Date(e.when).toDateString();
    days.set(k, [...(days.get(k) ?? []), e]);
  });

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[1.35fr_1fr]">
      <div className="grid content-start gap-5">
        <Panel>
          <h2 className="text-lg font-semibold tracking-tight">US economic events</h2>
          <p className="mt-1 text-sm text-dim">Next three weeks, Singapore time. Highlighted events usually move the whole market.</p>
          {days.size === 0 ? <p className="mt-6 text-sm text-dim">No key events scheduled.</p> : (
            <motion.ol variants={stagger.parent} initial="hidden" animate="show" className="relative mt-6 grid gap-6 border-l border-line pl-6">
              {[...days.entries()].map(([day, events]) => (
                <motion.li key={day} variants={stagger.child} className="relative">
                  <span className="absolute -left-[29px] top-1.5 size-2.5 rounded-full bg-raised ring-2 ring-line" />
                  <p className="text-sm font-medium">{new Date(events[0].when).toLocaleDateString("en-SG", { weekday: "long", day: "numeric", month: "short" })}</p>
                  <ul className="mt-2 grid gap-1.5">
                    {events.map((e) => {
                      const big = BIG.test(e.event);
                      return (
                        <li key={e.event + e.when} className={`grid grid-cols-[52px_1fr_auto] items-center gap-3 rounded-xl px-3 py-2 text-sm ${big ? "bg-accent/[0.07] ring-1 ring-accent/20" : "bg-raised"}`}>
                          <span className="num text-xs text-dim">{new Date(e.when).toLocaleTimeString("en-SG", { hour: "2-digit", minute: "2-digit", hour12: false })}</span>
                          <span className="flex items-center gap-2">
                            {e.event === "FOMC rate decision" && <Bank size={15} className="text-accent" />}
                            <span className={big ? "font-medium" : ""}>{e.event}</span>
                            {e.period && <span className="text-xs text-faint">{e.period}</span>}
                          </span>
                          <span className="num text-right text-xs text-dim">
                            {e.expected != null && <span className="text-fg">est {e.expected}</span>}
                            {e.last != null && <span className={e.expected != null ? "ml-2" : ""}>prev {e.last}</span>}
                            <span className="ml-2 text-faint">{countdown(e.when)}</span>
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                </motion.li>
              ))}
            </motion.ol>
          )}
        </Panel>

        <Panel delay={0.08}>
          <h2 className="text-lg font-semibold tracking-tight">Earnings, next 30 days</h2>
          {data.earnings.length === 0 ? <p className="mt-3 text-sm text-dim">None of your holdings or the market bellwethers report in the next 30 days.</p> : (
            <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3">
              {data.earnings.map((e) => (
                <motion.li key={e.ticker} variants={stagger.child}>
                  <button type="button" onClick={() => openReport?.(e.ticker)}
                    className={`w-full rounded-xl p-3 text-left transition-colors hover:bg-white/[0.06] ${e.yours ? "bg-accent/[0.08] ring-1 ring-accent/25" : "bg-raised"}`}>
                    <p className="font-medium">{e.ticker}</p>
                    <p className="text-xs text-dim">{fmtDate(e.date)}{e.yours && <span className="ml-1 text-accent">· you hold</span>}</p>
                  </button>
                </motion.li>
              ))}
            </motion.ul>
          )}
        </Panel>
      </div>

      <Panel delay={0.14}>
        <h2 className="text-lg font-semibold tracking-tight">Market headlines</h2>
        <motion.ul variants={stagger.parent} initial="hidden" animate="show" className="mt-3 grid gap-1">
          {data.news.map((n) => <NewsRow key={n.title} n={n} />)}
        </motion.ul>
      </Panel>
    </div>
  );
}
