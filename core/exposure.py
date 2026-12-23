"""How concentrated the portfolio really is: by sector, by theme, and how many independent bets."""
import numpy as np
import pandas as pd

from core import policy
from core.funds import is_fund
from core.sectors import THEMES

# themes that all ride the same AI capex cycle
AI_LINKED = {"AI / Semis", "Cloud Software", "Mega-cap Tech"}


def theme_of(ticker, sector):
    for theme, members in THEMES.items():
        if ticker in members:
            return theme
    if ticker.endswith(".SI"):
        return "Singapore"
    return sector or "Other"


def analyze(positions, sectors, close):
    if not positions:
        return {"by_sector": [], "by_theme": [], "ai_share": 0.0, "avg_corr": None,
                "effective_bets": None, "n_holdings": 0, "warnings": []}
    # Deduplicate by ticker (summing value_sgd if a ticker appears twice)
    vals = {}
    for p in positions:
        v = float(p.get("value_sgd") or 0)
        if v > 0:
            vals[p["code"]] = vals.get(p["code"], 0.0) + v
    total = sum(vals.values())
    if total <= 0:
        return {"by_sector": [], "by_theme": [], "ai_share": 0.0, "avg_corr": None,
                "effective_bets": None, "n_holdings": 0, "warnings": []}

    rows = [{"ticker": t, "w": v / total, "sector": sectors.get(t) or "Unknown",
             "theme": theme_of(t, sectors.get(t))} for t, v in vals.items()]
    df = pd.DataFrame(rows)
    by_sector = df.groupby("sector")["w"].sum().sort_values(ascending=False)
    by_theme = df.groupby("theme")["w"].sum().sort_values(ascending=False)
    from core.plan import AI_LINKED as AI_TICKERS
    ai_share = float(df[df["ticker"].isin(AI_TICKERS)]["w"].sum())

    # effective number of independent bets, using 90-day return correlations
    tickers = [t for t in df["ticker"] if t in close]
    avg_corr, eff_bets = None, None
    if len(tickers) >= 2:
        rets = close[tickers].pct_change().iloc[-90:].dropna(how="all")
        corr = rets.corr().fillna(0).values
        w = df.set_index("ticker").loc[tickers, "w"].values
        avg_corr = float((corr.sum() - len(tickers)) / max(len(tickers) * (len(tickers) - 1), 1))
        port_var = float(w @ corr @ w)
        eff_bets = float((w.sum() ** 2) / port_var) if port_var > 0 else None
    elif len(tickers) == 1:
        eff_bets = 1.0

    pol = policy.get()["targets"]
    stock_cap, sector_cap = pol["stock_cap"], pol["sector_cap"]
    warnings = []
    singles = df[~df["ticker"].map(is_fund)].sort_values("w", ascending=False)
    if not singles.empty and singles.iloc[0]["w"] > stock_cap:
        top = singles.iloc[0]
        warnings.append(f"{top['ticker']} alone is {top['w']:.0%} of the portfolio (policy limit {stock_cap:.0%})")
    if not by_sector.empty and by_sector.iloc[0] > sector_cap:
        warnings.append(f"{by_sector.index[0]} is {by_sector.iloc[0]:.0%} of the portfolio (policy limit {sector_cap:.0%})")
    if ai_share > 0.5:
        warnings.append(f"{ai_share:.0%} of direct holdings are tied to the AI / tech cycle")
    if avg_corr is not None and avg_corr > 0.5:
        warnings.append(f"Holdings move together (avg correlation {avg_corr:.2f})")

    return {
        "by_sector": [{"name": k, "w": float(v)} for k, v in by_sector.items()],
        "by_theme": [{"name": k, "w": float(v)} for k, v in by_theme.items()],
        "ai_share": ai_share, "avg_corr": avg_corr, "effective_bets": eff_bets,
        "n_holdings": len(df), "warnings": warnings,
    }
