import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowSquareOut, CheckCircle, MagnifyingGlass, WarningCircle } from "@phosphor-icons/react";
import { api, fmtDate, type Candidate, type Portfolio } from "../api";
import { Button, Delta, ErrorState, Panel, Pills, SignalBadge, easeOut, stagger } from "../ui";

const STEPS = ["Screening every liquid US stock in the sector", "Keeping stocks in an uptrend that beat SPY", "Checking insider trades, analysts and earnings dates"];
const ETF_CODES = new Set(["VOO", "SPY", "IVV", "VTI", "VT", "SPLG", "QQQ", "QQQM", "RSP", "VXUS", "VEU", "VEA", "VWO", "IXUS", "IGV", "SMH", "SOXX", "CIBR", "XLK", "XLF", "XLE", "XLV", "XLU"]);

export function Switch({ portfolio, ticker, setTicker, openReport }: {
  portfolio: Portfolio | null; ticker: string | null; setTicker: (t: string) => void; openReport?: (t: string) => void;
}) {
  const eligible = (portfolio?.positions ?? []).filter((p) => !p.code.endsWith(".SI") && !ETF_CODES.has(p.code.toUpperCase()));
  const flagged = eligible.filter((p) => p.signal !== "HOLD" && p.signal !== "ADD");
  const baseChoices = (flagged.length ? flagged : eligible).map((p) => p.code);
  const choices = ticker && eligible.some((p) => p.code === ticker) && !baseChoices.includes(ticker)
    ? [ticker, ...baseChoices] : baseChoices;
  const current = ticker && choices.includes(ticker) ? ticker : choices[0];
  const pos = eligible.find((p) => p.code === current);

  const [res, setRes] = useState<{ sector: string; candidates: Candidate[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState(0);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => { setRes(null); setErr(null); }, [current]);
  useEffect(() => {
    if (!busy) return;
    setStep(0);
    const id = setInterval(() => setStep((s) => Math.min(s + 1, STEPS.length - 1)), 2200);
    return () => clearInterval(id);
  }, [busy]);

  const scan = async () => {
    setBusy(true); setErr(null);
    try { setRes(await api(`/switch/${encodeURIComponent(current!)}`)); }
    catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  if (!portfolio) return null;
  if (!choices.length) return <Panel><p className="text-dim">No US holdings to compare.</p></Panel>;

  return (
    <div className="grid gap-5">
      <Panel>
        <div className="flex flex-wrap items-end justify-between gap-5">
          <div className="max-w-[60ch]">
            <h2 className="text-2xl font-semibold tracking-tight">Find a stronger replacement</h2>
            <p className="mt-2 text-sm leading-relaxed text-dim">Scans NYSE, Nasdaq, NYSE American and Cboe stocks above $2B in the same sector, then ranks the survivors by trend, insider buying and analyst moves.</p>
          </div>
          <Button onClick={scan} disabled={busy}><MagnifyingGlass size={16} weight="bold" /> {busy ? "Scanning" : "Scan market"}</Button>
        </div>
        <div className="mt-5 flex flex-wrap items-center gap-3">
          <Pills id="switch" options={choices} value={current!} onChange={setTicker} />
          {pos && <SignalBadge signal={pos.signal} />}
          {res && <span className="text-sm text-dim">Sector: <span className="text-fg">{res.sector}</span></span>}
        </div>
      </Panel>

      <AnimatePresence mode="wait">
        {busy && (
          <motion.div key="busy" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
            <Panel>
              <ol className="grid gap-3">
                {STEPS.map((s, i) => (
                  <li key={s} className={`flex items-center gap-3 text-sm transition-colors ${i <= step ? "text-fg" : "text-faint"}`}>
                    {i < step ? <CheckCircle size={18} weight="fill" className="text-accent" />
                      : i === step ? <motion.span className="size-[18px] rounded-full border-2 border-accent border-t-transparent" animate={{ rotate: 360 }} transition={{ repeat: Infinity, duration: 0.9, ease: "linear" }} />
                      : <span className="size-[18px] rounded-full border border-line" />}
                    {s}
                  </li>
                ))}
              </ol>
            </Panel>
          </motion.div>
        )}
        {err && <motion.div key="err"><ErrorState message={err} onRetry={scan} /></motion.div>}
        {res && !busy && (
          res.candidates.length === 0
            ? <motion.div key="empty"><Panel><p className="text-dim">No stock passed every check right now. Try again after the next market session.</p></Panel></motion.div>
            : <motion.div key="list" variants={stagger.parent} initial="hidden" animate="show" className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {res.candidates.map((c, i) => <CandidateCard key={c.ticker} c={c} rank={i} openReport={openReport} />)}
              </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function CandidateCard({ c, rank, openReport }: { c: Candidate; rank: number; openReport?: (t: string) => void }) {
  const max = 6, pct = Math.max(0, Math.min(1, c.score / max));
  const R = 22, C = 2 * Math.PI * R;
  return (
    <motion.div variants={stagger.child} whileHover={{ y: -4 }} transition={{ type: "spring", stiffness: 260, damping: 22 }}
      className={`flex flex-col gap-4 rounded-2xl border p-5 ${rank === 0 ? "border-accent/35 bg-accent/[0.04] md:col-span-2 xl:col-span-1" : "border-line bg-panel"}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            {openReport ? (
              <button type="button" onClick={() => openReport(c.ticker)} className="text-xl font-semibold tracking-tight hover:text-accent">{c.ticker}</button>
            ) : (
              <span className="text-xl font-semibold tracking-tight">{c.ticker}</span>
            )}
            <a href={`https://finance.yahoo.com/quote/${c.ticker}`} target="_blank" rel="noreferrer" aria-label={`Open ${c.ticker} on Yahoo Finance`}
              className="text-faint hover:text-fg"><ArrowSquareOut size={14} /></a>
          </div>
          <p className="truncate text-sm text-dim">{c.name}</p>
        </div>
        <div className="relative grid size-14 shrink-0 place-items-center" aria-label={`Score ${c.score}`}>
          <svg viewBox="0 0 56 56" className="absolute inset-0 -rotate-90">
            <motion.circle cx="28" cy="28" r={R} fill="none" stroke="var(--color-accent)" strokeWidth="3" strokeLinecap="round"
              strokeDasharray={C} initial={{ strokeDashoffset: C }} animate={{ strokeDashoffset: C * (1 - pct) }} transition={{ duration: 1.1, ease: easeOut, delay: 0.2 + rank * 0.08 }} />
          </svg>
          <span className="num text-sm font-semibold">{c.score > 0 ? "+" : ""}{c.score}</span>
        </div>
      </div>
      <div className="flex gap-6 text-sm">
        <div><p className="text-xs text-faint">3 months</p><Delta v={c["3M %"]} /></div>
        <div><p className="text-xs text-faint">Next earnings</p><p>{fmtDate(c["next earnings"])}</p></div>
      </div>
      <ul className="grid gap-1.5 text-sm">
        {c.why.map((w) => (
          <li key={w} className="flex gap-2">
            {/selling|Earnings in|Lagging|below its high/i.test(w)
              ? <WarningCircle size={16} className="mt-0.5 shrink-0 text-down" aria-label="Risk" />
              : <CheckCircle size={16} className="mt-0.5 shrink-0 text-accent" aria-label="Strength" />}
            {w}
          </li>
        ))}
      </ul>
    </motion.div>
  );
}
