import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { MagnifyingGlass } from "@phosphor-icons/react";
import { api, type Position, type SearchHit } from "./api";

/** Ctrl+K search: holdings first, then any US / SG stock or ETF from Yahoo search. */
export function Palette({ open, onClose, onPick, holdings }: {
  open: boolean; onClose: () => void; onPick: (symbol: string) => void; holdings: Position[];
}) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(false);
  const [i, setI] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => { if (open) { setQ(""); setHits([]); setI(0); setErr(false); setTimeout(() => input.current?.focus(), 30); } }, [open]);
  useEffect(() => {
    if (!q.trim()) { setHits([]); setBusy(false); return; }
    setBusy(true);
    const ctrl = new AbortController();
    const id = setTimeout(() => {
      api<SearchHit[]>(`/search?q=${encodeURIComponent(q)}`, { signal: ctrl.signal })
        .then((h) => { setErr(false); setHits(h); setI(0); })
        .catch((e) => { if (e?.name === "AbortError") return; setErr(true); setHits([]); })
        .finally(() => { if (!ctrl.signal.aborted) setBusy(false); });
    }, 250);
    return () => { clearTimeout(id); ctrl.abort(); };
  }, [q]);

  const heldSet = new Set(holdings.map((p) => p.code));
  const mine = holdings.filter((p) => q && p.code.toLowerCase().includes(q.toLowerCase()))
    .map((p) => ({ symbol: p.code, name: "In your portfolio", exchange: "", type: "" }));
  const items = [
    ...mine,
    ...hits.filter((h) => !mine.some((m) => m.symbol === h.symbol))
      .map((h) => heldSet.has(h.symbol) ? { ...h, name: `${h.name} · In your portfolio` } : h),
  ];
  const pick = (s: string) => { onPick(s); onClose(); };

  useEffect(() => {
    const btn = listRef.current?.querySelectorAll("button")[i];
    btn?.scrollIntoView({ block: "nearest" });
  }, [i]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-50 grid place-items-start bg-black/60 px-4 pt-[14vh] backdrop-blur-sm" onClick={onClose}
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
          <motion.div role="dialog" aria-modal="true" aria-label="Search stocks" onClick={(e) => e.stopPropagation()}
            initial={{ opacity: 0, y: -12, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: -8, scale: 0.98 }}
            transition={{ type: "spring", stiffness: 300, damping: 28 }}
            className="mx-auto w-full max-w-xl overflow-hidden rounded-2xl border border-line bg-panel shadow-[0_24px_80px_rgb(0_0_0/0.5)]">
            <label className="flex items-center gap-3 border-b border-line px-4">
              <MagnifyingGlass size={18} className="text-dim" />
              <input ref={input} autoFocus value={q} onChange={(e) => { setQ(e.target.value); setI(0); }} placeholder="Search any stock or ETF, e.g. Tesla, XUS.SI or D05"
                aria-label="Search stocks"
                onKeyDown={(e) => {
                  if (e.key === "Escape") { e.stopPropagation(); onClose(); }
                  if (e.key === "ArrowDown") { e.preventDefault(); setI((x) => items.length ? Math.min(x + 1, items.length - 1) : 0); }
                  if (e.key === "ArrowUp") { e.preventDefault(); setI((x) => Math.max(x - 1, 0)); }
                  if (e.key === "Enter" && items[i]) pick(items[i].symbol);
                }}
                className="h-14 flex-1 bg-transparent text-base text-fg outline-none placeholder:text-faint" />
              <kbd className="rounded-md border border-line px-1.5 py-0.5 text-[11px] text-faint">Esc</kbd>
            </label>
            <ul ref={listRef} className="max-h-[50vh] overflow-y-auto p-2">
              {!q && <li className="px-3 py-6 text-center text-sm text-dim">Type a company name or ticker</li>}
              {q && busy && items.length === 0 && <li className="shimmer mx-1 my-1 h-10 rounded-xl" />}
              {q && !busy && items.length === 0 && <li className="px-3 py-6 text-center text-sm text-dim">{err ? "Search is unavailable right now. Try again in a moment." : `No matches for "${q}"`}</li>}
              {items.map((h, k) => (
                <li key={h.symbol}>
                  <button onMouseEnter={() => setI(k)} onClick={() => pick(h.symbol)}
                    className={`relative flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left text-sm ${k === i ? "bg-white/[0.06]" : ""}`}>
                    <span className="min-w-0"><span className="font-medium">{h.symbol}</span><span className="ml-3 truncate text-dim">{h.name}</span></span>
                    <span className="shrink-0 text-xs text-faint">{h.type === "ETF" ? "ETF" : h.exchange}</span>
                  </button>
                </li>
              ))}
            </ul>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
