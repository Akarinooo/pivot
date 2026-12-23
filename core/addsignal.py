"""ADD: the level above HOLD. A stock in a strong trend that just beat earnings and hasn't run away yet.

Backtest (58 large US stocks, weekly, 2016-2026, next 60 trading days vs SPY):
  trend + earnings beat >= 5% in last 30 days  -> +3.85% avg, beat SPY 57% (all stocks: +2.36%, 52%)
  held in both halves (2016-20 +4.43%, 2021-26 +3.27%) but NOT statistically significant (t ~0.8).
  Analyst upgrades / target raises added nothing, so they are not a trigger.
"""
import datetime as dt

import pandas as pd
import yfinance as yf

from core.analysis import rsi
from core.cache import cached

MIN_SURPRISE = 5.0      # % EPS beat
FRESH_DAYS = 30
MAX_RUN = 0.15          # skip if already up this much since the report
EARNINGS_BLACKOUT = 7


def earnings_dates(ticker):
    def fetch():
        e = yf.Ticker(ticker).get_earnings_dates(limit=12)
        if e is None or e.empty:
            return pd.DataFrame(columns=["surprise"])
        e.index = e.index.tz_localize(None).normalize()
        return e.rename(columns={"Surprise(%)": "surprise"})[["surprise"]]
    return cached(f"edates:{ticker}", 12 * 3600, fetch)


def check(ticker, px: pd.Series, bench: pd.Series):
    """Returns (is_add, reasons). Only US stocks with history; ETFs and SG stocks never qualify."""
    from core.funds import is_fund
    if ticker.endswith(".SI") or is_fund(ticker):
        return False, []
    px = px.dropna()
    if len(px) < 210:
        return False, []
    b = bench.reindex(px.index).ffill()
    sma50, sma200 = px.rolling(50).mean().iloc[-1], px.rolling(200).mean().iloc[-1]
    rs126 = (px.iloc[-1] / px.iloc[-127]) / (b.iloc[-1] / b.iloc[-127]) - 1
    r = rsi(px).iloc[-1]
    if not (px.iloc[-1] > sma50 > sma200 and rs126 > 0.10 and r < 70):
        return False, []
    try:
        e = earnings_dates(ticker)
    except Exception:
        return False, []
    if e.empty:
        return False, []
    today = pd.Timestamp(dt.date.today())
    upcoming = e.index[(e.index > today) & (e.index <= today + pd.Timedelta(days=EARNINGS_BLACKOUT))]
    if len(upcoming):
        return False, []
    past = e[(e.index <= today) & (e.index >= today - pd.Timedelta(days=FRESH_DAYS)) & (e["surprise"] >= MIN_SURPRISE)]
    if past.empty:
        return False, []
    when = past.index.max()
    surp_val = past.loc[when, "surprise"]
    if isinstance(surp_val, pd.Series):
        surp_val = surp_val.iloc[0]
    surprise = float(surp_val)
    base_px = px.asof(when)
    if pd.isna(base_px) or base_px <= 0:
        return False, []
    run = px.iloc[-1] / base_px - 1
    if run >= MAX_RUN:
        return False, []
    return True, [f"Earnings beat estimates by {surprise:.0f}% on {when.strftime('%d %b')}",
                  f"Price {run:+.1%} since the report (rule skips runs of {MAX_RUN:.0%}+ to avoid chasing)",
                  f"Beating benchmark by {rs126:+.0%} over 6 months, RSI {r:.0f}"]
