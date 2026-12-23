"""Monthly deposit plan: the rules, the live plan for the user's portfolio, and a backtest of the rules.

Chosen strategy (backtested Oct 2016 to Oct 2026, see backtest()):
  Core (70%): VOO 70% / QQQ 30%. While AI/tech-linked holdings exceed the guard (50%), the QQQ part goes to VOO.
  Tilt (30%): 2/3 to the theme ETF with the best 3-month return, skipping AI-linked themes while above the guard;
              1/3 tops up the strongest HOLD-rated holding that is under its size cap, has no earnings within
              7 days, and is not AI-linked while above the guard. Anything that does not qualify goes to VOO.
  No order under the minimum (fees), never sells. Every rule only looks at data available on the deposit day.
Not financial advice: these are the user's own rules, applied mechanically.
"""
import datetime as dt

import numpy as np
import pandas as pd

from core.analysis import position_signal
from core.fees import order_fee_usd

DEFAULTS = {
    "deposit_sgd": 500.0, "deposit_day": 12, "core_pct": 0.70, "qqq_share": 0.30, "ai_guard": 0.50,
    "tilt_mode": "mom3m", "fee_usd": 0.99, "fee_pct": 0.01, "gst": 0.09, "fx_cost": 0.005, "min_order_sgd": 50.0, "max_weight": 0.25,
}
THEME_ETF = {"AI / Semis": "SMH", "Cloud Software": "IGV", "Cybersecurity": "CIBR", "Mega-cap Tech": "QQQ",
             "Financials": "XLF", "Energy": "XLE", "Healthcare": "XLV", "Defensives": "XLU"}
AI_LINKED = {"SMH", "SOXX", "IGV", "QQQ", "QQQM", "XLK", "NVDA", "AMD", "MU", "AVGO", "QCOM", "MSFT", "GOOGL", "GOOG",
             "META", "AMZN", "NOW", "CRM", "IREN", "SNOW", "ORCL", "TSM", "AAPL", "PLTR", "ARM", "INTC"}
INDEX_FUNDS = {"VOO", "QQQ", "SPY", "IVV", "VTI", "QQQM"}
PLAN_TICKERS = sorted(set(THEME_ETF.values()) | {"VOO", "SPY"})


def order_fee(usd, cfg):
    """moomoo SG fee (core.fees). No price here, so priced as fractional; the engine will pass price."""
    return order_fee_usd(usd, None, cfg)


def ai_share_of(values: dict):
    total = sum(values.values())
    return sum(v for t, v in values.items() if t in AI_LINKED) / total if total else 0.0


def theme_stats(close: pd.DataFrame, volume, day):
    c = close.loc[:day]
    out = {}
    for theme, etf in THEME_ETF.items():
        if etf not in c:
            continue
        s = c[etf].dropna()
        if len(s) < 64:
            continue
        st = {"etf": etf, "ret_3m": float(s.iloc[-1] / s.iloc[-64] - 1), "ret_1m": float(s.iloc[-1] / s.iloc[-22] - 1),
              "rs_1m": float((s.iloc[-1] / s.iloc[-22]) / (c["SPY"].iloc[-1] / c["SPY"].iloc[-22]) - 1)}
        if volume is not None and etf in volume:
            dv = (c[etf] * volume.loc[:day, etf]).dropna()
            st["flow"] = float(dv.iloc[-10:].mean() / dv.iloc[-60:].mean() - 1) if len(dv) >= 60 else None
        out[theme] = st
    return out


