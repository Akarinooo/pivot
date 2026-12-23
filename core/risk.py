"""How bad can it get? The worst historical drop of the current mix (today's weights held constant), from each
holding's own after-tax history where it is long enough, else a proxy."""
import pandas as pd

from core.funds import UCITS_SGX, is_fund, region_of
from core.lookthrough import info

TARGET_START = pd.Timestamp("2000-01-03")  # reach back to include the 2000-02 and 2008-09 falls
FUND_PROXY = {
    "VOO": ["SPY"], "IVV": ["SPY"], "SPLG": ["SPY"], "VTI": ["SPY"],
    "VXUS": ["VEU", "EFA"], "IXUS": ["VEU", "EFA"], "VEU": ["EFA"], "VEA": ["EFA"],
    "QQQM": ["QQQ"], "RSP": ["SPY"],
    **{k: v["risk_proxy"] for k, v in UCITS_SGX.items()},
}
# Composite proxy for global funds whose history starts after 2000 (VT launched 2008, URTH 2012, XWR.SI 2026)
WORLD_COMPOSITE = {"VT": (0.62, 0.38), "ACWI": (0.62, 0.38), "URTH": (0.70, 0.30), "XWR.SI": (0.70, 0.30)}
MARKET = {"us": "SPY", "sg": "^STI", "exus": "EFA"}
EPISODES = {"2000-02 dot-com": ("2000-01-01", "2003-03-31"), "2008-09 crisis": ("2007-10-01", "2009-03-31"),
            "2020 Covid": ("2020-02-01", "2020-04-30"), "2022 rate rise": ("2022-01-01", "2022-12-31")}


def tickers_needed(codes):
    out = set(codes) | set(MARKET.values())
    for c in codes:
        out |= set(FUND_PROXY.get(c, []))
    return sorted(out)


def _beta(ticker, own, market):
    """Yahoo beta (stocks) or 3-year beta (funds); else a regression on the stock's own daily returns."""
    i = info(ticker)
    b = i.get("beta") if i.get("beta") is not None else i.get("beta3Year")
    if b is not None and 0.1 <= float(b) <= 4.0:
        return float(b), "Yahoo"
    r = pd.concat([own.pct_change(), market.pct_change()], axis=1).dropna()
    if len(r) > 120 and r.iloc[:, 1].var() > 0:
        reg = float(r.cov().iloc[0, 1] / r.iloc[:, 1].var())
        return max(0.2, min(3.5, reg)), "regression"
    return 1.0, "assumed"


def daily_returns(weights, close):
    """weights: {ticker: share}. close: after-tax total-return closes (local currency) for holdings and proxies.
    Returns (portfolio daily returns, proxies used)."""
    close = close.ffill()
    rets, used = {}, {}
    for t, w in weights.items():
        own = close[t].dropna() if t in close else pd.Series(dtype=float)
        if len(own) and own.index[0] <= TARGET_START + pd.Timedelta(days=7):
            rets[t] = close[t].pct_change()
            continue
        if t in WORLD_COMPOSITE and "SPY" in close and "EFA" in close:
            us_w, ex_w = WORLD_COMPOSITE[t]
            r = us_w * close["SPY"].pct_change().fillna(0.0) + ex_w * close["EFA"].pct_change().fillna(0.0)
            if len(own):
                r = r.where(close.index < own.index[0], close[t].pct_change())
            rets[t] = r
            used[t] = {"proxy": f"{us_w:.0%} SPY + {ex_w:.0%} EFA",
                       "how": f"{us_w:.0%} SPY + {ex_w:.0%} EFA before {own.index[0].date() if len(own) else 'all dates'}"}
            continue
        sub = next((p for p in FUND_PROXY.get(t, []) if p in close and close[p].notna().any()), None)
        if sub:
            r = close[sub].pct_change()
            if len(own):  # own history where it exists, the proxy before that
                r = r.where(close.index < own.index[0], close[t].pct_change())
            rets[t] = r
            used[t] = {"proxy": sub, "how": f"{sub} before {own.index[0].date() if len(own) else 'all dates'}"}
            continue
        reg = region_of(t)
        mkt = MARKET["sg"] if (t.endswith(".SI") and reg["us"] < 0.5) else MARKET["us"]
        m = close[mkt]
        b, src = _beta(t, own, m)
        # Clip single-day beta-scaled moves so an unleveraged holding can never drop below -95% in one day
        r = (m.pct_change() * b).clip(lower=-0.95)
        if len(own):
            r = r.where(close.index < own.index[0], close[t].pct_change())
        rets[t] = r
        used[t] = {"proxy": mkt, "beta": round(b, 2), "beta_source": src,
                   "how": f"{mkt} x beta {b:.2f} before {own.index[0].date() if len(own) else 'all dates'}"}
    df = pd.DataFrame(rets)
    start = max(df[c].first_valid_index() for c in df)
    df = df.loc[df.index > start].fillna(0.0)
    tot = sum(weights.values())
    port = sum(df[t] * w / tot for t, w in weights.items()).clip(lower=-0.99)
    return port, used


