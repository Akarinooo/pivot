import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

export type Position = {
  code: string; qty: number; cost_price: number; last: number | null; ccy: "USD" | "SGD";
  value_sgd: number; pl_sgd: number; pl_pct: number | null; day_pct: number;
  vs: string; signal: "ADD" | "HOLD" | "WATCH" | "TRIM / EXIT"; score: number; reasons: string[]; spark: number[];
  weight: number; vol: number | null; action: string; sell_pct: number; sell_sgd: number; why: string;
  checklist?: string[];
};
export type Signal = Pick<Position, "code" | "last" | "day_pct" | "signal" | "score" | "reasons" | "vs" | "spark"> & { error?: boolean };
export type Exposure = {
  by_sector: { name: string; w: number }[]; by_theme: { name: string; w: number }[];
  ai_share: number; avg_corr: number | null; effective_bets: number | null; n_holdings: number; warnings: string[];
};
type Stat = { n: number; avg_excess: number | null; hit_rate: number | null };
export type Backtest = {
  horizon_days: number; overall: Record<"HOLD" | "WATCH" | "TRIM / EXIT", Stat>;
  holdings: ({ ticker: string; hold: Stat; watch: Stat; "trim_exit": Stat; last_trim: string | null })[];
};
export type SearchHit = { symbol: string; name: string; exchange: string; type: string };
export type Portfolio = {
  positions: Position[]; usdsgd: number; missing: string[];
  total_value: number; total_pl: number; flagged: number; cash: number | null;
};
export type Status = { source: string; live: boolean; finnhub: boolean; ai: boolean; telegram: boolean };
export type News = { date: string; title: string; source: string; link: string | null; tone: "positive" | "negative" | "neutral" };
export type Report = {
  ticker: string; held: boolean; position: (Signal & Partial<Position>) | null; news: News[];
  analysts: Record<string, any>[]; insiders: Record<string, any>[];
  insider_summary: { buy: { count: number; value: number }; sell: { count: number; value: number } } | null;
  earnings: { next_date: string | null; history: Record<string, any>[] };
};
export type Candidate = { ticker: string; name: string; score: number; "3M %": number; "next earnings": string | null; why: string[] };
export type Calendar = {
  economic: { when: string; event: string; period: string; expected: number | null; last: number | null }[];
  earnings: { date: string; ticker: string; yours: boolean }[];
  news: News[];
};
export type Rotation = { themes: string[]; table: Record<string, any>[]; ratio: { t: string; v: number }[] };
export type Bar = { t: string; close: number; sma50: number | null; sma200: number | null };

export type Grade = "A" | "B" | "C" | "D" | null;
export type ProjectionPath = { year: number; p10: number; p50: number; p90: number; deposited?: number | null; deposited_nominal?: number | null };
export type Projection = {
  years: number; monthly_sgd?: number; source?: string;
  paths: ProjectionPath[]; target_sgd: number | null; prob_reach_target: number | null;
};
/** /api/projection: the same projection as Today's, plus what it assumes. */
export type ProjectionDetail = Projection & { monthly_sgd: number; assumptions: { source: string; method?: string; tax_drag_pct?: number } };
export type TodayOrderLine = {
  ticker: string; sgd: number; usd: number | null; price?: number | null; shares: number | null; fee_sgd: number;
  why: string; why_not: string[]; grade: Grade; role?: string | null; checks?: string[]; swap?: import("./views/parts").Swap | null;
};
export type TodayNeed = {
  kind: string; severity: "info" | "review" | "action"; title: string; detail: string;
  link: "plan" | "portfolio" | "evidence" | "research"; ticker?: string | null;
  plan_tab?: "month" | "policy" | "history";
};
export type TodayHealth = { key: string; label: string; grade: Grade; value: number | null; detail: string };
/** /api/today: the home screen in one call. Any block can be null; `errors` says why. */
export type Today = {
  progress: {
    value_sgd: number | null; deposited_sgd: number | null; mwr: number | null; mwr_basis?: string | null;
    voo_value_sgd: number | null; voo_mwr: number | null; gain_sgd: number | null; since: string | null;
    projection: Projection | null; crash_plan?: string | null;
  } | null;
  orders: {
    month: string; lines: TodayOrderLine[];
    deposit: { amount_sgd: number; detected: { date: string; sgd: number } | null; source: string; this_month?: boolean; checking?: boolean; fallback_day?: number } | null;
    total_fees_sgd: number | null; saved: boolean; filled: Record<string, boolean> | null;
    filled_sgd?: Record<string, number> | null; next?: import("./views/parts").NextPlan | null; done?: boolean;
  } | null;
  needs: TodayNeed[] | null;
  health: TodayHealth[] | null;
  allocation: import("./three/alloc").Allocation | null;
  cash: { cash_sgd: number | null; slice_saved_sgd?: number; last_deposit: { date: string; sgd: number } | null; idle_days: number | null; flag: boolean } | null;
  errors: Record<string, string>; as_of: string;
};

