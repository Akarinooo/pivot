"""Monthly decision memo, journal, plan adherence, and cost tracking routes.
Read-only against the broker. `server` is imported inside handlers because server.py includes this router at import time."""
import datetime as dt
import time

import pandas as pd
from fastapi import APIRouter, HTTPException

from core import costs, memo, policy, store
from core.cache import cached
from core.providers import YFinanceProvider

router = APIRouter()
DAY = 86400


def memo_for(month, refresh=False):
    """The month's decision memo, from the saved plan when there is one (kept once made), else from today's plan
    (rebuilt at most every 30 min)."""
    import server
    memos = store.setting("memos", {})
    if month in memos and not refresh:
        return memos[month]
    entries = {e["month"]: e for e in store.setting("plan_log", [])}
    e = entries.get(month)
    if not e and month != dt.date.today().strftime("%Y-%m"):
        raise HTTPException(404, f"No plan saved for {month}")
    prev_m = (pd.Timestamp(f"{month}-01") - pd.DateOffset(months=1)).strftime("%Y-%m")

    def make():
        payload = (e.get("output") or {"month": month, "lines": e["lines"]}) if e else server.current_plan()
        bought = server._safe(lambda: next((r for r in server.purchases() if r["month"] == prev_m), None))
        return memo.write(memo.build(payload, entries.get(prev_m), bought, policy.get()["crash_plan"]))
    if not e:
        return cached(f"memo:{month}", 1800, make, persist=False)
    m = make()
    store.set_setting("memos", dict(sorted({**memos, month: m}.items())[-24:]))
    return m


@router.get("/api/memo")
def get_memo(month: str | None = None, refresh: bool = False):
    import server
    month = month or dt.date.today().strftime("%Y-%m")
    try:
        dt.date.fromisoformat(f"{month}-01")
    except ValueError:
        raise HTTPException(400, "month must look like 2026-11")
    return server.clean(memo_for(month, refresh))


@router.get("/api/journal")
def get_journal():
    return sorted(store.setting("journal", []), key=lambda j: (j["month"], j["t"]), reverse=True)


@router.post("/api/journal")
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


@router.get("/api/plan/following")
def plan_following():
    import server
    bought = server._safe(server.purchases)
    return server.clean({**memo.following(bought or [], store.setting("plan_log", [])), "purchases_available": bought is not None})


@router.get("/api/costs")
def get_costs():
    """All trading fees ever paid (exact, per order) and currency-conversion cost (vs the market rate), by month."""
    import server
    p = server.provider()
    if not hasattr(p, "order_fees"):
        raise HTTPException(503, "Cost tracking needs moomoo OpenD to be running and logged in.")

    def compute():
        end = dt.date.today()
        start = cached("first_order", 30 * DAY, p.first_order_date) or end.replace(day=1)
        start = start.replace(day=1)  # include the deposit/conversion that funded the first order
        fees = cached(f"fees:{start}:{end}", 300, lambda: p.order_fees(start, end), persist=False)
        cf, covered, ndays = costs.ensure_cash_flows(p, start, end)
        fxr = server.plan_market()[0]["SGD=X"].dropna()
        if len(fxr) and fxr.index[0].date() > start:  # older months need a longer rate history
            fxr = cached("fx10y", DAY, lambda: YFinanceProvider().history(["SGD=X", "SPY"], "10y")[0]["SGD=X"].dropna())
        deps_list = costs.deposits(cf)
        if covered >= ndays - 1:
            pending_dep = costs.infer_unsettled_deposit(cf, fees, server.snap().get("account"), today=end)
            if pending_dep:
                deps_list = list(deps_list) + [pending_dep]
        s = costs.summarize(fees, costs.fx_costs(cf, fxr), deps_list, server.snap()["usdsgd"], fx_series=fxr)
        s["since"] = start.isoformat()
        s["fx_days_covered"], s["fx_days_total"] = covered, ndays
        s["fee_schedule"] = "US: 1% under 1 share (cap US$0.99), flat US$0.99 for >=1 share, +9% GST. SGX: 0.03% comm (min S$0.99, waived yr 1) + 0.03% platform (min S$0.99) + 0.04% SGX + 9% GST."
        return s
    # cheap to rebuild (fees are one query, conversions come from saved days), so only a short cache;
    # this keeps the numbers filling in while the background scan runs
    return server.clean({**cached("costs:all", 60, compute, persist=False), "scan": costs.scan_status()})
