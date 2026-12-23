"""Pivot backend. Serves the API under /api and the built React app at /.
Read-only: nothing here can place an order."""
import asyncio
import datetime as dt
import hashlib
import json
import logging
import math
import pathlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from core import addsignal, ai, alerts, backtest, catalysts, costs, deposits, dips, engine, exposure, grades, live, market, memo, \
    plan, policy, research, screener, store
from core.analysis import position_signal, rotation_table
from core.cache import cached, clear as clear_cache, clear_prefixes
from core.config import BUNDLE_DIR, FINNHUB_API_KEY, TELEGRAM_BOT_TOKEN
from core.portfolio import bench_for, snapshot
from core.providers import YFinanceProvider, _opend_running, get_provider, history_net
from core.sectors import BENCHMARK, THEMES

log = logging.getLogger("pivot")
app = FastAPI(title="Pivot")
_provider = None
_last_probe = 0.0
_started_at = time.time()
_plock = threading.Lock()
_warmup_lock = threading.Lock()
_warmup_running = False
_snap_sig_lock = threading.Lock()
_last_snap_sig = None

LIVE_CACHE_PREFIXES = (
    "snap:", "insights:returns:", "insights:lookthrough:", "insights:drag:",
    "costs:", "deals:", "fees:", "deposit:", "quotes:", "ltsec:", "lttop:", "memo:", "purchhist:",
)

DAY = 86400


@app.middleware("http")
async def _cache_hashed_assets(request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/assets/"):
        resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    return resp


def provider():
    """moomoo when OpenD is up, else yfinance. Re-probes quickly during the first minute after launch
    so the app upgrades seamlessly once a freshly started OpenD finishes logging in."""
    global _provider, _last_probe
    with _plock:
        now = time.time()
        interval = 3 if (now - _started_at) < 60 else 20
        upgrade = isinstance(_provider, YFinanceProvider) and not hasattr(_provider, "_q") \
            and now - _last_probe > interval and _opend_running()
        if _provider is None or upgrade:
            _last_probe = now
            p = get_provider()
            if _provider is None or hasattr(p, "_q"):
                if upgrade:
                    # Only clear sample-derived keys; keep persisted Yahoo histories, sectors & look-through intact
                    clear_prefixes(("snap:v2:yf", "backtest:yf:", "memo:", "quotes:", "costs:"))
                _provider = p
        return _provider


def clean(obj):
    """Make pandas/numpy output JSON-safe (NaN -> null, dates -> ISO strings)."""
    if isinstance(obj, pd.DataFrame):
        return [clean(r) for r in obj.reset_index(drop=obj.index.name is None).to_dict("records")]
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, (pd.Timestamp, dt.datetime, dt.date)):
        return obj.isoformat()
    if isinstance(obj, np.generic):
        obj = obj.item()
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    return obj


def src_key():
    return "moomoo" if hasattr(provider(), "_q") else "yf"


def _sync_on_snap_change(s):
    """When live broker positions or cash change (e.g. a new fill or deposit), immediately clear derived
    broker/account caches and subscribe any newly bought tickers so Today/Plan/Portfolio stay aligned."""
    global _last_snap_sig
    p = provider()
    if not hasattr(p, "_q"):
        return
    acct = s.get("account") or {}
    sig = (
        tuple(sorted((x["code"], round(float(x.get("qty") or 0), 4)) for x in s.get("positions", []))),
        round(float(acct.get("cash") or 0)),
    )
    with _snap_sig_lock:
        prev = _last_snap_sig
        _last_snap_sig = sig
    if prev is not None and prev != sig:
        # Clear derived broker caches (excluding snap: itself, which just updated)
        clear_prefixes(tuple(k for k in LIVE_CACHE_PREFIXES if k != "snap:"))
        try:
            live.start(p, [x["code"] for x in s.get("positions", [])])
        except Exception:
            pass


def snap():
    # money totals must never be far out of date: at most 5 minutes old, even on reopen
    s = cached(f"snap:v2:{src_key()}", 60, lambda: snapshot(provider()), max_stale=300)
    _sync_on_snap_change(s)
    return s


def facts(ticker):
    return cached(f"facts:{ticker}", 3 * 3600, lambda: research.facts(ticker))


def sector(ticker):
    try:
        return cached(f"sector:{ticker}", 7 * DAY, lambda: research.sector_of(ticker, strict=True))
    except Exception:
        return None


def holdings():
    return [p["code"] for p in snap()["positions"]]


def econ():
    return cached("econ", 3 * 3600, market.economic_calendar)


# ---------- warm-up & background jobs ----------

def warmup():
    """Fetch what the home screen needs FIRST so /api/today renders without contention,
    then gently pre-warm secondary screens in the background. Serialized so rapid refreshes never stampede."""
    global _warmup_running
    with _warmup_lock:
        if _warmup_running:
            return
        _warmup_running = True
    t0 = time.time()
    try:
        s = snap()
        live.start(provider(), holdings())
        from api_insights import get_today
        _safe(get_today)
        log.info("home warm-up done in %.1fs", time.time() - t0)
        jobs = [econ, lambda: calendar(), lambda: rotation("1y"), lambda: get_exposure(),
                lambda: get_backtest(), lambda: plan_backtest()]
        flagged = [p["code"] for p in s["positions"] if p["signal"] != "HOLD" and not p["code"].endswith(".SI")]
        jobs += [lambda t=t: facts(t) for t in holdings()]
        jobs += [lambda t=t: switch(t) for t in flagged]  # pre-scan replacements for flagged holdings
        with ThreadPoolExecutor(max_workers=2) as ex:
            list(ex.map(lambda f: _safe(f), jobs))
        log.info("full warm-up done in %.1fs", time.time() - t0)
    except Exception as e:
        log.warning("warm-up failed: %s", e)
    finally:
        with _warmup_lock:
            _warmup_running = False


def _safe(f):
    try:
        return f()
    except Exception as e:
        log.debug("warm job failed: %s", e)


@app.on_event("startup")
def on_start():
    threading.Thread(target=warmup, daemon=True, name="warmup").start()
    alerts.start(snap, econ, plan_due, dips_due)
    catalysts.start(catalyst_tickers, lambda t: facts(t)["news"], catalyst_prices)


def catalyst_tickers():
    from core.funds import is_fund
    return [c for c in holdings() + store.setting("watchlist", []) if not c.endswith(".SI") and not is_fund(c)]


def catalyst_prices(tickers):
    return {**{t: float(v) for t, v in YFinanceProvider().quotes(tickers).items() if v == v}, **live.PRICES}


@app.get("/api/catalysts")
def get_catalysts():
    flags = store.setting("catalysts", [])
    tickers = sorted({f["ticker"] for f in flags} | {"SPY"})
    close = cached(f"cathist:{','.join(tickers)}", 6 * 3600, lambda: YFinanceProvider().history(tickers, "1y")[0]) if flags else pd.DataFrame()
    return clean(catalysts.evaluate(close))


@app.post("/api/catalysts/scan")
def scan_catalysts():
    n = catalysts.scan(catalyst_tickers(), lambda t: facts(t)["news"], catalyst_prices)
    return {"new_flags": n, **get_catalysts()}


def plan_due():
    """Once per month, when the deposit lands (seen in moomoo), or on the policy's fallback day when detection is off:
    save the plan, build the memo, and return both so the alert can send the memo.
    Never auto-saves when OpenD is disconnected (sample portfolio), so fake holdings never pollute plan_log."""
    if not hasattr(provider(), "_q"):
        return None
    pol = policy.get()
    today = dt.date.today()
    month = today.strftime("%Y-%m")
    if any(e["month"] == month for e in store.setting("plan_log", [])):
        return None
    dep = deposit_status(pol, wait=None)
    due = dep["this_month"] if dep["source"] == "moomoo" else today.day >= pol["deposit"]["fallback_day"]
    if not due:
        return None
    p = current_plan(pol)
    save_plan_log(p)
    m = memo_for(month, refresh=True)
    return {**p, "memo_text": m["text"]}


# ---------- API ----------

@app.get("/api/status")
def status():
    p = provider()
    return {"source": p.name, "live": hasattr(p, "_q"), "finnhub": bool(FINNHUB_API_KEY), "ai": ai.available(),
            "telegram": bool(TELEGRAM_BOT_TOKEN)}


@app.get("/api/portfolio")
def portfolio():
    s = snap()
    pos = s["positions"]
    acct = s.get("account")
    return clean({
        "positions": pos, "usdsgd": s["usdsgd"], "missing": s["missing"],
        # headline = broker's total assets (stocks + cash) when connected, so it matches the moomoo app
        "total_value": acct["total_assets"] if acct else sum(p["value_sgd"] for p in pos),
        "cash": acct["cash"] if acct else None,
        "total_pl": sum(p["pl_sgd"] for p in pos),
        "flagged": sum(p["signal"] == "TRIM / EXIT" for p in pos),
    })


