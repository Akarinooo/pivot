"""Deposit detection (PIVOT_IMPROVEMENTS 4.4): the monthly plan is triggered by the SGD deposit moomoo shows,
not by a calendar day, so the money does not sit idle. Read-only cash-flow queries."""
import datetime as dt
import logging
import time

import pandas as pd

from core import costs, store

log = logging.getLogger("pivot.deposits")
GAP = 1.6  # moomoo allows 20 cash-flow requests per 30 s


def latest_deposit(provider, days=40, today=None):
    """{date, sgd} of the latest SGD deposit in the last `days` days, or None.
    Uses the days the cost scan already saved; only missing days and the last two (still settling) are fetched live."""
    today = today or dt.date.today()
    start = today - dt.timedelta(days=days - 1)
    cache = store.setting("cashflow_days", {})
    recent = today - dt.timedelta(days=1)
    frames, fetched = [], False
    try:
        for i in range(days):
            day = start + dt.timedelta(days=i)
            key = day.isoformat()
            if key in cache and day < recent:
                rows = cache[key]
            else:
                rows = _fetch(provider, day)
                if day < recent:
                    cache[key] = rows
                    fetched = True
            if rows:
                frames.append(pd.DataFrame(rows))
    finally:  # keep the days fetched so far, even if a later day failed
        if fetched:
            store.set_setting("cashflow_days", {**store.setting("cashflow_days", {}), **cache})
    deps = deposits(pd.concat(frames, ignore_index=True)) if frames else []
    return max(deps, key=lambda d: d["date"]) if deps else None


NOT_DEPOSIT = "Exchange|Dividend|Fund|Interest|Redemption"
MIN_SGD = 50.0


def deposits(cf):
    """External SGD bank deposits >= MIN_SGD (excludes exchanges, dividends, fund redemptions, and
    empty-remark trade sale settlements)."""
    if cf.empty:
        return []
    return [d for d in costs.deposits(cf) if d["sgd"] >= MIN_SGD]


def _fetch(provider, day):
    """One day's cash flows; one retry after a pause (rate limit), then give up so the caller falls back."""
    for attempt in range(2):
        try:
            rows = provider.cash_flow(day).to_dict("records")
            time.sleep(GAP)
            return rows
        except Exception as e:
            log.debug("cash flow %s: %s", day, e)
            if attempt:
                raise
            time.sleep(10)