def decide(cfg, holdings_value: dict, close, volume, day, ai_share=None, earnings_soon=frozenset(), rng=None, labels=None):
    """Returns (lines [{ticker, sgd, role, why, facts}], context)."""
    budget = cfg["deposit_sgd"]
    total = sum(holdings_value.values())
    weights = {t: v / total for t, v in holdings_value.items()} if total else {}
    ai = ai_share_of(holdings_value) if ai_share is None else ai_share
    guard_on = ai > cfg["ai_guard"]
    lines = []

    def add(t, sgd, role, why, facts=None):
        lines.append({"ticker": t, "sgd": float(sgd), "role": role, "why": why, "facts": facts or {}})

    core = budget * cfg["core_pct"]
    if guard_on:
        add("VOO", core, "Core", f"S&P 500 index fund. The QQQ share also goes here because {ai:.0%} of your portfolio is "
                                 f"tied to AI/tech, above your {cfg['ai_guard']:.0%} limit.", {"ai_share": ai})
    else:
        add("VOO", core * (1 - cfg["qqq_share"]), "Core", "S&P 500 index fund, bought every month regardless of news.")
        add("QQQ", core * cfg["qqq_share"], "Core", "Nasdaq-100 index fund, bought every month regardless of news.")

    tilt = budget - core
    theme_amt, topup_amt = tilt * 2 / 3, tilt / 3
    stats = theme_stats(close, volume, day)
    allowed = {th: s for th, s in stats.items() if not (guard_on and s["etf"] in AI_LINKED)}
    mode = cfg["tilt_mode"]
    if mode == "voo" or not allowed:
        add("VOO", theme_amt, "Tilt", "No eligible theme, so this goes to the core index fund.")
    else:
        if mode == "random":
            theme = rng.choice(sorted(allowed))
            why = "Random theme (backtest control)."
        elif mode == "roundrobin":
            theme = sorted(allowed)[(day.year * 12 + day.month) % len(allowed)]
            why = "This month's turn in an even rotation across themes."
        else:  # mom3m: industry momentum, the rule that held up in the backtest
            ranked = sorted(allowed, key=lambda th: -allowed[th]["ret_3m"])
            theme = ranked[0]
            why = (f"{theme} has the best 3-month return of the eligible themes ({allowed[theme]['ret_3m']:+.1%}"
                   + (f"; next is {ranked[1]} at {allowed[ranked[1]]['ret_3m']:+.1%})." if len(ranked) > 1 else ")."))
            if guard_on:
                why += " AI-linked themes are skipped while you are above your AI limit."
        s = allowed[theme]
        add(s["etf"], theme_amt, "Tilt", why, {"theme": theme, **s, "you_hold": weights.get(s["etf"], 0.0)})

    tops = []
    for t, w in weights.items():
        if t in INDEX_FUNDS or t not in close or t.endswith(".SI") or w >= cfg["max_weight"] or t in earnings_soon:
            continue
        if guard_on and t in AI_LINKED:
            continue
        px = close[t].loc[:day].dropna()
        if len(px) < 210:
            continue
        label, score, reasons = position_signal(px, close["SPY"].loc[:day], "SPY")
        if labels and t in labels:  # live plan: use the portfolio's signal, which can be ADD
            label, reasons = labels[t]
        if label in ("ADD", "HOLD"):
            tops.append((label == "ADD", score, -w, t, reasons, label))
    if tops and mode != "voo":
        _, score, negw, t, reasons, label = max(tops)  # ADD first, then highest score, then smallest weight
        lead = "rated ADD (strong trend plus a fresh earnings beat)" if label == "ADD" else f"rated HOLD (score {score:+d})"
        add(t, topup_amt, "Top-up", f"{t} is {lead} and is {-negw:.0%} of your portfolio, under the "
                                    f"{cfg['max_weight']:.0%} cap.", {"reasons": reasons, "weight": -negw, "score": score, "label": label})
    else:
        add("VOO", topup_amt, "Top-up", "No holding qualifies (HOLD-rated, under the size cap, no earnings within 7 days"
                                        + (", not AI-linked" if guard_on else "") + "), so this goes to the core.")

    # merge same tickers, then fold sub-minimum orders into VOO so the flat fee does not eat them
    merged = {}
    for ln in lines:
        if ln["ticker"] in merged:
            merged[ln["ticker"]]["sgd"] += ln["sgd"]
            merged[ln["ticker"]]["why"] += " " + ln["why"]
        else:
            merged[ln["ticker"]] = dict(ln)
    for t in [t for t, m in merged.items() if m["sgd"] < cfg["min_order_sgd"] and t != "VOO"]:
        small = merged.pop(t)
        merged.setdefault("VOO", {"ticker": "VOO", "sgd": 0.0, "role": "Core", "why": "", "facts": {}})
        merged["VOO"]["sgd"] += small["sgd"]
        merged["VOO"]["why"] += f" Includes S${small['sgd']:.0f} meant for {t}, below the S${cfg['min_order_sgd']:.0f} minimum order."
    return list(merged.values()), {"ai_share": ai, "guard_on": guard_on, "themes": stats}


def next_deposit(day_of_month, today=None):
    today = today or dt.date.today()
    d = today.replace(day=min(day_of_month, 28))
    if d < today:
        d = (d.replace(day=1) + dt.timedelta(days=32)).replace(day=min(day_of_month, 28))
    return d