@app.get("/api/stream")
async def stream():
    """Server-sent events: pushes the price map only when prices actually change (never blocks the event loop)."""
    def _ensure_live():
        try:
            live.start(provider(), holdings() + store.setting("watchlist", []))
        except Exception as e:
            log.debug("live.start failed: %s", e)
    threading.Thread(target=_ensure_live, daemon=True, name="live-init").start()

    async def gen():
        version = -1
        while True:
            new_version, prices = await asyncio.to_thread(live.wait, version, 15)
            if new_version != version:
                version = new_version
                yield f"data: {json.dumps(clean(prices))}\n\n"
            else:
                yield ": keepalive\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/history/{ticker}")
def history(ticker: str, period: str = "1y"):
    s = snap()
    if ticker in s["close"]:
        series = s["close"][ticker].dropna()
    else:
        series = cached(f"hist:{ticker}", 6 * 3600, lambda: YFinanceProvider().history([ticker, BENCHMARK], "2y")[0][ticker].dropna())
    days = {"3mo": 63, "6mo": 126, "1y": 252, "2y": 504}.get(period, 252)
    df = series.to_frame("close")
    df["sma50"], df["sma200"] = series.rolling(50).mean(), series.rolling(200).mean()
    df = df.iloc[-days:]
    return clean([{"t": i.date().isoformat(), **r} for i, r in df.iterrows()])


def signal_for(ticker):
    """Signal for any ticker, held or not."""
    def compute():
        b, bname = bench_for(ticker)
        close = YFinanceProvider().history([ticker, b], "2y")[0].ffill()
        if ticker not in close or close[ticker].dropna().shape[0] < 60:
            raise HTTPException(404, f"No price history for {ticker}")
        label, score, reasons = position_signal(close[ticker], close[b], bname)
        if label == "HOLD":
            ok, why = addsignal.check(ticker, close[ticker], close[b])
            if ok:
                label, reasons = "ADD", why + reasons
        px = close[ticker].dropna()
        return {"code": ticker, "last": float(px.iloc[-1]), "day_pct": float(px.iloc[-1] / px.iloc[-2] - 1),
                "signal": label, "score": score, "reasons": reasons, "vs": bname,
                "spark": [round(float(x), 4) for x in px.iloc[-60:]]}
    return cached(f"signal:{ticker}", 1800, compute)


@app.get("/api/signal/{ticker}")
def signal(ticker: str):
    return clean(signal_for(ticker.upper()))


@app.get("/api/report/{ticker}")
def report(ticker: str):
    f = facts(ticker)
    pos = next((p for p in snap()["positions"] if p["code"] == ticker), None)
    sig = pos or _safe(lambda: signal_for(ticker))
    return clean({
        "ticker": ticker, "held": pos is not None, "position": sig, "news": f["news"], "analysts": f["analysts"].head(25),
        "insiders": f["insiders"].head(25), "insider_summary": f["insider_summary"] or None,
        "earnings": {"next_date": f["earnings"]["next_date"], "history": f["earnings"]["history"].reset_index()},
    })


@app.post("/api/ai/{ticker}")
def ai_summary(ticker: str):
    if not ai.available():
        raise HTTPException(400, "Add ANTHROPIC_API_KEY to .env to enable AI summaries.")
    f = facts(ticker)
    pos = next((p for p in snap()["positions"] if p["code"] == ticker), None) or _safe(lambda: signal_for(ticker))
    lines = ["Price signals: " + "; ".join(pos["reasons"] if pos else [])]
    if pos and "action" in pos:
        lines.append(f"Suggested sizing: {pos['action']} ({pos['why']}); position is {pos['weight']:.0%} of portfolio")
    for _, n in f["news"].iterrows():
        lines.append(f"News {n['date']} ({n['source']}, {n['tone']}): {n['title']}")
    for _, a in f["analysts"].head(15).iterrows():
        lines.append(f"Analyst {pd.Timestamp(a['GradeDate']).date()} {a['Firm']}: {a.get('Action')} "
                     f"{a.get('FromGrade')} -> {a.get('ToGrade')}, PT {a.get('priorPriceTarget')} -> {a.get('currentPriceTarget')}")
    s = f["insider_summary"]
    if s:
        lines.append(f"Insiders 90d: {s['buy']['count']} buys (${s['buy']['value']:,.0f}), "
                     f"{s['sell']['count']} sells (${s['sell']['value']:,.0f})")
    lines.append(f"Next earnings: {f['earnings']['next_date']}")
    text, tin, tout = ai.summarize(ticker, "\n".join(lines))
    return {"text": text, "input_tokens": tin, "output_tokens": tout}


@app.get("/api/switch/{ticker}")
def switch(ticker: str):
    sec = sector(ticker)
    if not sec:
        raise HTTPException(404, f"Sector unknown for {ticker}")
    exclude = tuple(holdings())
    c = cached(f"switch:{sec}", 12 * 3600, lambda: screener.candidates(sec, list(exclude)))
    c = c[~c["ticker"].isin(exclude)] if not c.empty else c
    return clean({"ticker": ticker, "sector": sec, "candidates": c})


@app.get("/api/calendar")
def calendar():
    held = {c for c in holdings() if not c.endswith(".SI")}
    tickers = sorted(set(market.BELLWETHERS) | held)
    e = econ()
    earn = cached(f"earn:{','.join(tickers)}", 6 * 3600, lambda: market.upcoming_earnings(tickers))
    news = cached("mnews", 900, market.market_news)
    earn = earn.assign(yours=earn["ticker"].isin(held)) if not earn.empty else earn
    return clean({"economic": e, "earnings": earn, "news": news})


@app.get("/api/rotation")
def rotation(period: str = "1y", src: str = "AI / Semis", dst: str = "Cloud Software"):
    if period not in ("6mo", "1y", "2y"):
        raise HTTPException(400, "period must be one of 6mo, 1y, 2y")
    if src not in THEMES or dst not in THEMES:
        raise HTTPException(400, "Unknown theme name")
    tickers = sorted({t for v in THEMES.values() for t in v} | {BENCHMARK})
    close, vol = cached(f"rot:{period}", 3600, lambda: YFinanceProvider().history(tickers, period))
    close = close.ffill()
    table = rotation_table(close, vol, THEMES, BENCHMARK)
    ratio = (close[THEMES[dst]].mean(axis=1) / close[THEMES[src]].mean(axis=1)).dropna()
    ratio = ratio / ratio.iloc[0]
    return clean({"themes": list(THEMES), "table": table.reset_index(),
                  "ratio": [{"t": i.date().isoformat(), "v": float(v)} for i, v in ratio.items()]})


@app.get("/api/exposure")
def get_exposure():
    s = snap()
    secs = {c: sector(c) for c in holdings()}
    return clean(exposure.analyze(s["positions"], secs, s["close"]))


@app.get("/api/backtest")
def get_backtest(horizon: int = 20):
    def compute():
        codes = holdings()
        pairs = [(c, *bench_for(c)) for c in codes]
        benches = {b for _, b, _ in pairs}
        close = YFinanceProvider().history(sorted(set(codes) | benches), "3y")[0].ffill()
        return backtest.run(close, pairs, horizon)
    return clean(cached(f"backtest:{src_key()}:{horizon}", DAY, compute))


@app.get("/api/search")
def search(q: str):
    if len(q.strip()) < 1:
        return []
    try:
        quotes = yf.Search(q.strip(), max_results=8, news_count=0, raise_errors=True).quotes
    except Exception as e:
        log.warning("search failed: %r", e)
        raise HTTPException(502, "Search is unavailable right now, try again shortly")
    return [{"symbol": x["symbol"], "name": x.get("shortname") or x.get("longname") or "", "exchange": x.get("exchDisp", ""),
             "type": x.get("quoteType", "")} for x in quotes if x.get("quoteType") in ("EQUITY", "ETF")]


@app.get("/api/watchlist")
def watchlist():
    items = []
    for t in store.setting("watchlist", []):
        s = _safe(lambda t=t: signal_for(t))
        items.append(s or {"code": t, "error": True})
    return clean(items)


@app.post("/api/watchlist/{ticker}")
def watch_add(ticker: str):
    wl = store.setting("watchlist", [])
    t = ticker.upper()
    if t not in wl:
        store.set_setting("watchlist", wl + [t])
        live.start(provider(), [t])
    return {"ok": True}


@app.delete("/api/watchlist/{ticker}")
def watch_remove(ticker: str):
    store.set_setting("watchlist", [t for t in store.setting("watchlist", []) if t != ticker.upper()])
    return {"ok": True}


@app.get("/api/alerts")
def alert_history():
    return store.setting("alert_history", [])


@app.post("/api/alerts/test")
def alert_test():
    alerts.notify("Pivot alerts are on", "You will be notified when your monthly plan is ready, a dip rule triggers, or a major economic event is near.")
    return {"ok": True}