def drawdown(port):
    idx = (1 + port).cumprod()
    peak = idx.cummax()
    dd = idx / peak - 1
    trough = dd.idxmin()
    peak_day = idx.loc[:trough].idxmax()
    rec = idx.loc[trough:]
    recovered = rec[rec >= idx[peak_day]]
    return float(dd.min()), peak_day, trough, (recovered.index[0] if len(recovered) else None)


def market_beta(port, market, days=1260):
    """How far this mix has moved for each 1% move in US stocks, over about the last 5 years."""
    r = pd.concat([port, market.ffill().pct_change()], axis=1).dropna().tail(days)
    if len(r) < 250 or not r.iloc[:, 1].var() > 0:
        return None
    return float(r.cov().iloc[0, 1] / r.iloc[:, 1].var())


def summary(positions, close):
    """The /api/risk payload, minus as_of. Weights by today's SGD values."""
    vals = {}
    for p in positions:
        if (p.get("value_sgd") or 0) > 0:
            vals[p["code"]] = vals.get(p["code"], 0.0) + float(p["value_sgd"])
    total = sum(vals.values())
    if total <= 0:
        return {"worst_drop_pct": 0.0, "worst_drop_sgd": 0.0, "peak": None, "trough": None, "recovered": None,
                "window": None, "value_sgd": 0.0, "weights": {}, "proxies": {}, "episodes": [],
                "crash_30_sgd": 0.0, "after_30_sgd": 0.0, "notes": ["No holdings to test yet."], "funds": []}
    weights = {t: v / total for t, v in vals.items()}
    port, used = daily_returns(weights, close)
    worst, peak, trough, rec = drawdown(port)
    episodes = []
    for name, (a, b) in EPISODES.items():
        part = port.loc[a:b]
        if len(part) and part.index[0] <= pd.Timestamp(a) + pd.Timedelta(days=10):
            episodes.append({"name": name, "drop_pct": drawdown(part)[0]})
    beta = market_beta(port, close["SPY"])
    fall = -min(0.95, 0.30 * beta) if beta and beta > 0 else -0.30
    beta_proxied = [t for t, u in used.items() if "beta" in u]
    notes = [
        "Prices: Yahoo Finance total-return history, dividends reinvested after US withholding (15% for Irish UCITS, 0% for SGX).",
        "Today's weights are held constant through history (rebalanced daily). Each holding in its own currency: "
        "SGD/USD moves are not included.",
        "Holdings with history from 2000 use their own prices. Funds with shorter history use a matching index proxy "
        "(e.g. SPY for VOO/XUS.SI, SPY+EFA for VT/XWR.SI); newer stocks use market x beta before listing.",
        "The 30% market fall uses this mix's average move against SPY over about 5 years; a real crash can be worse.",
        f"Worst drop in S$ applies the percentage to today's holdings value (S${total:,.0f}).",
    ]
    if beta_proxied:
        notes.append(f"Beta-scaled proxies ({', '.join(beta_proxied)}) are rough: a single stock can fall much further "
                     "than the market times its beta, and a high beta from a short history can also overstate the drop.")
    return {"worst_drop_pct": worst, "worst_drop_sgd": worst * total, "peak": peak.date().isoformat(),
            "trough": trough.date().isoformat(), "recovered": rec.date().isoformat() if rec is not None else None,
            "window": {"start": port.index[0].date().isoformat(), "end": port.index[-1].date().isoformat()},
            "value_sgd": total, "weights": weights, "proxies": used, "episodes": episodes,
            "market_beta": beta, "crash_30_pct": fall, "crash_30_sgd": fall * total, "after_30_sgd": (1 + fall) * total,
            "notes": notes, "funds": [t for t in weights if is_fund(t)]}
