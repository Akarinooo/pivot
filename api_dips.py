"""Dip-buy radar, logging, reconciliation, and settings routes.
Read-only against the broker. `server` is imported inside handlers because server.py includes this router at import time."""
import datetime as dt
import logging
import re

import pandas as pd
from fastapi import APIRouter, HTTPException

from core import addsignal, dips, engine, live, policy, store
from core.cache import cached
from core.providers import YFinanceProvider

log = logging.getLogger("pivot")
router = APIRouter()


def dip_universe():
    import server
    held = [c for c in server.holdings() if not c.endswith(".SI") and not engine.is_fund(c)]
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
    import server
    s = server.snap()
    held, universe = dip_universe()
    # US stocks only, trimmed to finished closes when fetched, so a part-day price is never kept as a close
    close = cached(f"diphist2:{','.join(universe)}", 1800,
                   lambda: dips.completed(YFinanceProvider().history(universe + ["SPY"], "2y")[0]), max_stale=6 * 3600)
    values = {p["code"]: p["value_sgd"] for p in s["positions"]}
    earn = {t: server._safe(lambda t=t: cached(f"nexte:{t}", 12 * 3600, lambda: next_earnings(t))) for t in universe}
    secs = {t: server._safe(lambda t=t: server.sector(t)) for t in universe}
    lt = server.lookthrough_sectors(s["positions"])
    r = dips.radar(universe, close, values, earn, set(held), policy.get(), secs, lt["weights"], unknown=lt.get("missing"))
    # Two-source confirmation on qualifying extra-savings dips so split errors cannot trigger buy alerts
    # (an open call already passed this check, so a live price move cannot hide it)
    quals = [row for row in r["rows"] if row["rule_met"] and row["qualifies"] and not row["call"]]
    if quals:
        second = server.second_source(quals, at_close=True)
        for row in quals:
            chk = second.get(row["ticker"])
            if chk:
                row["second_source"] = chk
                if not chk["ok"]:
                    row["qualifies"] = row["rule_met"] = False
                    row["held_back"] = True
                    row["suggested_sgd"] = 0.0
                    row["blocked"] = f"Held back by two-source price check: {chk['note']}"
    return r


def dip_reconcile():
    """Check moomoo fills against open dip suggestions (read-only)."""
    import server
    p = server.provider()
    pending = [x for x in dips.suggestions() if x["status"] == "pending"]
    if not pending or not hasattr(p, "deals"):
        return
    start = min(dt.date.fromisoformat(x["date"]) for x in pending)
    deals = cached(f"deals:{start}:{dt.date.today()}", 60, lambda: p.deals(start, dt.date.today()), persist=False)
    planned = {e["month"]: {l["ticker"]: l["sgd"] for l in e["lines"]} for e in store.setting("plan_log", [])}
    hist = cached("dipfxvoo", 6 * 3600, lambda: YFinanceProvider().history(["VOO", "SGD=X"], "1y")[0]).ffill()
    dips.reconcile(deals, planned, lambda d: float(hist["SGD=X"].asof(d)), lambda d: float(hist["VOO"].asof(d)))


def dip_calls():
    """The one source for Plan, Today and alerts: matches fills, runs the rule, logs new calls, and marks what is open."""
    import server
    with dips.LOCK:
        try:  # first, so a matched buy already counts against this month's budget in the radar
            dip_reconcile()
        except Exception as e:
            log.warning("dip reconcile failed: %s", e)
        r = dip_radar()
        s = server.snap()
        if hasattr(server.provider(), "_q"):  # never record sample-portfolio stocks into persistent dip_suggestions
            voo_now = live.PRICES.get("VOO") or float(s["close"]["VOO"].dropna().iloc[-1])
            dips.note_suggestions(r["rows"], voo_now, s["usdsgd"])
            called = dips.open_calls()
            for row in r["rows"]:
                row["call"] = called.get(row["ticker"])
    last = {p["code"]: p.get("last") for p in s["positions"]}
    for row in r["rows"]:
        row["live_price"] = live.PRICES.get(row["ticker"]) or last.get(row["ticker"])
    return r


def dips_due():
    """For alerts: open calls with a suggested amount."""
    return [r for r in dip_calls()["rows"] if r["call"] and r["suggested_sgd"] > 0]


@router.get("/api/dips")
def get_dips():
    import server
    r = dip_calls()
    s = server.snap()
    tickers = sorted({e["ticker"] for e in dips.log()} | {"VOO"})
    prices = {**{t: float(v) for t, v in YFinanceProvider().quotes(tickers).items() if v == v}, **live.PRICES} if dips.log() else {}
    r["log"] = dips.track(prices, s["usdsgd"])
    sug_t = sorted({x["ticker"] for x in dips.suggestions()} | {"VOO"})
    sprices = {**{t: float(v) for t, v in YFinanceProvider().quotes(sug_t).items() if v == v}, **live.PRICES} if dips.suggestions() else {}
    r["suggestions"] = dips.outcomes(sprices, s["usdsgd"])
    with dips.LOCK:
        dips.note_results(r["suggestions"])
    return server.clean(r)


@router.post("/api/dips/{ticker}/bought")
def dip_bought(ticker: str, body: dict):
    import server
    if not hasattr(server.provider(), "_q"):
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
    fx = server.snap()["usdsgd"]
    with dips.LOCK:
        dips.record(t, sgd, px, voo, fx)
        dips.mark_followed_manually(t, sgd)
    return get_dips()


@router.post("/api/dips/own")
def dip_own(body: dict):
    """Log a dip buy from the user's own strategy. Price and VOO/FX on that day come from the close
    (or today's live price), unless the user gives the price they paid."""
    import server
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
        fx = server.snap()["usdsgd"]
    else:
        px, voo, fx = at(t), at("VOO"), at("SGD=X")
    paid = float(body.get("price") or 0)
    with dips.LOCK:
        dips.record_own(t, sgd, day.isoformat(), paid if paid > 0 else px, voo, fx, body.get("note") or "")
        call = dips.open_calls().get(t)
        if call and day.isoformat() >= call["date"]:  # that buy answers the open call
            dips.mark_followed_manually(t, sgd, only_open=True)
    return get_dips()


@router.delete("/api/dips/own/{entry_id}")
def dip_own_remove(entry_id: str):
    with dips.LOCK:
        removed = dips.remove_own(entry_id)
    if not removed:
        raise HTTPException(404, "No such entry")
    return get_dips()


@router.post("/api/dips/{ticker}/skip")
def dip_skip(ticker: str):
    with dips.LOCK:
        dips.mark_skipped(ticker.upper())
    return get_dips()


@router.put("/api/dips/settings")
def dip_settings(body: dict):
    keep = {k: body[k] for k in dips.DEFAULTS if k in body}
    store.set_setting("dip_cfg", {**store.setting("dip_cfg", {}), **keep})
    return {"cfg": dips.cfg()}