# ---------- dip buys with extra savings ----------

def dip_universe():
    held = [c for c in holdings() if not c.endswith(".SI") and not engine.is_fund(c)]
    watch = [t for t in store.setting("watchlist", []) if not t.endswith(".SI") and not engine.is_fund(t)]
    return held, sorted(set(held) | set(watch))


def next_earnings(t):
    try:
        e = addsignal.earnings_dates(t)
        fut = e.index[e.index >= pd.Timestamp(dt.date.today())]
        return fut.min().date().isoformat() if len(fut) else None
    except Exception:
        return None


def dip_radar():
    s = snap()
    held, universe = dip_universe()
    extra = [t for t in universe if t not in s["close"]]
    close = s["close"]
    if extra:
        wc = cached(f"diphist:{','.join(extra)}", 6 * 3600, lambda: YFinanceProvider().history(extra + ["SPY"], "2y")[0])
        close = pd.concat([close, wc[[c for c in extra if c in wc]]], axis=1)
    values = {p["code"]: p["value_sgd"] for p in s["positions"]}
    earn = {t: _safe(lambda t=t: cached(f"nexte:{t}", 12 * 3600, lambda: next_earnings(t))) for t in universe}
    secs = {t: _safe(lambda t=t: sector(t)) for t in universe}
    r = dips.radar(universe, close, values, earn, set(held), policy.get(), secs, lookthrough_sectors(s["positions"])["weights"])
    # Two-source confirmation on qualifying extra-savings dips so split errors cannot trigger buy alerts
    quals = [row for row in r["rows"] if row["qualifies"]]
    if quals:
        second = second_source(quals)
        for row in quals:
            chk = second.get(row["ticker"])
            if chk:
                row["second_source"] = chk
                if not chk["ok"]:
                    row["qualifies"] = False
                    row["suggested_sgd"] = 0.0
                    row["blocked"] = f"Held back by two-source price check: {chk['note']}"
    return r


def dip_reconcile():
    """Check moomoo fills against open dip suggestions (read-only)."""
    p = provider()
    pending = [x for x in dips.suggestions() if x["status"] == "pending"]
    if not pending or not hasattr(p, "deals"):
        return
    start = min(dt.date.fromisoformat(x["date"]) for x in pending)
    deals = cached(f"deals:{start}:{dt.date.today()}", 60, lambda: p.deals(start, dt.date.today()), persist=False)
    planned = {e["month"]: {l["ticker"]: l["sgd"] for l in e["lines"]} for e in store.setting("plan_log", [])}
    hist = cached("dipfxvoo", 6 * 3600, lambda: YFinanceProvider().history(["VOO", "SGD=X"], "1y")[0]).ffill()
    dips.reconcile(deals, planned, lambda d: float(hist["SGD=X"].asof(d)), lambda d: float(hist["VOO"].asof(d)))


@app.get("/api/dips")
def get_dips():
    try:  # first, so a matched buy already counts against this month's budget in the radar
        dip_reconcile()
    except Exception as e:
        log.warning("dip reconcile failed: %s", e)
    r = dip_radar()
    s = snap()
    if hasattr(provider(), "_q"):  # never record sample-portfolio stocks into persistent dip_suggestions
        voo_now = live.PRICES.get("VOO") or float(s["close"]["VOO"].dropna().iloc[-1])
        dips.note_suggestions(r["rows"], voo_now, s["usdsgd"])
    tickers = sorted({e["ticker"] for e in dips.log()} | {"VOO"})
    prices = {**{t: float(v) for t, v in YFinanceProvider().quotes(tickers).items() if v == v}, **live.PRICES} if dips.log() else {}
    r["log"] = dips.track(prices, s["usdsgd"])
    sug_t = sorted({x["ticker"] for x in dips.suggestions()} | {"VOO"})
    sprices = {**{t: float(v) for t, v in YFinanceProvider().quotes(sug_t).items() if v == v}, **live.PRICES} if dips.suggestions() else {}
    r["suggestions"] = dips.outcomes(sprices, s["usdsgd"])
    return clean(r)


@app.post("/api/dips/{ticker}/bought")
def dip_bought(ticker: str, body: dict):
    if not hasattr(provider(), "_q"):
        raise HTTPException(400, "Connect moomoo OpenD before logging a real dip buy (sample mode is read-only).")
    t = ticker.upper()
    sgd = float(body.get("sgd", 0))
    if sgd <= 0:
        raise HTTPException(400, "Amount must be above zero")
    q = YFinanceProvider().quotes([t, "VOO"])
    px = live.PRICES.get(t) or (float(q[t]) if t in q and q[t] == q[t] else None)
    voo = live.PRICES.get("VOO") or (float(q["VOO"]) if "VOO" in q and q["VOO"] == q["VOO"] else None)
    if not px or not voo:
        raise HTTPException(400, f"Could not fetch a live price for {t} or VOO right now.")
    dips.record(t, sgd, px, voo, snap()["usdsgd"])
    dips.mark_followed_manually(t, sgd)
    return get_dips()


@app.post("/api/dips/own")
def dip_own(body: dict):
    """Log a dip buy from the user's own strategy. Price and VOO/FX on that day come from the close
    (or today's live price), unless the user gives the price they paid."""
    t = str(body.get("ticker", "")).strip().upper().lstrip("$")
    if not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", t):
        raise HTTPException(400, "Enter a ticker, e.g. NVDA or D05.SI")
    sgd = float(body.get("sgd") or 0)
    if sgd <= 0:
        raise HTTPException(400, "Amount must be above zero")
    today = dt.date.today()
    try:
        day = dt.date.fromisoformat(body.get("date") or today.isoformat())
    except ValueError:
        raise HTTPException(400, "Date must be YYYY-MM-DD")
    if day > today or (today - day).days > 360:
        raise HTTPException(400, "Date must be within the last year and not in the future")
    close, _ = YFinanceProvider().history([t, "VOO", "SGD=X"], "1y")
    close = close.ffill()
    if t not in close or close[t].dropna().empty:
        raise HTTPException(400, f"No price data for {t}")
    at = lambda col: float(close[col].asof(pd.Timestamp(day)))
    if day == today:
        px, voo = live.PRICES.get(t) or float(close[t].dropna().iloc[-1]), live.PRICES.get("VOO") or float(close["VOO"].dropna().iloc[-1])
        fx = snap()["usdsgd"]
    else:
        px, voo, fx = at(t), at("VOO"), at("SGD=X")
    paid = float(body.get("price") or 0)
    dips.record_own(t, sgd, day.isoformat(), paid if paid > 0 else px, voo, fx, body.get("note") or "")
    return get_dips()


@app.delete("/api/dips/own/{entry_id}")
def dip_own_remove(entry_id: str):
    if not dips.remove_own(entry_id):
        raise HTTPException(404, "No such entry")
    return get_dips()


@app.post("/api/dips/{ticker}/skip")
def dip_skip(ticker: str):
    dips.mark_skipped(ticker.upper())
    return get_dips()


@app.put("/api/dips/settings")
def dip_settings(body: dict):
    keep = {k: body[k] for k in dips.DEFAULTS if k in body}
    store.set_setting("dip_cfg", {**store.setting("dip_cfg", {}), **keep})
    return {"cfg": dips.cfg()}


def dips_due():
    """For alerts: qualifying stocks with a suggested amount."""
    return [r for r in dip_radar()["rows"] if r["qualifies"] and r["suggested_sgd"] > 0]


# ---------- monthly deposit plan (gap-filling engine, core.engine) ----------

def plan_cfg():
    """The old 70/30 rules' settings: kept for back-compat and as the backtest's comparison only."""
    return {**plan.DEFAULTS, **store.setting("plan_cfg", {})}


def plan_market(years="2y"):
    return cached(f"planmkt2:{years}", 6 * 3600, lambda: YFinanceProvider().history(plan.PLAN_TICKERS + ["VXUS", "SGD=X"], years))


_detect = ThreadPoolExecutor(max_workers=1, thread_name_prefix="deposit")


