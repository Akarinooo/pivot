"""What trading actually cost: broker fees per order (exact, from moomoo) and currency-conversion cost
(estimated: moomoo's rate vs the market's daily SGD/USD rate on that day).

moomoo SG US schedule: under 1 share = 1% (capped US$0.99), >= 1 share = flat US$0.99, plus 9% GST.
moomoo SG SGX schedule: 0.03% commission (min S$0.99, waived Year 1) + 0.03% platform (min S$0.99) + 0.04% SGX, plus 9% GST.
"""
import datetime as dt
import logging
import re
import threading
import time

import pandas as pd

from core import store

log = logging.getLogger("pivot.costs")
RATE_SGD_USD = re.compile(r"SGD\s*->\s*USD\s*([\d.]+)")
RATE_USD_SGD = re.compile(r"USD\s*->\s*SGD\s*([\d.]+)")

_scan = {"running": False, "done": 0, "total": 0}
_scan_lock = threading.Lock()
_scan_done = threading.Event()
_scan_done.set()
_last_recent_scan = 0.0
SETTLE_DAYS = 7  # re-check recent days so late-night SGT PayNow & T+2 clearings are never permanently frozen empty


def reset_scan_throttle():
    global _last_recent_scan
    _last_recent_scan = 0.0


def cached_cash_flows(start: dt.date, end: dt.date):
    """Cash-flow rows already fetched, plus how many days are covered."""
    cache = store.setting("cashflow_days", {})
    days = [(start + dt.timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    frames = [pd.DataFrame(cache[d]) for d in days if cache.get(d)]
    covered = sum(1 for d in days if d in cache)
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), covered, len(days)


def needs_scan(start: dt.date, end: dt.date):
    """True when days are missing, old empty trade days haven't been healed yet, or recent unsettled days are due."""
    cache = store.setting("cashflow_days", {})
    days = [(start + dt.timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    if any(d not in cache for d in days):
        return True
    if not store.setting("cashflow_v2_healed"):
        return True
    return (time.time() - _last_recent_scan) > 1800


def _empty_trade_days(provider, start: dt.date, end: dt.date, cache: dict):
    """Find past dates where filled trades exist yet cashflow_days was previously cached empty (e.g. late-night SGT clearing)."""
    try:
        from core import returns
        fills = returns.all_fills(provider, start, end)
        if fills.empty or "time" not in fills:
            return []
        trade_days = sorted({pd.Timestamp(t).date() for t in fills["time"]})
        return [d for d in trade_days if start <= d <= end and not cache.get(d.isoformat())]
    except Exception as e:
        log.debug("empty trade-day check skipped: %s", e)
        return []


def scan_cash_flows(provider, start: dt.date, end: dt.date, wait_if_running: bool = False):
    """Fetch missing and unsettled recent days (moomoo limit: 20 req / 30s).
    Recent days (<= SETTLE_DAYS old) are always re-checked so late-night SGT deposits booked onto the prior US
    clearing date are never permanently missed. Also performs a one-time self-heal of empty trade dates."""
    global _last_recent_scan
    with _scan_lock:
        if _scan["running"]:
            already = True
        else:
            already = False
            _scan.update(running=True, done=0)
            _scan_done.clear()
    if already:
        if wait_if_running:
            _scan_done.wait(timeout=25)
        return
    try:
        cache = dict(store.setting("cashflow_days", {}))
        today = dt.date.today()
        settle_cutoff = today - dt.timedelta(days=SETTLE_DAYS)
        all_days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
        todo_set = {d for d in all_days if d.isoformat() not in cache or d >= settle_cutoff}
        healed_before = bool(store.setting("cashflow_v2_healed"))
        heal_days = set() if healed_before else set(_empty_trade_days(provider, start, end, cache))
        todo = sorted(todo_set | heal_days)
        _scan["total"] = len(todo)
        # Small batches (<= 15 req) stay safely inside moomoo's 20 req / 30s window without long 1.6s waits
        pause = 0.15 if len(todo) <= 15 else 1.6
        updates = {}
        changed = False
        heal_ok = True
        for i, day in enumerate(todo):
            for attempt in range(4):
                try:
                    rows = provider.cash_flow(day).to_dict("records")
                    break
                except Exception as e:
                    log.debug("cash flow %s: %s", day, e)
                    time.sleep(10 * (attempt + 1))  # rate limit hit: wait it out
            else:
                if day in heal_days:
                    heal_ok = False
                continue
            ds = day.isoformat()
            if cache.get(ds) != rows:
                changed = True
            updates[ds] = rows
            if i % 20 == 0 and updates:
                store.set_setting("cashflow_days", {**store.setting("cashflow_days", {}), **updates})
                updates.clear()
            _scan["done"] = i + 1
            if i + 1 < len(todo):
                time.sleep(pause)
        if updates:
            store.set_setting("cashflow_days", {**store.setting("cashflow_days", {}), **updates})
        if not healed_before and heal_ok:
            store.set_setting("cashflow_v2_healed", True)
        _last_recent_scan = time.time()
        if changed:
            from core import cache as _cache
            _cache.clear_prefixes(("insights:returns:", "costs:"))
    finally:
        with _scan_lock:
            _scan["running"] = False
            _scan_done.set()


def pending_days(start: dt.date, end: dt.date):
    """Estimate how many missing + recent unsettled days need fetching (used to decide sync vs background scan)."""
    cache = store.setting("cashflow_days", {})
    today = dt.date.today()
    settle_cutoff = today - dt.timedelta(days=SETTLE_DAYS)
    all_days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    return sum(1 for d in all_days if d.isoformat() not in cache or d >= settle_cutoff)


def ensure_cash_flows(provider, start: dt.date, end: dt.date, sync_max: int = 15):
    """Single coordinated entry point for all callers (returns, costs, tax): synchronously finishes small
    gaps/heals (waiting if another thread already started the scan) and runs large initial scans in the background."""
    if needs_scan(start, end):
        if pending_days(start, end) <= sync_max:
            scan_cash_flows(provider, start, end, wait_if_running=True)
        else:
            threading.Thread(target=scan_cash_flows, args=(provider, start, end), daemon=True, name="cashflow").start()
    elif _scan["running"]:
        _scan_done.wait(timeout=20)
    return cached_cash_flows(start, end)


def scan_status():
    with _scan_lock:
        return dict(_scan)


def fx_costs(cf: pd.DataFrame, market_rate: pd.Series):
    """Each SGD->USD or USD->SGD conversion: moomoo's rate vs the market's daily rate that day."""
    if cf.empty:
        return []
    ex = cf[cf["cashflow_type"].astype(str).str.contains("Exchange", case=False)]
    out = []
    for day, g in ex.groupby("clearing_date"):
        remarks = " ".join(g["cashflow_remark"].astype(str))
        # SGD -> USD leg
        sgd_out = -g[(g["currency"] == "SGD") & (g["cashflow_amount"] < 0)]["cashflow_amount"].sum()
        usd_in = g[(g["currency"] == "USD") & (g["cashflow_amount"] > 0)]["cashflow_amount"].sum()
        if sgd_out > 0 and usd_in > 0:
            m = RATE_SGD_USD.search(remarks)
            their_rate = float(m.group(1)) if m else sgd_out / usd_in
            mid = float(market_rate.asof(pd.Timestamp(day))) if len(market_rate) else their_rate
            cost = sgd_out - usd_in * mid
            out.append({"date": str(day), "dir": "SGD->USD", "sgd": float(sgd_out), "usd": float(usd_in),
                        "rate": their_rate, "market_rate": mid, "cost_sgd": float(cost), "cost_pct": float(cost / sgd_out)})
        # USD -> SGD leg
        usd_out = -g[(g["currency"] == "USD") & (g["cashflow_amount"] < 0)]["cashflow_amount"].sum()
        sgd_in = g[(g["currency"] == "SGD") & (g["cashflow_amount"] > 0)]["cashflow_amount"].sum()
        if usd_out > 0 and sgd_in > 0:
            m = RATE_USD_SGD.search(remarks)
            their_rate = float(m.group(1)) if m else sgd_in / usd_out
            mid = float(market_rate.asof(pd.Timestamp(day))) if len(market_rate) else their_rate
            cost = usd_out * mid - sgd_in
            out.append({"date": str(day), "dir": "USD->SGD", "sgd": float(sgd_in), "usd": float(usd_out),
                        "rate": their_rate, "market_rate": mid, "cost_sgd": float(cost), "cost_pct": float(cost / (usd_out * mid))})
    return out


def deposits(cf: pd.DataFrame):
    """External SGD bank deposits only: excludes currency exchanges, SGX trade settlements (empty remark),
    dividends, interest, and money-market fund redemptions."""
    if cf.empty:
        return []
    remark = cf["cashflow_remark"].fillna("").astype(str).str.strip()
    t = cf["cashflow_type"].astype(str)
    is_dep = ((t == "Others") & (remark != "")) | t.str.contains("Deposit", case=False)
    not_other = ~t.str.contains("Exchange|Dividend|Fund|Interest|Redemption", case=False)
    d = cf[(cf["currency"] == "SGD") & (cf["cashflow_direction"].astype(str) == "IN") & is_dep & not_other]
    return [{"date": str(r["clearing_date"]), "sgd": float(r["cashflow_amount"])} for _, r in d.iterrows()]


def infer_unsettled_deposit(cf: pd.DataFrame, fees: pd.DataFrame, acct: dict | None, today: dt.date | None = None):
    """Double-entry check against live broker `sg_cash` for recent SGD deposits (e.g. PayNow) whose clearing
    statement has not yet posted to moomoo's `get_acc_cash_flow` ledger.

    Exact accounting identity for moomoo SG:
      live_sg_cash = sum(recorded_SGD_cash_flows) - sum(all_SGX_order_fees)
                     + (total_SGX_trade_net - settled_SGX_trade_net) + unsettled_SGD_deposit

    Because settled SGX trade settlements are empty-remark SGD 'Others' rows, comparing their total directly
    against all SGX orders handles multi-fill orders cleanly and drops to None the instant moomoo posts clearing.
    """
    if not acct or acct.get("sg_cash") is None or cf is None or cf.empty:
        return None
    today = today or dt.date.today()
    sgd_cf = cf[cf["currency"] == "SGD"] if "currency" in cf else pd.DataFrame()
    if sgd_cf.empty:
        return None
    net_recorded_sgd = float(sgd_cf["cashflow_amount"].sum())

    # Settled SGX trade notionals already inside recorded SGD cash flows (empty-remark 'Others' rows)
    rem = sgd_cf["cashflow_remark"].fillna("").astype(str).str.strip()
    typ = sgd_cf["cashflow_type"].astype(str).str.lower()
    settled_trade_net = float(sgd_cf[(typ == "others") & (rem == "")]["cashflow_amount"].sum())

    # All SGX orders (notional + exact broker fees) from order_fees()
    sg_orders = fees[fees["code"].astype(str).str.endswith(".SI")] if (fees is not None and not fees.empty) else pd.DataFrame()
    total_sg_fees = float(sg_orders["fee"].fillna(0).sum()) if not sg_orders.empty else 0.0
    total_trade_net = 0.0
    latest_unsettled_buy_date = None
    last_cf_date = str(sgd_cf["clearing_date"].max())
    if not sg_orders.empty:
        for _, r in sg_orders.iterrows():
            val = float(r["value"] or 0.0)
            is_buy = "BUY" in str(r["side"]).upper()
            total_trade_net += -val if is_buy else val
            td = pd.Timestamp(r["time"]).date()
            if is_buy and td.isoformat() > last_cf_date:
                if latest_unsettled_buy_date is None or td < latest_unsettled_buy_date:
                    latest_unsettled_buy_date = td

    unsettled_trade_net = total_trade_net - settled_trade_net
    expected_sg_cash = net_recorded_sgd - total_sg_fees + unsettled_trade_net
    residual = round(float(acct["sg_cash"]) - expected_sg_cash, 2)
    if residual < 50.0:
        return None
    dep_date = latest_unsettled_buy_date or today
    return {"date": dep_date.isoformat(), "sgd": residual, "unsettled": True}


def summarize(fees: pd.DataFrame, fx: list, deps: list, usdsgd: float, fx_series: pd.Series | None = None):
    """Monthly and total costs in SGD. Correctly handles both USD and SGX (.SI, SGD) order fees."""
    months = {}

    def m(key):
        return months.setdefault(key, {"month": key, "orders": 0, "traded_usd": 0.0, "traded_sgd": 0.0,
                                       "fee_usd": 0.0, "fee_sgd": 0.0, "platform_usd": 0.0, "tax_usd": 0.0, "other_usd": 0.0,
                                       "fx_cost_sgd": 0.0, "converted_sgd": 0.0, "deposited_sgd": 0.0, "small_orders": 0})

    for _, r in fees.iterrows():
        x = m(r["time"].strftime("%Y-%m"))
        x["orders"] += 1
        is_sg = str(r.get("code", "")).endswith(".SI")
        val = float(r["value"] or 0)
        fee = float(r["fee"] or 0)
        rate = float(fx_series.asof(pd.Timestamp(r["time"]).normalize())) if (fx_series is not None and len(fx_series)) else usdsgd
        if not (rate and rate == rate):
            rate = usdsgd
        if is_sg:
            x["traded_sgd"] += val
            x["fee_sgd"] += fee
            x["traded_usd"] += val / rate
            x["fee_usd"] += fee / rate
            for name, amt in (r["details"] or []):
                k = "platform_usd" if "Platform" in name else "tax_usd" if "Tax" in name else "other_usd"
                x[k] += float(amt) / rate
        else:
            x["traded_usd"] += val
            x["traded_sgd"] += val * rate
            x["fee_usd"] += fee
            x["fee_sgd"] += fee * rate
            for name, amt in (r["details"] or []):
                k = "platform_usd" if "Platform" in name else "tax_usd" if "Tax" in name else "other_usd"
                x[k] += float(amt)
        # Count small orders where order size was under US$99 (or S$130) AND fee drag exceeded 0.5%
        order_sgd = val if is_sg else val * rate
        fee_sgd_row = fee if is_sg else fee * rate
        if order_sgd > 0 and order_sgd < 99 * rate and fee_sgd_row / order_sgd >= 0.005:
            x["small_orders"] += 1
    for f in fx:
        x = m(f["date"][:7])
        x["fx_cost_sgd"] += f["cost_sgd"]
        x["converted_sgd"] += f["sgd"]
    for d in deps:
        m(d["date"][:7])["deposited_sgd"] += d["sgd"]
    rows = []
    for x in sorted(months.values(), key=lambda v: v["month"], reverse=True):
        x["total_sgd"] = x["fee_sgd"] + x["fx_cost_sgd"]
        base = x["deposited_sgd"] or x["traded_sgd"]
        x["pct_of_money"] = x["total_sgd"] / base if base else None
        x["fee_pct_traded"] = x["fee_sgd"] / x["traded_sgd"] if x["traded_sgd"] else None
        rows.append(x)
    tot = {k: sum(r[k] for r in rows) for k in ("orders", "traded_usd", "traded_sgd", "fee_usd", "fee_sgd", "platform_usd",
                                                "tax_usd", "other_usd", "fx_cost_sgd", "converted_sgd", "deposited_sgd",
                                                "total_sgd", "small_orders")}
    base = tot["deposited_sgd"] or tot["traded_sgd"]
    tot["pct_of_money"] = tot["total_sgd"] / base if base else None
    tot["fee_pct_traded"] = tot["fee_sgd"] / tot["traded_sgd"] if tot["traded_sgd"] else None
    tot["avg_fx_cost_pct"] = sum(f["cost_sgd"] for f in fx) / sum(f["sgd"] for f in fx) if fx else None
    return {"months": rows, "total": tot, "fx": sorted(fx, key=lambda f: f["date"], reverse=True)}
