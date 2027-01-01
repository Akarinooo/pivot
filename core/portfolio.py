"""Portfolio snapshot with SGD conversion, signals and sizing.
With moomoo, values come from the broker (market value and account total) so totals always
match the moomoo app; Yahoo history is only used for charts and signals."""
import pandas as pd

from core import addsignal, policy
from core.analysis import position_signal
from core.sectors import BENCHMARK, SG_BENCHMARK, USDSGD
from core.sizing import suggest, volatility


def bench_for(code):
    return (SG_BENCHMARK, "STI") if code.endswith(".SI") else (BENCHMARK, "SPY")


def snapshot(provider):
    pos = provider.positions()
    close, _ = provider.history(sorted(set(pos["code"]) | {BENCHMARK, SG_BENCHMARK, USDSGD}), "2y")
    raw = close  # before forward-fill: SG/FX rows on US holidays would otherwise fake a 0% day
    close = close.ffill()
    has_hist = lambda c: c in close.columns and close[c].notna().any()
    # positions without Yahoo history stay in the portfolio (and its total); they just get no signal
    missing = [c for c in pos["code"] if not has_hist(c)]

    pos["last"] = pos["code"].map(lambda c: close[c].dropna().iloc[-1] if has_hist(c) else None)
    if "market_val" in pos:
        # Broker's live market_val already includes extended/overnight US prices and SGX marks: derive `last` from it
        # so qty * last * fx matches value_sgd and never regresses to yesterday's regular-hours close.
        broker_last = (pos["market_val"] / pos["qty"]).where(pos["qty"] > 0, None)
        pos["last"] = broker_last.fillna(pos["last"])
    else:
        try:
            live = provider.quotes(list(pos["code"]))
            pos["last"] = pos["code"].map(live).fillna(pos["last"])
        except Exception:
            pass

    usdsgd = float(close[USDSGD].dropna().iloc[-1])
    if "currency" in pos.columns:
        ccy_raw = pos["currency"].fillna("").astype(str).str.upper()
        is_sg = ccy_raw.eq("SGD") | ((ccy_raw == "") & pos["code"].str.endswith(".SI"))
    else:
        is_sg = pos["code"].str.endswith(".SI")
    fx = is_sg.map({True: 1.0, False: usdsgd})
    pos["ccy"] = is_sg.map({True: "SGD", False: "USD"})
    if "market_val" in pos:  # broker's own valuation: matches the moomoo app
        pos["value_sgd"] = pos["market_val"] * fx
    else:
        pos["value_sgd"] = pos["qty"] * pos["last"] * fx
    cost_sgd = pos["qty"] * pos["cost_price"] * fx
    pos["pl_sgd"] = pos["value_sgd"] - cost_sgd
    pos["pl_pct"] = (pos["value_sgd"] / cost_sgd - 1).where(cost_sgd > 0, None)
    pos["day_pct"] = pos["code"].map(
        lambda c: raw[c].dropna().iloc[-1] / raw[c].dropna().iloc[-2] - 1 if has_hist(c) and raw[c].dropna().shape[0] > 1 else 0.0)

    total = pos["value_sgd"].sum() or 1
    stock_cap = policy.get()["targets"]["stock_cap"]
    rows = []
    for _, r in pos.iterrows():
        c = r["code"]
        b, bname = bench_for(c)
        if has_hist(c) and b in close:
            label, score, reasons = position_signal(raw[c], close[b], bname)  # only days the stock traded
            if label == "HOLD":
                is_add, why = addsignal.check(c, raw[c], close[b])
                if is_add:
                    label, reasons = "ADD", why + reasons
            vol, spark = volatility(raw[c]), [round(float(x), 4) for x in raw[c].dropna().iloc[-60:]]
        else:
            label, score, reasons, vol, spark = "WATCH", 0, ["No price history available right now, so no signal"], None, []
        weight = r["value_sgd"] / total
        size = suggest(label, score, weight, vol, c, stock_cap)
        rows.append({**r.drop(labels=["market_val"], errors="ignore").to_dict(), "vs": bname, "signal": label, "score": score,
                     "reasons": reasons, "weight": weight, "vol": vol, **size, "sell_sgd": size["sell_pct"] * r["value_sgd"],
                     "spark": spark})

    account = provider.account() if hasattr(provider, "account") else None
    return {"positions": rows, "usdsgd": usdsgd, "missing": missing, "close": close, "traded": raw, "account": account}