def deposit_status(pol, wait=8):
    """This month's deposit: the latest SGD deposit moomoo shows (checked at most every 30 min), or the policy's fallback
    day when detection is off or OpenD is down. Also treats a deposit in the last 5 days of the previous month
    (e.g., Dec 29-31 funding Jan 1) as covering this month if no plan was saved on or after that deposit."""
    today = dt.date.today()
    month = today.strftime("%Y-%m")
    out = {"amount_sgd": pol["deposit"]["amount_sgd"], "detected": None, "source": "fallback day", "this_month": False,
           "fallback_day": pol["deposit"]["fallback_day"]}
    p = provider()
    if not (pol["deposit"]["detect_from_moomoo"] and hasattr(p, "cash_flow")):
        return out
    job = _detect.submit(lambda: cached("deposit:latest", 1800, lambda: deposits.latest_deposit(p), persist=False))
    try:
        det = job.result(timeout=wait)
    except FutureTimeout:
        return {**out, "checking": True}
    except Exception as e:
        log.warning("deposit detection failed: %s", e)
        return out
    # If moomoo hasn't posted a same-day / T+2 clearing statement yet, check double-entry SGD cash balance
    if not (det and det["date"][:7] == month) and hasattr(p, "order_fees"):
        try:
            start = (cached("first_order", 30 * DAY, p.first_order_date) or today.replace(day=1)).replace(day=1)
            cf, covered, ndays = costs.cached_cash_flows(start, today)
            if covered >= ndays - 1:
                fees = cached(f"fees:{start}:{today}", 300, lambda: p.order_fees(start, today), persist=False)
                pending_dep = costs.infer_unsettled_deposit(cf, fees, snap().get("account"), today=today)
                if pending_dep and (not det or pending_dep["date"] >= det["date"]):
                    det = pending_dep
        except Exception as e:
            log.debug("unsettled deposit check skipped: %s", e)
    this_month = False
    if det:
        if det["date"][:7] == month:
            this_month = True
        else:
            # Handle month/year boundary: deposit made in last 5 days of prior month (e.g., Dec 30 -> Jan 1)
            dep_d = dt.date.fromisoformat(det["date"])
            days_to_month_start = (today.replace(day=1) - dep_d).days
            if 0 < days_to_month_start <= 5:
                # Only count for the new month if no saved plan already consumed that deposit date
                saved_dates = [dt.date.fromtimestamp(e["saved"]) for e in store.setting("plan_log", []) if e.get("saved")]
                if not any(sd >= dep_d for sd in saved_dates):
                    this_month = True
    return {**out, "detected": det, "source": "moomoo", "this_month": this_month}


def lookthrough_sectors(positions):
    """Sector weights of the whole portfolio counting inside funds (core.lookthrough), else per holding (core.exposure)."""
    pos = [{"code": p["code"], "value_sgd": float(p["value_sgd"])} for p in positions]

    def compute():
        try:
            from core.lookthrough import sector_weights
            return {"source": "look-through", "weights": sector_weights(pos)}
        except Exception as e:
            log.info("look-through sectors unavailable, using per-holding sectors: %s", e)
        secs = {p["code"]: sector(p["code"]) for p in pos}
        ex = exposure.analyze(positions, secs, snap()["close"])
        return {"source": "holdings", "weights": {r["name"]: r["w"] for r in ex["by_sector"]}}
    return cached("ltsec:" + ",".join(sorted(p["code"] for p in pos)), 1800, compute, persist=False)


def quote_prices(tickers):
    """Latest price per ticker in its own currency: live stream, then the snapshot, then a quote, then the daily close."""
    px = {p["code"]: float(p["last"]) for p in snap()["positions"] if p.get("last") == p.get("last") and p.get("last")}
    px.update({t: float(v) for t, v in live.PRICES.items()})
    missing = sorted(t for t in tickers if t not in px)
    if missing:
        q = _safe(lambda: cached(f"quotes:{','.join(missing)}", 300, lambda: provider().quotes(missing), persist=False))
        px.update({t: float(v) for t, v in (q.items() if q is not None else []) if v == v})
    close = plan_market()[0]
    for t in tickers:
        if t not in px and t in close and close[t].notna().any():
            px[t] = float(close[t].dropna().iloc[-1])
    return {t: px[t] for t in tickers if t in px}


def slice_saved():
    """S$ the dip slice is holding as cash right now (after the latest saved plan)."""
    ent = [e for e in store.setting("plan_log", []) if (e.get("output") or {}).get("slice")]
    return float(max(ent, key=lambda e: e["month"])["output"]["slice"].get("pot_after") or 0.0) if ent else 0.0


def slice_state(month):
    """Dip-slice savings carried into `month`: the pot and month count after the latest earlier saved plan."""
    try:
        slice_reconcile()
    except Exception as e:
        log.warning("slice reconcile failed: %s", e)
    prev = [e for e in store.setting("plan_log", []) if e["month"] < month and (e.get("output") or {}).get("slice")]
    extra = {"dip_tickers": sorted(dips.last_buys()), "pl": {x["code"]: x.get("pl_pct") for x in snap()["positions"]}}
    if not prev:
        return {"pot_sgd": 0.0, "months": 0, **extra}
    st = max(prev, key=lambda e: e["month"])["output"]["slice"]
    return {"pot_sgd": float(st.get("pot_after") or 0.0), "months": int(st.get("months") or 0), **extra}


def fundamentals_note(t):
    """Information only (the fundamentals model scored like a coin flip in Pivot's test): a few Yahoo figures."""
    def fetch():
        import yfinance as yf
        i = yf.Ticker(t).info or {}
        parts = []
        if i.get("returnOnEquity") is not None: parts.append(f"return on equity {i['returnOnEquity']:.0%}")
        if i.get("grossMargins") is not None: parts.append(f"gross margin {i['grossMargins']:.0%}")
        if i.get("debtToEquity") is not None: parts.append(f"debt/equity {i['debtToEquity'] / 100:.1f}")
        if i.get("trailingPE"): parts.append(f"P/E {i['trailingPE']:.0f}" + (f" (forward {i['forwardPE']:.0f})" if i.get("forwardPE") else ""))
        if i.get("freeCashflow") and i.get("marketCap"): parts.append(f"free-cash-flow yield {i['freeCashflow'] / i['marketCap']:.1%}")
        return ("Fundamentals (information only, not a buy signal): " + ", ".join(parts) + ".") if parts else None
    return _safe(lambda: cached(f"fundnote:{t}", DAY, fetch))


def news_check(t):
    """The veto is the user's: recent negative headlines, to check whether the reason for the drop breaks the case."""
    def build():
        n = facts(t)["news"]
        cut = pd.Timestamp(dt.date.today() - dt.timedelta(days=14))
        neg = n[(n["tone"] == "negative") & (pd.to_datetime(n["date"]) >= cut)] if len(n) else n
        if not len(neg):
            return f"News check: no negative headlines about {t} in the last 14 days."
        titles = "; ".join(f'"{x}"' for x in neg["title"].head(3))
        return (f"News check: {len(neg)} negative headline{'s' if len(neg) > 1 else ''} in 14 days: {titles}. If one breaks "
                f"the reason to own {t} (fraud, a guidance cut, a lost key customer), skip it: the money stays saved.")
    return _safe(build) or "News check unavailable right now; look at recent headlines before buying."


INDEX_UNIVERSE = json.loads((pathlib.Path(BUNDLE_DIR) / "core" / "index_universe.json").read_text())  # bundled by build.ps1


def slice_scan():
    """The dip rule over the S&P 500 + Nasdaq-100 (plus holdings and watch list). Refreshed every 6 hours; an older
    result (up to 3 days) is served while a new scan runs, so the plan never waits on 500+ downloads after the first."""
    def run():
        held, watch = dip_universe()
        tickers = sorted(set(INDEX_UNIVERSE["tickers"]) | set(watch))
        close = YFinanceProvider().history(tickers, "2y")[0]
        return {"as_of": dt.datetime.now().isoformat(timespec="minutes"), "scanned": int(close.shape[1]),
                "rows": dips.scan(close)}
    return cached("slicescan", 6 * 3600, run, max_stale=3 * DAY)


PRICE_TOLERANCE = 0.08  # Yahoo close vs moomoo live price: allows a normal day's move, catches split errors
DD_TOLERANCE = 0.03     # a dip must still be at least (trigger - tolerance) deep on moomoo's own 52-week high


def second_source(rows):
    """Confirm each candidate's dip on moomoo's own price and 52-week high, so a bad Yahoo split or spin-off adjustment
    cannot pass as a 25% fall. {} when moomoo is unavailable (the pick then says it is unconfirmed)."""
    p = provider()
    if not rows or not hasattr(p, "highs"):
        return {}
    try:
        h = p.highs([r["ticker"] for r in rows])
    except Exception as e:
        log.warning("second-source price check failed: %s", e)
        return {}
    trig = dips.cfg()["trigger"]
    out = {}
    for r in rows:
        if r["ticker"] not in h:
            continue
        last, hi = h[r["ticker"]]
        if not (last > 0 and hi > 0):
            continue
        dd = last / hi - 1
        gap = abs(last / r["price"] - 1)
        ok = gap <= PRICE_TOLERANCE and dd <= trig + DD_TOLERANCE
        out[r["ticker"]] = {"ok": ok, "last": last, "high_52w": hi, "drawdown": dd,
                            "note": (f"Price check: moomoo confirms {r['ticker']} at US${last:.2f}, {abs(dd):.0%} below its "
                                     f"52-week high of US${hi:.2f}.") if ok else
                                    (f"moomoo shows {abs(dd):.0%} below the 52-week high at US${last:.2f} vs Yahoo's "
                                     f"{abs(r['drawdown']):.0%} at US${r['price']:.2f}")}
    return out