def build(cfg, positions, close, volume, usdsgd, prices, earnings_soon=frozenset()):
    """Live plan for this month, priced in SGD and USD with fee estimates."""
    values = {p["code"]: p["value_sgd"] for p in positions}
    day = close.index[-1]
    labels = {p["code"]: (p["signal"], p["reasons"]) for p in positions}
    lines, ctx = decide(cfg, values, close, volume, day, earnings_soon=earnings_soon, labels=labels)
    for ln in lines:
        gross = ln["sgd"] / usdsgd * (1 - cfg["fx_cost"])
        usd = gross - order_fee(gross, cfg)
        px = prices.get(ln["ticker"]) or float(close[ln["ticker"]].dropna().iloc[-1])
        ln.update({"usd": usd, "price": px, "shares": usd / px, "fee_sgd": ln["sgd"] - usd * usdsgd})
    return {"lines": lines, "ai_share": ctx["ai_share"], "guard_on": ctx["guard_on"], "usdsgd": usdsgd,
            "themes": [{"theme": k, **v} for k, v in sorted(ctx["themes"].items(), key=lambda kv: -kv[1]["ret_3m"])],
            "total_fees_sgd": sum(l["fee_sgd"] for l in lines), "next_deposit": next_deposit(cfg["deposit_day"]).isoformat()}


# ---------------- backtest ----------------

def backtest(close, volume, usdsgd, cfg, start, strategy="plan", seed=0, ai_share=None):
    """strategy: 'voo' (all VOO) | 'plan' (cfg rules). ai_share: force the guard input (e.g. 0.55 = guard always on)."""
    rng = np.random.default_rng(seed)
    dates = close.loc[start:].index
    s = pd.Series(dates, index=dates)
    months = [g[g.dt.day >= cfg["deposit_day"]].iloc[0] for _, g in s.groupby([dates.year, dates.month])
              if (g.dt.day >= cfg["deposit_day"]).any()]
    units, invested, fees, flows, nav_rows, picks = {}, 0.0, 0.0, [], [], []
    for day in months:
        fx = float(usdsgd.loc[:day].iloc[-1])
        value = {t: u * close[t].loc[:day].iloc[-1] * fx for t, u in units.items()}
        if strategy == "voo":
            orders = {"VOO": cfg["deposit_sgd"]}
        else:
            lines, _ = decide(cfg, value, close, volume, day, ai_share=ai_share, rng=rng)
            orders = {l["ticker"]: l["sgd"] for l in lines}
            picks.append({"date": day, **orders})
        for t, sgd in orders.items():
            gross = sgd / fx * (1 - cfg["fx_cost"])
            usd = gross - order_fee(gross, cfg)
            fees += sgd - usd * fx
            units[t] = units.get(t, 0) + usd / close[t].loc[:day].iloc[-1]
        invested += cfg["deposit_sgd"]
        flows.append((day, -cfg["deposit_sgd"]))
        nav_rows.append((day, sum(u * close[t].loc[:day].iloc[-1] * fx for t, u in units.items()), invested))
    fx = float(usdsgd.iloc[-1])
    final = sum(u * close[t].iloc[-1] * fx for t, u in units.items())
    flows.append((close.index[-1], final))
    nav = pd.DataFrame(nav_rows, columns=["date", "value", "invested"]).set_index("date")
    ratio = nav["value"] / nav["invested"]
    return {"final": final, "invested": invested, "xirr": xirr(flows), "fees": fees,
            "max_drawdown": float((ratio / ratio.cummax() - 1).min()), "picks": picks, "nav": nav}


def xirr(flows):
    t0 = flows[0][0]
    yrs = np.array([(d - t0).days / 365.25 for d, _ in flows])
    amt = np.array([a for _, a in flows])
    lo, hi = -0.99, 2.0
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if (amt / (1 + mid) ** yrs).sum() > 0 else (lo, mid)
    return mid


def backtest_summary(close, volume, usdsgd, cfg):
    """Chosen rules (guard forced on, as for the user's portfolio today) vs all-VOO, over several windows."""
    rows = []
    for label, years in (("10 years", 10), ("5 years", 5), ("3 years", 3)):
        st = close.index[-1] - pd.DateOffset(years=years)
        if st < close.index[0] + pd.Timedelta(days=120):
            continue
        p = backtest(close, volume, usdsgd, cfg, st, "plan", ai_share=0.55)
        v = backtest(close, volume, usdsgd, cfg, st, "voo")
        rows.append({"window": label, "plan_irr": p["xirr"], "voo_irr": v["xirr"], "plan_dd": p["max_drawdown"],
                     "voo_dd": v["max_drawdown"], "plan_final": p["final"], "voo_final": v["final"],
                     "invested": p["invested"], "plan_fees": p["fees"], "voo_fees": v["fees"]})
    return rows