// ---------- Client SWR cache & request deduplication ----------

const CACHE_STALE_MS = 15_000;
const _cache = new Map<string, { data: unknown; ts: number }>();
const _inflight = new Map<string, Promise<unknown>>();
let _cacheGen = 0;

/** Clear cached GET responses (all, or matching prefix). Called automatically on mutating requests. */
export function invalidateApi(prefix?: string) {
  _cacheGen++;
  if (!prefix) {
    _cache.clear();
    _inflight.clear();
    return;
  }
  for (const k of [..._cache.keys()]) if (k.startsWith(prefix)) _cache.delete(k);
  for (const k of [..._inflight.keys()]) if (k.startsWith(prefix)) _inflight.delete(k);
}

const _mounted = new Set<(quiet: boolean) => void>();

/** Refetch everything on screen in place, so open tabs, disclosures and half-typed forms survive.
 *  quiet: a failed background refresh keeps the figures already shown. */
export function revalidateApi(quiet = false) {
  invalidateApi();
  _mounted.forEach((fn) => fn(quiet));
}

const READONLY_POSTS = ["/policy/preview", "/ai/"];

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api${path}`, init);
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { msg = (await r.json()).detail ?? msg; } catch {}
    throw new Error(msg);
  }
  const data = (await r.json()) as T;
  const method = (init?.method ?? "GET").toUpperCase();
  if (method !== "GET" && method !== "HEAD" && !READONLY_POSTS.some((p) => path.startsWith(p))) {
    invalidateApi();
  }
  return data;
}

function fetchGet<T>(path: string, force = false): Promise<T> {
  if (!force) {
    const running = _inflight.get(path);
    if (running) return running as Promise<T>;
  }
  const gen = _cacheGen;
  const p = api<T>(path)
    .then((res) => {
      if (gen === _cacheGen) _cache.set(path, { data: res, ts: Date.now() });
      return res;
    })
    .finally(() => {
      if (_inflight.get(path) === p) _inflight.delete(path);
    });
  _inflight.set(path, p);
  return p;
}

/** Quietly warm the cache on nav hover/intent without throwing or disrupting current views. */
export function prefetchApi(path: string) {
  const hit = _cache.get(path);
  if (hit && Date.now() - hit.ts < CACHE_STALE_MS) return;
  if (_inflight.has(path)) return;
  fetchGet(path).catch(() => {});
}

/** Stale-while-revalidate hook: tab switches render cached data in 0ms and silently refresh when stale. */
export function useApi<T>(path: string | null) {
  const cached = path ? (_cache.get(path)?.data as T | undefined) ?? null : null;
  const [data, setData] = useState<T | null>(cached);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!cached && !!path);
  const reqRef = useRef(0);

  const hasData = useRef(false);
  hasData.current = data !== null;

  const load = useCallback((force = true, quiet = false) => {
    if (!path) return;
    const hit = _cache.get(path);
    if (!force && hit && Date.now() - hit.ts < CACHE_STALE_MS) {
      setData(hit.data as T);
      setLoading(false);
      setError(null);
      return;
    }
    const id = ++reqRef.current;
    if (!hit && !hasData.current) setLoading(true);
    if (!quiet) setError(null);
    fetchGet<T>(path, force)
      // unchanged answers keep the old object, so effects that copy it into a form do not run again
      .then((res) => { if (reqRef.current === id) { setError(null); setData((old) => (JSON.stringify(old) === JSON.stringify(res) ? old : res)); } })
      .catch((e) => { if (reqRef.current === id && !(quiet && hasData.current)) setError(String(e?.message ?? e)); })
      .finally(() => { if (reqRef.current === id) setLoading(false); });
  }, [path]);

  useEffect(() => {
    reqRef.current++;
    if (!path) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    const hit = _cache.get(path);
    setData(hit ? (hit.data as T) : null);
    setError(null);
    if (hit && Date.now() - hit.ts < CACHE_STALE_MS) {
      setLoading(false);
      return;
    }
    load(false);
  }, [path, load]);

  useEffect(() => {
    if (!path) return;
    const fn = (quiet: boolean) => load(false, quiet);
    _mounted.add(fn);
    return () => { _mounted.delete(fn); };
  }, [path, load]);

  const reload = useCallback(() => load(true), [load]);
  return { data, error, loading, reload };
}

// ---------- Isolated live-price store (prevents SSE ticks from re-rendering unrelated views) ----------

let _quotes: Record<string, number> = {};
let _connected = false;
const _quoteSubs = new Set<() => void>();
const _connSubs = new Set<() => void>();

function _setQuotes(next: Record<string, number>) {
  _quotes = next;
  _quoteSubs.forEach((fn) => fn());
}
function _setConnected(next: boolean) {
  if (_connected === next) return;
  _connected = next;
  _connSubs.forEach((fn) => fn());
}

/** Manages the single SSE connection in App without subscribing App to price-tick re-renders. */
export function useLiveStream(enabled: boolean, liveKey?: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const es = new EventSource("/api/stream");
    es.onopen = () => _setConnected(true);
    es.onerror = () => _setConnected(false);
    es.onmessage = (e) => { try { _setQuotes(JSON.parse(e.data)); } catch {} };
    return () => { _setConnected(false); es.close(); };
  }, [enabled, liveKey]);
  return useSyncExternalStore(
    (cb) => { _connSubs.add(cb); return () => { _connSubs.delete(cb); }; },
    () => _connected,
  );
}

/** Subscribe to live quotes only inside components that render live prices (Tape, Overview). */
export function useLiveQuotes() {
  return useSyncExternalStore(
    (cb) => { _quoteSubs.add(cb); return () => { _quoteSubs.delete(cb); }; },
    () => _quotes,
  );
}

/** Parse YYYY-MM-DD as local calendar date to avoid UTC-midnight off-by-one shifts west of UTC. */
export function parseLocalDate(s: string): Date {
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    const [y, m, d] = s.split("-").map(Number);
    return new Date(y, m - 1, d);
  }
  return new Date(s);
}

export const fmtSGD = (v: number) =>
  !Number.isFinite(v) ? "-" : `${v < -0.5 ? "-" : ""}S$${Math.abs(v).toLocaleString("en-SG", { maximumFractionDigits: 0 })}`;
export const fmtSGD2 = (v: number) =>
  !Number.isFinite(v) ? "-" : `${v < -0.005 ? "-" : ""}S$${Math.abs(v).toLocaleString("en-SG", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
export const fmtPct = (v: number | null | undefined, d = 1) =>
  v == null || !Number.isFinite(v) ? "-" : `${v >= 0 ? "+" : "-"}${Math.abs(v * 100).toFixed(d)}%`;
export const fmtUSD = (v: number) =>
  !Number.isFinite(v) ? "-" : `${v < 0 ? "-" : ""}$${Math.abs(v) >= 1e9 ? (Math.abs(v) / 1e9).toFixed(1) + "B" : Math.abs(v) >= 1e6 ? (Math.abs(v) / 1e6).toFixed(1) + "M" : Math.round(Math.abs(v)).toLocaleString()}`;
export const fmtDateYear = (s: string | null | undefined) =>
  s ? parseLocalDate(s).toLocaleDateString("en-SG", { day: "numeric", month: "short", year: "numeric" }) : "-";
export const fmtDate = (s: string | null | undefined) =>
  s ? parseLocalDate(s).toLocaleDateString("en-SG", { day: "numeric", month: "short" }) : "-";