def slice_candidates(month):
    """Qualifying dips across the wide list (deepest first), out of cooldown, not skipped this month, with the room
    the single-stock and look-through sector limits leave."""
    skipped = set(store.setting("slice_skips", {}).get(month, []))
    try:
        rows = slice_scan()["rows"]
    except Exception as e:
        log.warning("slice scan failed: %s", e)
        return []
    s = snap()
    values = {p["code"]: float(p["value_sgd"]) for p in s["positions"]}
    sector_w = lookthrough_sectors(s["positions"])["weights"]
    pol = policy.get()
    rows = [r for r in rows if r["ticker"] not in skipped and not dips.in_cooldown(r["ticker"])][:8]
    second = second_source(rows)
    out = []
    for r in rows:
        chk = second.get(r["ticker"])
        if chk and not chk["ok"]:
            log.info("slice pick %s dropped: %s", r["ticker"], chk["note"])
            continue
        r = {**r, "second_source": chk}
        sec = _safe(lambda t=r["ticker"]: sector(t))
        room = min(x for x, _ in dips.limit_caps(r["ticker"], values, pol, sec, sector_w))
        out.append({**r, "sector": sec, "limit_room": room})
        if len(out) >= 5:  # enough choice; sector lookups are one request each
            break
    if out:
        best = next((x for x in out if x["limit_room"] >= (pol.get("slice") or {}).get("min_order_sgd", 200)), out[0])
        sc = best.get("second_source")
        price_note = (sc["note"] if sc else "Price check: moomoo was not available to confirm this dip; compare the chart in "
                      "moomoo with the 52-week high before buying.")
        best["checks"] = [c for c in (price_note, news_check(best["ticker"]), fundamentals_note(best["ticker"])) if c]
    return out


def sgx_carry(month, dep=None):
    """Cash the last saved plan could not turn into a whole SGX unit. Never more than the cash really there, leaving
    out dip-slice savings and this month's deposit; any other spare cash is the user's to decide on."""
    acct = snap().get("account")
    prev = [e for e in store.setting("plan_log", []) if e["month"] < month]
    if not acct or not prev:
        return 0.0
    left = sum(engine.whole_unit_leftover(l["sgd"], l.get("price")) for l in max(prev, key=lambda e: e["month"])["lines"]
               if l["ticker"].endswith(".SI"))
    free = float(acct.get("cash") or 0.0) - slice_saved()
    if dep and dep.get("this_month") and dep.get("detected"):
        free -= float(dep["detected"]["sgd"])
    carry = round(min(left, free), 2)
    return carry if carry >= 1 else 0.0


def plan_inputs(pol=None, deposit_override_sgd=None):
    """Everything the engine reads, JSON-clean, so the saved copy reproduces the decision."""
    pol = pol or policy.get()
    s = snap()
    values = {p["code"]: float(p["value_sgd"]) for p in s["positions"]}
    pc, pv = plan_market()
    pc = pc.ffill()
    funds = {pol["core_funds"]["us"], pol["core_funds"]["exus"]}
    dep = deposit_status(pol)
    if deposit_override_sgd is not None and deposit_override_sgd > 0:
        dep = {**dep, "amount_sgd": float(deposit_override_sgd), "overridden": True}
    lt_top = _safe(lambda: cached("lttop:" + ",".join(sorted(values)), 1800,
                                  lambda: __import__("core.lookthrough", fromlist=["top_companies"]).top_companies(s["positions"]),
                                  persist=False))
    month = dt.date.today().strftime("%Y-%m")
    carry = sgx_carry(month, dep) if pol["core_funds"]["us"].endswith(".SI") else 0.0
    return clean({"month": month, "deposit": dep, "values": values, **({"carry_sgd": carry} if carry else {}),
                  "prices": quote_prices(sorted(funds | set(values))), "usdsgd": float(s["usdsgd"]), "policy": pol,
                  "sectors": lookthrough_sectors(s["positions"])["weights"], "top_companies": lt_top,
                  "themes": plan.theme_stats(pc, pv, pc.index[-1]),
                  "slice": {**slice_state(dt.date.today().strftime("%Y-%m")),
                            "candidates": slice_candidates(dt.date.today().strftime("%Y-%m")) if (pol.get("slice") or {}).get("share") else []}})


