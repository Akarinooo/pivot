"""What did I really earn, and against what? Holdings are rebuilt day by day from moomoo fills, valued at Yahoo
closes in SGD. Time-weighted return measures the picks (ignores deposit timing); money-weighted return (XIRR) is
your personal result. Benchmarks get the same SGD amounts on the same days."""
import datetime as dt
import math

import pandas as pd
import yfinance as yf

from core.providers import _yf_lock

OPTION_RE = r"\d{6}[CP]\d+"  # e.g. STM260515C47000: options have no Yahoo prices
REINVEST_USD = 5.0  # US buys below this are dividend reinvestments: internal, not new money


def all_fills(provider, start, end):
    """Every fill since `start` (moomoo allows 360 days per query)."""
    chunks, s = [], pd.Timestamp(start)
    while s.date() <= end:
        e = min(s + pd.Timedelta(days=359), pd.Timestamp(end))
        chunks.append(provider.deals(s.date(), e.date()))
        s = e + pd.Timedelta(days=1)
    d = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame(columns=["code", "side", "qty", "price", "time"])
    return d.sort_values("time").reset_index(drop=True)


def raw_close(tickers, start):
    """Split-adjusted but not dividend-adjusted closes (what a share was actually worth that day)."""
    tickers = list(tickers)
    with _yf_lock:
        df = yf.download(tickers, start=str(start), auto_adjust=False, progress=False, threads=True)
    close = df["Close"] if "Close" in df else pd.DataFrame()
    if isinstance(close, pd.Series):
        close = close.to_frame(tickers[0])
    got = [t for t in tickers if t in close and close[t].notna().any()]
    if close.empty or len(got) < max(1, len(tickers) // 2):
        raise RuntimeError(f"Yahoo returned prices for only {len(got)}/{len(tickers)} tickers")
    return close


def xirr(flows):
    """Annual rate r where sum(amount / (1+r)^years) = 0. flows: [(date, amount)], money in negative."""
    flows = [(pd.Timestamp(d), float(a)) for d, a in flows if a]
    if len(flows) < 2 or not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    t0 = min(d for d, _ in flows)

    def npv(r):
        return sum(a / (1 + r) ** ((d - t0).days / 365.25) for d, a in flows)
    lo, hi = -0.99, 10.0
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def _day_index(index, when):
    """First trading day on or after `when`."""
    i = index.searchsorted(pd.Timestamp(when).normalize())
    return index[min(i, len(index) - 1)]


def _cash_dividends_sgd(cf, idx, fx, drip_days_by_ticker):
    """Daily net cash dividends (SGD) paid out to account cash and NOT already captured as DRIP fills."""
    if cf is None or cf.empty:
        return pd.Series(0.0, index=idx)
    from core.taxes import _kind, _ticker
    kind = cf["cashflow_type"].map(_kind)
    rows = cf[kind.notna()].assign(kind=kind[kind.notna()])
    if rows.empty:
        return pd.Series(0.0, index=idx)
    # Net dividend per (clearing_date, ticker) in SGD
    by_dt = {}
    for _, r in rows.iterrows():
        day = _day_index(idx, r["clearing_date"])
        t = _ticker(r.get("cashflow_remark"), r.get("currency"))
        amt = float(r["cashflow_amount"])
        rate = 1.0 if r.get("currency") == "SGD" else float(fx.asof(day))
        by_dt[(day, t)] = by_dt.get((day, t), 0.0) + amt * rate
    out = pd.Series(0.0, index=idx)
    for (day, t), net_sgd in by_dt.items():
        if net_sgd <= 0:
            continue
        # Skip if a <US$5 DRIP fill for this ticker occurred within 5 days (already counted inside share qty)
        drips = drip_days_by_ticker.get(t, ())
        if any(abs((day - d).days) <= 5 for d in drips):
            continue
        out.loc[day] += net_sgd
    return out


def rebuild(fills, close, fx, fees=None, cf=None):
    """Daily holdings value and external flows in SGD.
    fills: code, side, qty, price, time. close: raw closes (local currency). fx: SGD per USD.
    fees: time, code, fee (moomoo order fees). cf: moomoo cash flows (for non-DRIP cash dividends).
    Returns (value Series, flow Series, info dict)."""
    f = fills[~fills["code"].str.contains(OPTION_RE, regex=True)].copy()
    skipped_options = int(len(fills) - len(f))
    priced = [c for c in f["code"].unique() if c in close and close[c].notna().any()]
    unpriced = sorted(set(f["code"]) - set(priced))
    f = f[f["code"].isin(priced)]
    if f.empty:
        raise RuntimeError("No priced trades available to rebuild holdings")
    idx = close.index
    f["day"] = [_day_index(idx, t) for t in f["time"]]
    f["sign"] = f["side"].str.upper().str.contains("BUY").map({True: 1.0, False: -1.0})
    f["sg"] = f["code"].str.endswith(".SI")
    f["local"] = f["qty"] * f["price"]
    f["fx"] = [1.0 if sg else float(fx.asof(d)) for sg, d in zip(f["sg"], f["day"])]
    f["sgd"] = f["sign"] * f["local"] * f["fx"]
    f["reinvest"] = (f["sign"] > 0) & ~f["sg"] & (f["local"] < REINVEST_USD)

    qty = f.assign(dq=f["sign"] * f["qty"]).pivot_table(index="day", columns="code", values="dq", aggfunc="sum")
    qty = qty.reindex(idx).fillna(0.0).cumsum().clip(lower=0)
    qty = qty.loc[qty.index >= f["day"].min()]
    px = close[qty.columns].reindex(qty.index).ffill()
    fxs = fx.reindex(qty.index).ffill().bfill()
    value = sum(qty[c] * px[c].fillna(0.0) * (1.0 if c.endswith(".SI") else fxs) for c in qty.columns)
    flows = f[~f["reinvest"]].groupby("day")["sgd"].sum().reindex(qty.index).fillna(0.0)
    if fees is not None and len(fees):  # fees are charged in the order's currency: USD for US, SGD for SGX
        fe = fees.assign(day=[_day_index(idx, t) for t in fees["time"]])
        fe["sgd"] = [float(x or 0) * (1.0 if c.endswith(".SI") else float(fx.asof(d))) for x, c, d in zip(fe["fee"], fe["code"], fe["day"])]
        flows = flows.add(fe.groupby("day")["sgd"].sum().reindex(qty.index).fillna(0.0), fill_value=0.0)
    drip_days = f[f["reinvest"]].groupby("code")["day"].apply(list).to_dict()
    cash_divs = _cash_dividends_sgd(cf, qty.index, fxs, drip_days)
    # Non-DRIP cash dividends are returns distributed from equity holdings to cash (negative external flow)
    flows = flows.sub(cash_divs, fill_value=0.0)
    end_qty = qty.iloc[-1]
    return value, flows, {"skipped_options": skipped_options, "unpriced": unpriced, "end_qty": end_qty[end_qty > 1e-9].to_dict(),
                          "reinvest_buys": int(f["reinvest"].sum()), "cash_dividends_sgd": float(cash_divs.sum())}


def twr(value, flows):
    """Chain-linked daily time-weighted return using start-of-day flow convention for inflows (v / (prev + fl))
    so a large buy on a small existing balance cannot divide intraday move/fees by a tiny prior value."""
    growth, prev = 1.0, 0.0
    for v, fl in zip(value.values, flows.values):
        v, fl = float(v), float(fl)
        if fl >= 0:
            denom = prev + fl
            if denom > 1.0:
                growth *= max(0.0, v / denom)
        else:
            # Withdrawal / sell / cash dividend distribution: value + (-fl) received relative to start-of-day prev
            if prev > 1.0:
                growth *= max(0.0, (v - fl) / prev)
        prev = v
    return growth - 1


def benchmark(flows, prices, fx, weights):
    """Value of putting the same SGD flows into `weights` ({ticker: share}). Sells shrink every holding pro rata.
    prices: after-tax total-return index in each fund's native currency (USD or SGD for .SI)."""
    px = prices[list(weights)].reindex(flows.index).ffill().bfill()
    fxs = fx.reindex(flows.index).ffill().bfill()
    units = {t: 0.0 for t in weights}
    out = []
    for d, fl in flows.items():
        rate = float(fxs[d])
        val = sum(units[t] * px.at[d, t] * (1.0 if t.endswith(".SI") else rate) for t in weights)
        if fl > 0:
            for t, w in weights.items():
                p_sgd = px.at[d, t] * (1.0 if t.endswith(".SI") else rate)
                if p_sgd > 0:
                    units[t] += fl * w / p_sgd
        elif fl < 0 and val > 0:
            keep = max(0.0, 1 + fl / val)
            units = {t: u * keep for t, u in units.items()}
        out.append(sum(units[t] * px.at[d, t] * (1.0 if t.endswith(".SI") else rate) for t in weights))
    return pd.Series(out, index=flows.index)


def deposits_from(cf: pd.DataFrame):
    """SGD paid into / taken out of the account. moomoo marks these as 'Others' with a bank reference in the remark
    (e.g. PAYNOW...); trade settlements are 'Others' with an empty remark."""
    if cf.empty:
        return pd.Series(dtype=float)
    remark = cf["cashflow_remark"].fillna("").astype(str).str.strip()
    t = cf["cashflow_type"].astype(str)
    m = (cf["currency"] == "SGD") & ((t == "Others") & (remark != "") | t.str.contains("Deposit|Withdraw", case=False))
    d = cf[m]
    s = pd.Series(d["cashflow_amount"].astype(float).values, index=pd.to_datetime(d["clearing_date"].astype(str)))
    return s.groupby(level=0).sum().sort_index()


def annualise(r, days):
    if r is None or days <= 0:
        return None
    return (1 + r) ** (365.25 / days) - 1


def monthly(series: dict):
    df = pd.DataFrame(series)
    m = df.groupby(df.index.to_period("M")).tail(1)
    return [{"date": d.date().isoformat(), **{k: float(v) for k, v in r.items()}} for d, r in m.iterrows()]


def mwr_of(flows, end_value, end_day):
    return xirr([(d, -a) for d, a in flows.items() if a] + [(end_day, end_value)])


def summary(fills, fees, close, fx, bench, policy, deps=None, deps_complete=False, account_total=None, cf=None):
    """The /api/returns payload, minus as_of. bench: after-tax total-return index for VOO, VT and the policy funds."""
    value, flows, info = rebuild(fills, close, fx, fees, cf=cf)
    end_day = value.index[-1]
    days = (end_day - value.index[0]).days
    t = twr(value, flows)
    tg = policy["targets"]
    us, exus = policy["core_funds"]["us"], policy["core_funds"]["exus"]
    from core.funds import UCITS_SGX
    us_b = us if us in bench and bench[us].first_valid_index() <= value.index[0] + pd.Timedelta(days=14) else UCITS_SGX.get(us, {}).get("backtest_proxy", us)
    ex_b = exus if exus in bench and bench[exus].first_valid_index() <= value.index[0] + pd.Timedelta(days=14) else UCITS_SGX.get(exus, {}).get("backtest_proxy", exus)
    sleeve = tg["sleeve_cap"] or 0.0
    pol_w = {us_b: (1 - sleeve) * tg["us_share_of_core"] + sleeve, ex_b: (1 - sleeve) * (1 - tg["us_share_of_core"])}
    pol_w = {k: v for k, v in pol_w.items() if v > 0 and k in bench}
    if us_b == ex_b or not pol_w:
        pol_w = {us_b if us_b in bench else "VOO": 1.0}

    # When complete bank deposit history + moomoo account total are available, run benchmarks on the EXACT SAME
    # bank deposit stream so "Your return" and "Same deposits in VOO" are 100% apples-to-apples!
    use_deposits = bool(deps is not None and deps_complete and account_total and len(deps))
    if use_deposits:
        dflows = deps.groupby(level=0).sum()
        bench_idx = close.index[close.index >= min(value.index[0], dflows.index[0])]
        dep_series = pd.Series(0.0, index=bench_idx)
        for d, amt in dflows.items():
            dep_series.loc[_day_index(bench_idx, d)] += float(amt)
        bench_flows = dep_series
        mwr_you = mwr_of(dflows, account_total, end_day)
        mwr_basis = "deposits vs moomoo account total"
    else:
        bench_flows = flows
        mwr_you = mwr_of(flows, float(value.iloc[-1]), end_day)
        mwr_basis = "net buys vs holdings value"

    marks = {"voo": benchmark(bench_flows, bench, fx, {"VOO": 1.0}),
             "world": benchmark(bench_flows, bench, fx, {"VT": 1.0}),
             "policy": benchmark(bench_flows, bench, fx, pol_w)}
    mwr_h = mwr_of(flows, float(value.iloc[-1]), end_day)
    bench_invested = float(bench_flows.sum())
    notes = [
        "Holdings rebuilt from your moomoo fills (US and Singapore trades), valued at Yahoo closing prices and SGD=X.",
        "Your buys include actual moomoo fees; non-DRIP cash dividends from moomoo cash flows are credited to return.",
        "Benchmarks use total-return prices with dividends reinvested after 30% US withholding tax (15% for Irish UCITS), fee-free.",
        "Policy benchmark: " + " / ".join(f"{w:.0%} {k}" for k, w in pol_w.items())
        + (f" (core split by your policy, stock sleeve counted as {us})." if tg["sleeve_cap"] else " (your policy's core funds)."),
        f"US buys under US${REINVEST_USD:.0f} are treated as dividend reinvestments (their value counts as return).",
    ]
    if use_deposits:
        notes.append("Money-weighted return and benchmarks both use the exact same SGD bank deposit dates and amounts against your live moomoo account total.")
    else:
        notes.append("Money-weighted return uses your net buys as the money in, because the moomoo deposit history is not fully downloaded yet.")
    if info["skipped_options"]:
        notes.append(f"{info['skipped_options']} option fills left out of holdings rebuild (no Yahoo price history; reflected in account total).")
    if info["unpriced"]:
        notes.append(f"No Yahoo prices for {', '.join(info['unpriced'])}: left out.")
    if days < 365:
        notes.append("Less than a year of history: the yearly figure stretches a short period and can mislead.")

    display_value = float(account_total) if use_deposits else float(value.iloc[-1])
    display_deposited = float(dflows.sum()) if use_deposits else float(flows.sum())
    display_gain = display_value - display_deposited
    since_ts = min(value.index[0], dflows.index[0]) if use_deposits else value.index[0]
    series_dict = {"you": value, **{k: s.reindex(value.index).ffill() for k, s in marks.items()}}
    out = {
        "since": since_ts.date().isoformat(), "days": days, "twr": t, "twr_annual": annualise(t, days),
        "mwr": mwr_you, "mwr_basis": mwr_basis, "mwr_holdings": mwr_h,
        "invested_sgd": float(flows.sum()), "holdings_value_sgd": float(value.iloc[-1]),
        "value_sgd": display_value, "deposited_sgd": display_deposited, "gain_sgd": display_gain,
        "cash_dividends_sgd": info["cash_dividends_sgd"],
        "benchmarks": [{"name": n, "key": k, "value_sgd": float(s.iloc[-1]),
                        "mwr": mwr_of(bench_flows, float(s.iloc[-1]), end_day),
                        "gain_sgd": float(s.iloc[-1] - bench_invested)}
                       for k, n, s in (("voo", "All VOO", marks["voo"]), ("world", "World fund (VT)", marks["world"]),
                                       ("policy", "Your policy mix", marks["policy"]))],
        "series": monthly(series_dict), "end_qty": info["end_qty"],
    }
    if use_deposits:
        out["account_total_sgd"] = float(account_total)
    out["notes"] = notes
    return out
