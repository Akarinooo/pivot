"""Whole-US-market screen for switch candidates.
Stage 1: Yahoo screener (all US exchanges, liquid, >$2B) in the same sector.
Stage 2: price-signal check on the top movers.
Stage 3: insider / analyst / earnings checks on the survivors."""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import yfinance as yf

from core.analysis import position_signal
from core.providers import download
from core.research import analyst_actions, earnings, insider_activity

EXCHANGES = ["NMS", "NYQ", "NGM", "NCM", "ASE", "PCX", "BTS"]  # Nasdaq, NYSE, NYSE American/Arca, Cboe


def universe(sector, size=120):
    q = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("is-in", ["exchange", *EXCHANGES]),
        yf.EquityQuery("eq", ["sector", sector]),
        yf.EquityQuery("gt", ["intradaymarketcap", 2e9]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 500_000]),
        yf.EquityQuery("gt", ["intradayprice", 5]),
    ])
    r = yf.screen(q, size=min(size, 250), sortField="percentchange", sortAsc=False)
    # re-rank by 3-month-ish momentum proxy: 52w change is noisy, so take the widest pool and let stage 2 decide
    return pd.DataFrame([{"ticker": x["symbol"], "name": x.get("longName") or x.get("shortName"),
                          "mcap": x.get("marketCap"), "52w %": x.get("fiftyTwoWeekChangePercent")}
                         for x in r.get("quotes", [])])


def candidates(sector, exclude, n=5, pool=60):
    uni = universe(sector)
    if uni.empty:
        return pd.DataFrame()
    uni = uni[~uni["ticker"].isin(exclude)].sort_values("52w %", ascending=False).head(pool)
    tickers = list(uni["ticker"]) + ["SPY"]
    close = download(tickers, "1y")[0].ffill()

    rows = []
    for t in uni["ticker"]:
        if t not in close or close[t].dropna().shape[0] < 150:
            continue
        label, score, reasons = position_signal(close[t], close["SPY"])
        if label == "HOLD":
            rows.append({"ticker": t, "tech_score": score, "tech_reasons": reasons,
                         "3M %": close[t].iloc[-1] / close[t].iloc[-63] - 1})
    stage2 = pd.DataFrame(rows)
    if stage2.empty:
        return stage2
    stage2 = stage2.sort_values(["tech_score", "3M %"], ascending=False).head(n * 3)

    # fetch insider / analyst / earnings data for all survivors in parallel
    def enrich(t):
        _, ins = insider_activity(t)
        return t, ins, analyst_actions(t, days=60), earnings(t)["next_date"]
    with ThreadPoolExecutor(max_workers=8) as ex:
        extra = {t: (ins, aa, nxt) for t, ins, aa, nxt in ex.map(enrich, stage2["ticker"])}

    out = []
    for _, r in stage2.iterrows():
        t = r["ticker"]
        ins, aa, nxt = extra[t]
        ups = int((aa.get("Action", pd.Series(dtype=str)) == "up").sum()) if not aa.empty else 0
        downs = int((aa.get("Action", pd.Series(dtype=str)) == "down").sum()) if not aa.empty else 0
        nxt_date = nxt.date() if isinstance(nxt, dt.datetime) else nxt
        days_to_earn = (nxt_date - dt.date.today()).days if isinstance(nxt_date, dt.date) else None
        score, why = r["tech_score"], list(r["tech_reasons"])
        buys, sells = ins.get("buy", {}), ins.get("sell", {})
        if buys.get("count", 0):
            score += 2; why.append(f"Insiders bought {buys['count']}x (${buys['value']:,.0f}) in 90 days")
        if sells.get("value", 0) > 5 * max(buys.get("value", 0), 1) and sells.get("value", 0) > 5e6:
            score -= 1; why.append(f"Heavy insider selling ${sells['value']:,.0f} in 90 days")
        if ups or downs:
            why.append(f"Analysts 60d: {ups} upgrades / {downs} downgrades (shown for context; not scored, backtest found no value)")
        if days_to_earn is not None and 0 <= days_to_earn <= 7:
            score -= 2; why.append(f"Earnings in {days_to_earn} days (event risk)")
        out.append({"ticker": t, "name": uni.set_index("ticker").loc[t, "name"], "score": score,
                    "3M %": r["3M %"], "next earnings": nxt, "why": why})
    return pd.DataFrame(out).sort_values("score", ascending=False).head(n).reset_index(drop=True)