def inputs_id(inputs):
    return hashlib.sha1(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()[:12]


def current_plan(pol=None, deposit_override_sgd=None):
    inputs = plan_inputs(pol, deposit_override_sgd=deposit_override_sgd)
    return {**engine.decide(inputs), "inputs": inputs, "inputs_id": inputs_id(inputs)}


SAVED_KEYS = ("lines", "slice", "sleeve", "total_fees_sgd")


def plan_payload(pol=None, deposit_override_sgd=None):
    p = current_plan(pol, deposit_override_sgd=deposit_override_sgd)
    out = {k: v for k, v in p.items() if k != "inputs"}
    saved = next((e for e in store.setting("plan_log", []) if e["month"] == p["month"]), None)
    out["saved"] = saved is not None
    # once saved, the month's orders are the saved ones unless previewing a policy or deposit override
    if pol is None and deposit_override_sgd is None and saved:
        if saved.get("output"):
            out.update({k: saved["output"][k] for k in SAVED_KEYS if k in saved["output"]})
        else:  # saved before plans kept their full output: rebuild the order lines from what was saved
            fx, fxc = saved["usdsgd"], (pol or policy.get())["fx_cost"]
            lines = [{"ticker": l["ticker"], "bucket": engine.bucket_of(l["ticker"]), "sgd": l["sgd"], "role": l.get("role") or None,
                      **engine.price_line(l["ticker"], l["sgd"], l.get("price") or None, fx, fxc),
                      "why": f"Your saved plan for {saved['month']}.", "why_not": [], "grade": None}
                     for l in saved["lines"]]
            note = "This month's plan was saved before the dip slice existed; the slice starts with your next plan."
            out.update(lines=lines, total_fees_sgd=sum(l["fee_sgd"] or 0 for l in lines),
                       slice={**out["slice"], "note": note, "spent": 0.0, "ticker": None},
                       sleeve={**out["sleeve"], "note": note})
        # what next month's plan would be if the deposit arrived today (the real one is made on deposit day)
        nm = (dt.date.today().replace(day=1) + dt.timedelta(days=32)).strftime("%Y-%m")
        carry = sgx_carry(nm) if policy.get()["core_funds"]["us"].endswith(".SI") else 0.0
        nxt = engine.decide({**p["inputs"], "carry_sgd": carry})
        out["next"] = {"month": nm, "lines": [{k: l.get(k) for k in ("ticker", "sgd", "role", "usd", "price", "shares", "fee_sgd", "carry_sgd")}
                                              for l in nxt["lines"]],
                       "note": "Preview at today's prices. Pivot makes the real plan when your next deposit arrives; "
                               "a dip pick can change by then."}
    out["themes"] = [{"theme": k, **v} for k, v in sorted(p["inputs"]["themes"].items(), key=lambda kv: -kv[1]["ret_3m"])]
    out["sectors_source"] = lookthrough_sectors(snap()["positions"])["source"]
    e = econ()
    big = e[e["event"].str.contains(alerts.BIG)] if not e.empty else e
    if not big.empty:  # one line per release (CPI has several sub-series on the same day)
        key = big["when"].astype(str).str[:10] + big["event"].map(lambda x: alerts.BIG.search(x).group(0).lower())
        big = big[~key.duplicated()]
    out["events"] = clean((big if not big.empty else e).head(8))
    return clean(out)


@app.get("/api/plan")
def get_plan(deposit_sgd: float | None = None):
    return plan_payload(deposit_override_sgd=deposit_sgd)


@app.get("/api/policy")
def get_policy():
    return {**policy.get(), "grades": grades.table()}


@app.put("/api/policy")
def put_policy(body: dict):
    try:
        return policy.save(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/policy/preview")
def preview_policy(body: dict):
    """The plan as it would be with these policy changes, without saving them."""
    try:
        pol = policy.preview(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return plan_payload(pol)


@app.get("/api/grades")
def get_grades():
    return grades.table()


@app.get("/api/plan/settings")
def plan_settings():
    return {"cfg": plan_cfg(), "defaults": plan.DEFAULTS}


@app.put("/api/plan/settings")
def save_plan_settings(cfg: dict):
    allowed = {k: type(v)(cfg[k]) for k, v in plan.DEFAULTS.items() if k in cfg}
    store.set_setting("plan_cfg", allowed)
    return {"cfg": plan_cfg()}


BT_TICKERS = sorted(set(plan.PLAN_TICKERS) | {"VXUS", "QQQ"})


@app.get("/api/plan/backtest")
def plan_backtest():
    """The policy engine vs all-VOO vs the old 70/30 rules, from an empty portfolio, after dividend tax, exact fees and FX."""
    pol = policy.get()
    old = {**plan_cfg(), "deposit_sgd": pol["deposit"]["amount_sgd"], "deposit_day": pol["deposit"]["fallback_day"],
           "fx_cost": pol["fx_cost"], "min_order_sgd": pol["deposit"]["min_order_sgd"]}
    key = "planbt3:" + json.dumps([pol["targets"], pol["core_funds"], pol["deposit"], pol["fx_cost"], old], sort_keys=True)

    def compute():
        from core.funds import UCITS_SGX, withholding_rate
        proxies = [UCITS_SGX[t]["backtest_proxy"] for t in pol["core_funds"].values() if t in UCITS_SGX]
        tickers = sorted(set(BT_TICKERS) | set(pol["core_funds"].values()) | set(proxies) | {"SGD=X"})
        net, vol, raw = history_net(tickers, "15y", with_price=True)
        net, raw = net.ffill(), raw.ffill()
        fx = net.pop("SGD=X")
        raw = raw.drop(columns="SGD=X", errors="ignore")
        end = net.index[-1]
        # A new SGX fund is replayed on its index stand-in, turned into SGD, with its own dividend tax. As an SGX
        # ticker it then pays SGX fees and no currency cost, as the real one does.
        stood_in = {}
        for t in set(pol["core_funds"].values()) & set(UCITS_SGX):
            px = UCITS_SGX[t]["backtest_proxy"]
            n, _, r = history_net([px], "15y", with_price=True, rates={px: withholding_rate(t)[0]})
            net[t], raw[t] = (x[px].reindex(net.index).ffill() * fx for x in (n, r))
            stood_in[t] = px
        ex_t = pol["core_funds"]["exus"]
        ex_col = ex_t if ex_t in net and net[ex_t].first_valid_index() <= pd.Timestamp("2015-01-01") else UCITS_SGX.get(ex_t, {}).get("backtest_proxy", "VXUS")
        first = max(pd.Timestamp("2012-01-01"), net[ex_col].first_valid_index(), *(net[t].first_valid_index() for t in stood_in))
        rows = []
        for label, start in ((f"Since {first:%b %Y}", first), ("10 years", end - pd.DateOffset(years=10)),
                             ("5 years", end - pd.DateOffset(years=5)), ("3 years", end - pd.DateOffset(years=3))):
            if start < first:
                continue
            e = engine.simulate(net, raw, fx, pol, start, "engine")
            v = engine.simulate(net, raw, fx, pol, start, "voo")
            o = engine.simulate(net, raw, fx, pol, start, "old", old_cfg=old, volume=vol)
            rows.append({"window": label, "engine_irr": e["irr"], "voo_irr": v["irr"], "old_irr": o["irr"],
                         "engine_dd": e["max_drawdown"], "voo_dd": v["max_drawdown"], "old_dd": o["max_drawdown"],
                         "engine_final": e["final"], "voo_final": v["final"], "old_final": o["final"], "invested": e["invested"],
                         "engine_fees": e["fees"], "voo_fees": v["fees"], "old_fees": o["fees"]})
        us = pol["targets"]["us_share_of_core"]
        all_voo = us >= 1 and pol["core_funds"]["us"] == "VOO"
        return {"rows": rows, "conclusion": engine.conclusion(rows, all_voo), "assumptions": {
            "period": f"{first:%b %Y} to {end:%b %Y}", "withholding": 0.30, "fx_cost": pol["fx_cost"],
            "fee_model": "exact moomoo", "deposit_sgd": pol["deposit"]["amount_sgd"], "deposit_day": pol["deposit"]["fallback_day"],
            "notes": [
                "Prices include dividends, reinvested after the 30% US tax a Singapore holder pays on US-listed funds.",
                *(f"{t} is too new to test, so {px} stands in for it: valued in SGD, {withholding_rate(t)[0]:.1%} dividend tax, "
                  f"SGX fees, no currency cost. Whole-unit rounding is left out." for t, px in stood_in.items()),
                f"Each deposit into a US-listed fund is converted at that day's SGD/USD rate, less a {pol['fx_cost']:.2%} currency cost.",
                "Fees follow moomoo's schedule at each fund's real (split-adjusted) price: 1% capped at US$0.99 under "
                "one share, US$0.99 for one share or more, plus 9% GST.",
                (f"Policy mix: all {pol['core_funds']['us']}, so every deposit buys it and the policy row equals the VOO row "
                 f"when that fund is VOO. The test holds no stocks." if us >= 1 else
                 f"Policy mix: {pol['core_funds']['us']} and {pol['core_funds']['exus']} by the gap-filling rule, US "
                 f"{us:.0%} of the core. The test holds no stocks, so any sleeve share goes to the core."),
                "Old 70/30 rules: VOO/QQQ core with the AI guard worked out from the simulated holdings, and the theme ETF "
                "with the best 3-month return. Their stock top-up had no stocks to buy here, so it topped up theme ETFs "
                "already held instead; the test says nothing about picking stocks.",
                "Worst drop is time-weighted (the value of one unit), so new deposits cannot hide a fall.",
                "One market history, mostly a US-led rise; it does not include 2000-02 or 2008-09.",
            ]}}
    return clean(cached(key, 7 * DAY, compute))


def save_plan_log(p=None, day=None):
    """Record this month's plan with the inputs it was decided from, so it can be reproduced (engine.decide(inputs))
    and compared later with simply buying VOO.
    day: price the plan at that day's close instead of now (for a month whose buys already happened)."""
    p = p or current_plan()
    month = (day or dt.date.today()).strftime("%Y-%m")
    log_ = [e for e in store.setting("plan_log", []) if e["month"] != month]
    usdsgd, prices = p["usdsgd"], {l["ticker"]: l["price"] for l in p["lines"]}
    voo = (p.get("inputs") or {}).get("prices", {}).get("VOO") or prices.get("VOO") or float(plan_market()[0]["VOO"].dropna().iloc[-1])
    if day:
        t = sorted(set(prices) | {"VOO", "SGD=X"})
        lookback = "2y" if (dt.date.today() - day).days > 70 else "3mo"
        h = YFinanceProvider().history(t, lookback)[0].ffill()
        at = lambda c: float(h[c].loc[:pd.Timestamp(day)].dropna().iloc[-1])
        prices, voo, usdsgd = {k: at(k) for k in prices}, at("VOO"), at("SGD=X")
    bucket_labels = {b["key"]: b["label"] for b in p.get("buckets", []) if b.get("key") and b.get("label")}
    entry = {"month": month, "saved": time.time(), "usdsgd": usdsgd, "voo_price": voo, **({"priced_on": day.isoformat()} if day else {}),
             "lines": [{"ticker": l["ticker"], "sgd": l["sgd"], "price": prices[l["ticker"]],
                        **({"carry_sgd": l["carry_sgd"]} if l.get("carry_sgd") else {}),
                        "role": l.get("role") or bucket_labels.get(l.get("bucket")) or engine.LABELS.get(l.get("bucket"), "")} for l in p["lines"]]}
    if p.get("inputs"):
        entry.update(inputs=p["inputs"], inputs_id=p["inputs_id"],
                     output={k: v for k, v in p.items() if k not in ("inputs", "inputs_id", "saved", "events", "themes", "sectors_source")})
    log_.append(entry)
    store.set_setting("plan_log", log_[-60:])
    # Invalidate cached monthly memo so it regenerates from the newly saved plan
    memos = store.setting("memos", {})
    if month in memos:
        memos = {k: v for k, v in memos.items() if k != month}
        store.set_setting("memos", memos)
    return log_


@app.post("/api/plan/log")
def plan_log_save(day: str | None = None, deposit_sgd: float | None = None, body: dict | None = None):
    """body {"lines": [{ticker, sgd, role}]}: record the plan as it stood on `day` (signals change day to day)."""
    if not hasattr(provider(), "_q") and not (body and body.get("lines")):
        raise HTTPException(400, "Connect moomoo OpenD before saving a real monthly plan (sample mode is read-only).")
    p = None
    if body and body.get("lines") and day:
        p = {"usdsgd": snap()["usdsgd"], "lines": [{**l, "price": 0.0, "role": l.get("role", "")} for l in body["lines"]]}
    else:
        p = current_plan(deposit_override_sgd=deposit_sgd)
    save_plan_log(p, day=dt.date.fromisoformat(day) if day else None)
    return plan_log()


def _unspend_slice(e, t, note):
    """Undo a saved plan's slice buy of `t`: the money stays saved, no cooldown starts, fees and sleeve note update."""
    out = e.get("output") or {}
    st = out.get("slice")
    e["lines"] = [l for l in e["lines"] if not (l["ticker"] == t and l.get("role") == "Dip slice")]
    out["lines"] = [l for l in out.get("lines", []) if not (l["ticker"] == t and l.get("role") == "Dip slice")]
    pot = float(st["pot_after"]) + float(st["spent"])
    restored_months = int(st.get("months_before") or st.get("months") or 1)
    msg = note.format(t=t, pot=pot)
    st.update(pot_after=pot, spent=0.0, ticker=None, skipped=t, months=restored_months, note=msg)
    out["total_fees_sgd"] = sum(float(l.get("fee_sgd") or 0) for l in out.get("lines", []))
    if isinstance(out.get("sleeve"), dict):
        out["sleeve"]["note"] = msg
    # Invalidate cached memo for this month so it reflects the skipped slice
    memos = store.setting("memos", {})
    if e.get("month") in memos:
        store.set_setting("memos", {k: v for k, v in memos.items() if k != e["month"]})


SLICE_FILL_DAYS = 10  # a slice pick not in the moomoo fills this long after the plan was saved counts as not bought


def slice_reconcile(today=None):
    """Check each saved plan's slice pick against real moomoo fills (read-only). Bought: confirmed. Not bought within
    SLICE_FILL_DAYS: the money goes back to the slice and the stock's cooldown is lifted."""
    today = today or dt.date.today()
    log_ = store.setting("plan_log", [])
    open_ = [e for e in log_ if ((e.get("output") or {}).get("slice") or {}).get("ticker") and not e["output"]["slice"].get("filled")]
    p = provider()
    if not open_ or not hasattr(p, "deals"):
        return
    start = min(dt.date.fromtimestamp(e["saved"]) for e in open_)
    deals = cached(f"deals:{start}:{today}", 60, lambda: p.deals(start, today), persist=False)
    changed = False
    for e in open_:
        st = e["output"]["slice"]
        t, saved = st["ticker"], dt.date.fromtimestamp(e["saved"])
        f = deals[(deals["code"] == t) & deals["side"].str.upper().str.contains("BUY")
                  & (deals["time"] >= pd.Timestamp(saved) - pd.Timedelta(days=3))] if not deals.empty else deals
        usd = float((f["qty"] * f["price"]).sum()) if len(f) else 0.0
        # Exclude any extra-savings / own dip buy of the same ticker logged around this plan so it isn't double-counted
        extra_dip_sgd = sum(float(x.get("sgd") or 0) for x in dips.log()
                            if x.get("ticker") == t and abs((dt.date.fromisoformat(x["date"]) - saved).days) <= SLICE_FILL_DAYS)
        usd_net = max(0.0, usd - extra_dip_sgd / e["usdsgd"])
        want = st["spent"] / e["usdsgd"]
        if usd_net >= 0.6 * want:  # bought (amounts differ a little with price moves and rounding)
            st.update(filled=True, filled_usd=usd_net)
            changed = True
        elif (today - saved).days > SLICE_FILL_DAYS:
            _unspend_slice(e, t, "{t} was not bought within " + str(SLICE_FILL_DAYS) + " days of the plan, so the S${pot:.0f} stays saved and {t} can be picked again.")
            changed = True
    if changed:
        store.set_setting("plan_log", log_)


@app.post("/api/plan/slice/skip")
def slice_skip(body: dict):
    """The user passes on this month's dip-slice stock (e.g. the news breaks the case): the money stays saved."""
    t = str(body.get("ticker", "")).upper()
    month = dt.date.today().strftime("%Y-%m")
    sk = store.setting("slice_skips", {})
    sk[month] = sorted(set(sk.get(month, [])) | {t})
    store.set_setting("slice_skips", {k: v for k, v in sk.items() if k >= (dt.date.today() - dt.timedelta(days=90)).strftime("%Y-%m")})
    log_ = store.setting("plan_log", [])
    for e in log_:
        st = (e.get("output") or {}).get("slice")
        if e["month"] == month and st and st.get("ticker") == t:
            _unspend_slice(e, t, "You passed on {t}; the S${pot:.0f} stays saved for a later dip.")
            store.set_setting("plan_log", log_)
            break
    return plan_payload()


@app.get("/api/plan/log")
def plan_log():
    entries = store.setting("plan_log", [])
    if not entries:
        return []
    tickers = sorted({l["ticker"] for e in entries for l in e["lines"]} | {"VOO"})
    now = {**{t: float(v) for t, v in YFinanceProvider().quotes(tickers).items() if v == v}, **live.PRICES}
    fx_now = snap()["usdsgd"]
    out = []
    for e in entries:
        fxr = fx_now / e["usdsgd"] if e.get("usdsgd") else 1.0
        plan_now = 0.0
        # money carried over from the previous plan already counts in that month's row
        lines = [{**l, "sgd": l["sgd"] - (l.get("carry_sgd") or 0.0)} for l in e["lines"]]
        for l in lines:
            px_then = l.get("price")
            if px_then and px_then > 0:
                px_now = now.get(l["ticker"], px_then)
                line_fxr = 1.0 if l["ticker"].endswith(".SI") else fxr
                plan_now += l["sgd"] * (px_now / px_then) * line_fxr
            else:
                plan_now += l["sgd"]
        invested = sum(l["sgd"] for l in lines)
        voo_then = e.get("voo_price")
        voo_now = (invested * now.get("VOO", voo_then) / voo_then * fxr) if (voo_then and voo_then > 0) else invested
        out.append({**e, "plan_now": plan_now, "voo_now": voo_now, "invested": invested})
    return clean(out)


REINVEST_USD = 5.0  # fills smaller than this are dividend reinvestments, not deposits


@app.get("/api/purchases")
def purchases(months: int = 12):
    """What was actually bought each month (from moomoo fills), next to that month's saved plan.
    Correctly handles both USD and SGX (.SI, SGD) fill currencies."""
    p = provider()
    if not hasattr(p, "deals"):
        raise HTTPException(503, "Purchase history needs moomoo OpenD to be running and logged in.")
    end = dt.date.today()
    start = (pd.Timestamp(end.replace(day=1)) - pd.DateOffset(months=months - 1)).date()
    d = cached(f"deals:{start}:{end}", 60, lambda: p.deals(start, end), persist=False)
    if d.empty:
        return []
    d = d.assign(local=d["qty"] * d["price"], sg=d["code"].str.endswith(".SI"), month=d["time"].dt.strftime("%Y-%m"))
    is_option = d["code"].str.contains(r"\d{6}[CP]\d+", regex=True)  # e.g. STM260515C47000: no Yahoo prices
    hist_t = sorted(set(d.loc[~is_option, "code"]) | {"VOO", "SGD=X"})
    close = cached(f"purchhist:{','.join(hist_t)}", 6 * 3600, lambda: YFinanceProvider().history(hist_t, "2y")[0]).ffill()
    now_px = {**{t: float(close[t].dropna().iloc[-1]) for t in close if t != "SGD=X" and close[t].notna().any()}, **live.PRICES}
    fx_now = snap()["usdsgd"]
    plans = {e["month"]: e for e in store.setting("plan_log", [])}
    out = []
    for month, g in d.groupby("month", sort=False):
        is_buy = g["side"].str.upper().str.contains("BUY")
        is_reinv = is_buy & ~g["sg"] & (g["local"] < REINVEST_USD)
        buys, reinvest = g[is_buy & ~is_reinv], g[is_reinv]
        sells = g[g["side"].str.upper().str.contains("SELL")]
        lines = []
        for t, b in buys.groupby("code"):
            qty, local_amt = float(b["qty"].sum()), float(b["local"].sum())
            is_sg = t.endswith(".SI")
            # Value each fill on its own trade date so multi-date buys in the same month use exact FX & VOO prices
            sgd_spent, usd_equiv, voo_alt = 0.0, 0.0, 0.0
            voo_now_px = now_px.get("VOO", float(close["VOO"].dropna().iloc[-1]))
            for _, row in b.iterrows():
                amt = float(row["local"])
                day = row["time"].normalize()
                fx_then = float(close["SGD=X"].asof(day))
                if not (fx_then == fx_then and fx_then > 0):
                    fx_then = fx_now
                f_sgd = amt if is_sg else amt * fx_then
                sgd_spent += f_sgd
                usd_equiv += amt / fx_then if is_sg else amt
                if t in now_px:
                    voo_then = float(close["VOO"].asof(day))
                    voo_alt += (f_sgd / fx_then) / voo_then * voo_now_px * fx_now if (voo_then == voo_then and voo_then > 0) else f_sgd
            if t not in now_px:  # options or delisted: value at cost, no VOO comparison
                lines.append({"ticker": t, "qty": qty, "avg_price": local_amt / qty, "ccy": "SGD" if is_sg else "USD",
                              "usd": usd_equiv, "sgd": sgd_spent, "date": b["time"].min().isoformat(),
                              "value_now_sgd": sgd_spent, "voo_alt_sgd": sgd_spent, "unpriced": True})
                continue
            val_now = qty * now_px.get(t, local_amt / qty) * (1.0 if is_sg else fx_now)
            lines.append({"ticker": t, "qty": qty, "avg_price": local_amt / qty, "ccy": "SGD" if is_sg else "USD",
                          "usd": usd_equiv, "sgd": sgd_spent, "date": b["time"].min().isoformat(),
                          "value_now_sgd": val_now, "voo_alt_sgd": voo_alt})
        planned_lines = {l["ticker"]: l for l in plans.get(month, {}).get("lines", [])}
        planned = {t: l["sgd"] for t, l in planned_lines.items()}
        dip_buys = {e["ticker"] for e in dips.log() if e["date"][:7] == month}
        for ln in lines:
            ln["planned_sgd"] = planned.get(ln["ticker"])
            ln["dip"] = ln["ticker"] in dip_buys and not ln["planned_sgd"]
            as_plan = False
            if ln["planned_sgd"]:
                want = float(ln["planned_sgd"])
                if abs(ln["sgd"] - want) / want < 0.10:
                    as_plan = True
                elif ln["ticker"].endswith(".SI"):
                    # SGX has no fractional shares: buying the exact executable whole-unit count (or +1 with rollover) is as planned
                    px = float((planned_lines.get(ln["ticker"]) or {}).get("price") or ln["avg_price"] or 0)
                    if px > 0:
                        units = math.floor(max(0.0, want - engine.sg_fee_sgd(want)) / px)
                        targets = [u * px for u in (units, units + 1) if u >= 1]
                        as_plan = any(abs(ln["sgd"] - tgt) / tgt < 0.10 for tgt in targets)
            ln["status"] = "dip buy (savings)" if ln["dip"] else \
                ("as planned" if as_plan else "differs from plan") \
                if ln["planned_sgd"] else "your own pick" if planned else "not in plan"
        # the money that went in outside dip buys, had it followed the saved plan's mix (bought at the plan's prices)
        plan_alt = None
        if month in plans:
            e = plans[month]
            plan_total = sum(l["sgd"] for l in e["lines"])
            if plan_total > 0:
                fxr = fx_now / e["usdsgd"] if e.get("usdsgd") else 1.0
                plan_end = sum(
                    l["sgd"] * (now_px.get(l["ticker"], l["price"]) / l["price"]) * (1.0 if l["ticker"].endswith(".SI") else fxr)
                    if (l.get("price") and l["price"] > 0) else l["sgd"]
                    for l in e["lines"]
                )
                growth = plan_end / plan_total
                plan_alt = sum(l["sgd"] for l in lines if not l["dip"]) * growth
        bought = {l["ticker"] for l in lines}
        out.append({"month": month, "lines": sorted(lines, key=lambda l: -l["sgd"]), "has_plan": month in plans,
                    "regular_sgd": sum(l["sgd"] for l in lines if not l["dip"]),
                    "regular_now_sgd": sum(l["value_now_sgd"] for l in lines if not l["dip"]), "plan_alt_sgd": plan_alt,
                    "missing": [{"ticker": t, "planned_sgd": s} for t, s in planned.items() if t not in bought],
                    "total_sgd": sum(l["sgd"] for l in lines), "value_now_sgd": sum(l["value_now_sgd"] for l in lines),
                    "voo_alt_sgd": sum(l["voo_alt_sgd"] for l in lines), "reinvest_usd": float(reinvest["local"].sum()),
                    "sells": sells[["code", "qty", "price", "time"]]})
    return clean(sorted(out, key=lambda m: m["month"], reverse=True))


# ---------- monthly memo, journal, and did I follow the plan ----------

def memo_for(month, refresh=False):
    """The month's decision memo, from the saved plan when there is one (kept once made), else from today's plan
    (rebuilt at most every 30 min)."""
    memos = store.setting("memos", {})
    if month in memos and not refresh:
        return memos[month]
    entries = {e["month"]: e for e in store.setting("plan_log", [])}
    e = entries.get(month)
    if not e and month != dt.date.today().strftime("%Y-%m"):
        raise HTTPException(404, f"No plan saved for {month}")
    prev_m = (pd.Timestamp(f"{month}-01") - pd.DateOffset(months=1)).strftime("%Y-%m")

    def make():
        payload = (e.get("output") or {"month": month, "lines": e["lines"]}) if e else current_plan()
        bought = _safe(lambda: next((r for r in purchases() if r["month"] == prev_m), None))
        return memo.write(memo.build(payload, entries.get(prev_m), bought, policy.get()["crash_plan"]))
    if not e:
        return cached(f"memo:{month}", 1800, make, persist=False)
    m = make()
    store.set_setting("memos", dict(sorted({**memos, month: m}.items())[-24:]))
    return m


@app.get("/api/memo")
def get_memo(month: str | None = None, refresh: bool = False):
    month = month or dt.date.today().strftime("%Y-%m")
    try:
        dt.date.fromisoformat(f"{month}-01")
    except ValueError:
        raise HTTPException(400, "month must look like 2026-11")
    return clean(memo_for(month, refresh))


@app.get("/api/journal")
def get_journal():
    return sorted(store.setting("journal", []), key=lambda j: (j["month"], j["t"]), reverse=True)


@app.post("/api/journal")
def add_journal(body: dict):
    """One line on why a month went differently from the plan."""
    month, text = str(body.get("month") or dt.date.today().strftime("%Y-%m")), str(body.get("text") or "").strip()
    try:
        dt.date.fromisoformat(f"{month}-01")
    except ValueError:
        raise HTTPException(400, "month must look like 2026-11")
    if not text or len(text) > 1000:
        raise HTTPException(400, "Write a note of 1 to 1000 characters")
    store.set_setting("journal", (store.setting("journal", []) + [{"month": month, "text": text, "t": time.time()}])[-500:])
    return get_journal()


@app.get("/api/plan/following")
def plan_following():
    bought = _safe(purchases)
    return clean({**memo.following(bought or [], store.setting("plan_log", [])), "purchases_available": bought is not None})


@app.get("/api/costs")
def get_costs():
    """All trading fees ever paid (exact, per order) and currency-conversion cost (vs the market rate), by month."""
    p = provider()
    if not hasattr(p, "order_fees"):
        raise HTTPException(503, "Cost tracking needs moomoo OpenD to be running and logged in.")

    def compute():
        end = dt.date.today()
        start = cached("first_order", 30 * DAY, p.first_order_date) or end.replace(day=1)
        start = start.replace(day=1)  # include the deposit/conversion that funded the first order
        fees = cached(f"fees:{start}:{end}", 300, lambda: p.order_fees(start, end), persist=False)
        cf, covered, ndays = costs.ensure_cash_flows(p, start, end)
        fxr = plan_market()[0]["SGD=X"].dropna()
        if len(fxr) and fxr.index[0].date() > start:  # older months need a longer rate history
            fxr = cached("fx10y", DAY, lambda: YFinanceProvider().history(["SGD=X", "SPY"], "10y")[0]["SGD=X"].dropna())
        deps_list = costs.deposits(cf)
        if covered >= ndays - 1:
            pending_dep = costs.infer_unsettled_deposit(cf, fees, snap().get("account"), today=end)
            if pending_dep:
                deps_list = list(deps_list) + [pending_dep]
        s = costs.summarize(fees, costs.fx_costs(cf, fxr), deps_list, snap()["usdsgd"], fx_series=fxr)
        s["since"] = start.isoformat()
        s["fx_days_covered"], s["fx_days_total"] = covered, ndays
        s["fee_schedule"] = "US: 1% under 1 share (cap US$0.99), flat US$0.99 for >=1 share, +9% GST. SGX: 0.03% comm (min S$0.99, waived yr 1) + 0.03% platform (min S$0.99) + 0.04% SGX + 9% GST."
        return s
    # cheap to rebuild (fees are one query, conversions come from saved days), so only a short cache;
    # this keeps the numbers filling in while the background scan runs
    return clean({**cached("costs:all", 60, compute, persist=False), "scan": costs.scan_status()})


@app.post("/api/refresh")
def refresh(full: bool = False):
    """Refresh live broker & account views quickly without nuking 7-day Yahoo histories/sectors (pass full=true for a cold wipe)."""
    if full:
        clear_cache()
    else:
        clear_prefixes(LIVE_CACHE_PREFIXES)
    costs.reset_scan_throttle()
    threading.Thread(target=warmup, daemon=True, name="warmup").start()
    return {"ok": True}


from api_insights import router as insights_router; app.include_router(insights_router)  # noqa: E402

DIST = BUNDLE_DIR / "web" / "dist"
if DIST.exists():
    _DIST_ROOT = DIST.resolve()
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        if path:
            f = (DIST / path).resolve()
            if f.is_relative_to(_DIST_ROOT) and f.is_file():
                return FileResponse(f)
        return FileResponse(DIST / "index.html")
