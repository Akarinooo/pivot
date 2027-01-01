"""Market, portfolio, watchlist, search, stream, and alert routes.
Read-only against the broker. `server` is imported inside handlers because server.py includes this router at import time."""
import asyncio
import json
import logging
import threading

import pandas as pd
import yfinance as yf
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from core import addsignal, ai, alerts, backtest, exposure, live, market, screener, store
from core.analysis import position_signal, rotation_table
from core.cache import cached
from core.config import FINNHUB_API_KEY, TELEGRAM_BOT_TOKEN
from core.portfolio import bench_for
from core.providers import YFinanceProvider
from core.sectors import BENCHMARK, THEMES

log = logging.getLogger("pivot")
router = APIRouter()
DAY = 86400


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


@router.get("/api/status")
def status():
    import server
    p = server.provider()
    return {"source": p.name, "live": hasattr(p, "_q"), "finnhub": bool(FINNHUB_API_KEY), "ai": ai.available(),
            "telegram": bool(TELEGRAM_BOT_TOKEN)}


@router.get("/api/portfolio")
def portfolio():
    import server
    s = server.snap()
    pos = s["positions"]
    acct = s.get("account")
    return server.clean({
        "positions": pos, "usdsgd": s["usdsgd"], "missing": s["missing"],
        # headline = broker's total assets (stocks + cash) when connected, so it matches the moomoo app
        "total_value": acct["total_assets"] if acct else sum(p["value_sgd"] for p in pos),
        "cash": acct["cash"] if acct else None,
        "total_pl": sum(p["pl_sgd"] for p in pos),
        "flagged": sum(p["signal"] == "TRIM / EXIT" for p in pos),
    })


@router.get("/api/stream")
async def stream():
    """Server-sent events: pushes the price map only when prices actually change (never blocks the event loop)."""
    import server

    def _ensure_live():
        try:
            live.start(server.provider(), server.holdings() + store.setting("watchlist", []))
        except Exception as e:
            log.debug("live.start failed: %s", e)
    threading.Thread(target=_ensure_live, daemon=True, name="live-init").start()

    async def gen():
        version = -1
        while True:
            new_version, prices = await asyncio.to_thread(live.wait, version, 15)
            if new_version != version:
                version = new_version
                yield f"data: {json.dumps(server.clean(prices))}\n\n"
            else:
                yield ": keepalive\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/api/history/{ticker}")
def history(ticker: str, period: str = "1y"):
    import server
    s = server.snap()
    if ticker in s["close"]:
        series = s["traded"][ticker].dropna()
    else:
        series = cached(f"hist:{ticker}", 6 * 3600, lambda: YFinanceProvider().history([ticker, BENCHMARK], "2y")[0][ticker].dropna())
    days = {"3mo": 63, "6mo": 126, "1y": 252, "2y": 504}.get(period, 252)
    df = series.to_frame("close")
    df["sma50"], df["sma200"] = series.rolling(50).mean(), series.rolling(200).mean()
    df = df.iloc[-days:]
    return server.clean([{"t": i.date().isoformat(), **r} for i, r in df.iterrows()])


@router.get("/api/signal/{ticker}")
def signal(ticker: str):
    import server
    return server.clean(signal_for(ticker.upper()))


@router.get("/api/report/{ticker}")
def report(ticker: str):
    import server
    f = server.facts(ticker)
    pos = next((p for p in server.snap()["positions"] if p["code"] == ticker), None)
    sig = pos or server._safe(lambda: signal_for(ticker))
    return server.clean({
        "ticker": ticker, "held": pos is not None, "position": sig, "news": f["news"], "analysts": f["analysts"].head(25),
        "insiders": f["insiders"].head(25), "insider_summary": f["insider_summary"] or None,
        "earnings": {"next_date": f["earnings"]["next_date"], "history": f["earnings"]["history"].reset_index()},
    })


@router.post("/api/ai/{ticker}")
def ai_summary(ticker: str):
    import server
    if not ai.available():
        raise HTTPException(400, "Add ANTHROPIC_API_KEY to .env to enable AI summaries.")
    f = server.facts(ticker)
    pos = next((p for p in server.snap()["positions"] if p["code"] == ticker), None) or server._safe(lambda: signal_for(ticker))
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


@router.get("/api/switch/{ticker}")
def switch(ticker: str):
    import server
    sec = server.sector(ticker)
    if not sec:
        raise HTTPException(404, f"Sector unknown for {ticker}")
    exclude = tuple(server.holdings())
    c = cached(f"switch:{sec}", 12 * 3600, lambda: screener.candidates(sec, list(exclude)))
    c = c[~c["ticker"].isin(exclude)] if not c.empty else c
    return server.clean({"ticker": ticker, "sector": sec, "candidates": c})


@router.get("/api/calendar")
def calendar():
    import server
    held = {c for c in server.holdings() if not c.endswith(".SI")}
    tickers = sorted(set(market.BELLWETHERS) | held)
    e = server.econ()
    earn = cached(f"earn:{','.join(tickers)}", 6 * 3600, lambda: market.upcoming_earnings(tickers))
    news = cached("mnews", 900, market.market_news)
    earn = earn.assign(yours=earn["ticker"].isin(held)) if not earn.empty else earn
    return server.clean({"economic": e, "earnings": earn, "news": news})


@router.get("/api/rotation")
def rotation(period: str = "1y", src: str = "AI / Semis", dst: str = "Cloud Software"):
    import server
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
    return server.clean({"themes": list(THEMES), "table": table.reset_index(),
                         "ratio": [{"t": i.date().isoformat(), "v": float(v)} for i, v in ratio.items()]})


@router.get("/api/exposure")
def get_exposure():
    import server
    s = server.snap()
    secs = {c: server.sector(c) for c in server.holdings()}
    return server.clean(exposure.analyze(s["positions"], secs, s["close"]))


@router.get("/api/backtest")
def get_backtest(horizon: int = 20):
    import server

    def compute():
        codes = server.holdings()
        pairs = [(c, *bench_for(c)) for c in codes]
        benches = {b for _, b, _ in pairs}
        close = YFinanceProvider().history(sorted(set(codes) | benches), "3y")[0]  # not filled: each stock is replayed on its own trading days
        return backtest.run(close, pairs, horizon)
    return server.clean(cached(f"backtest:{server.src_key()}:{horizon}", DAY, compute))


@router.get("/api/search")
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


@router.get("/api/watchlist")
def watchlist():
    import server
    items = []
    for t in store.setting("watchlist", []):
        s = server._safe(lambda t=t: signal_for(t))
        items.append(s or {"code": t, "error": True})
    return server.clean(items)


@router.post("/api/watchlist/{ticker}")
def watch_add(ticker: str):
    import server
    wl = store.setting("watchlist", [])
    t = ticker.upper()
    if t not in wl:
        store.set_setting("watchlist", wl + [t])
        live.start(server.provider(), [t])
    return {"ok": True}


@router.delete("/api/watchlist/{ticker}")
def watch_remove(ticker: str):
    store.set_setting("watchlist", [t for t in store.setting("watchlist", []) if t != ticker.upper()])
    return {"ok": True}


@router.get("/api/alerts")
def alert_history():
    return store.setting("alert_history", [])


@router.post("/api/alerts/test")
def alert_test():
    alerts.notify("Pivot alerts are on", "You will be notified when your monthly plan is ready, a dip rule triggers, or a major economic event is near.")
    return {"ok": True}
