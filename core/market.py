"""Broad-market calendar and headlines."""
import datetime as dt
import logging
import time

import pandas as pd
import yfinance as yf

from core.providers import _yf_lock
from core.research import finnhub, tone

log = logging.getLogger("pivot.market")

SGT = "Asia/Singapore"

# Fed's published FOMC schedule (second day = rate decision, 2:00 pm ET)
FOMC_2026_27 = ["2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16",
                "2026-10-28", "2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-16",
                "2027-07-28", "2027-09-22", "2027-11-03", "2027-12-15"]

KEY_EVENTS = ("CPI", "Core PCE", "PCE", "Nonfarm", "Non-Farm","Unemployment Rate", "GDP", "Retail Sales", "PPI",
              "ISM", "Jobless Claims", "U Mich", "Fed", "JOLTS", "Durable Goods", "Housing Starts")

# sub-components and regional Fed surveys that add noise
MINOR = ("Dallas|Richmond|Kansas|KC Fed|Cleveland|Philly|Philadelphia|NY Fed|Chicago Fed|Employment Idx|New Orders|"
         "Prices? Paid|Bus Act|Deflator|Sales Final|Cons Spending|Fed Balance|Budget")

BELLWETHERS =["NVDA", "MSFT", "AAPL", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "JPM", "ORCL", "CRM", "NFLX"]


def economic_calendar(days=21):
    start, end = dt.date.today(), dt.date.today() + dt.timedelta(days=days)
    rows, failed = [], []
    # Yahoo caps each response at 100 events worldwide, so query one day at a time
    for i in range(days + 1):
        day = start + dt.timedelta(days=i)
        if day.weekday() >= 5:
            continue
        cal = None
        for attempt in range(3):  # Yahoo occasionally fails one request; a missed day could hide CPI or jobs data
            try:
                with _yf_lock:
                    cal = yf.Calendars(start=day, end=day + dt.timedelta(days=1)).get_economic_events_calendar(limit=100)
                break
            except Exception:
                time.sleep(1 + attempt)
        if cal is None:
            failed.append(day)
            continue
        if cal is None or cal.empty:
            continue
        cal = cal[cal["Region"] == "US"].reset_index()
        cal = cal[cal["Event"].str.contains("|".join(KEY_EVENTS), case=False, regex=True)
                  & ~cal["Event"].str.contains(MINOR, case=False, regex=True)]
        for _, r in cal.iterrows():
            ts = pd.to_datetime(r["Event Time"], errors="coerce")
            if pd.isna(ts):
                continue
            ts = ts.tz_localize("UTC").tz_convert(SGT) if ts.tzinfo is None else ts.tz_convert(SGT)
            rows.append({"when": ts, "event": r["Event"],
                         "period": r["For"], "expected": r["Expected"], "last": r["Last"]})
    for d in FOMC_2026_27:
        ts = pd.Timestamp(f"{d} 14:00", tz="America/New_York")
        if start <= ts.date() <= end:
            rows.append({"when": ts.tz_convert(SGT), "event": "FOMC rate decision", "period": "",
                         "expected": None, "last": None})
    if len(failed) > 2:  # too many gaps: fail so a partial calendar is not cached as if complete
        raise RuntimeError(f"economic calendar unavailable for {len(failed)} days")
    if failed:
        log.warning("economic calendar missing days: %s", failed)
    df = pd.DataFrame(rows, columns=["when", "event", "period", "expected", "last"])
    return df.sort_values("when").reset_index(drop=True)


def upcoming_earnings(tickers, days=30):
    rows, today = [], dt.date.today()
    for t in dict.fromkeys(tickers):
        try:
            d = (yf.Ticker(t).calendar or {}).get("Earnings Date") or []
            if d and today <= d[0] <= today + dt.timedelta(days=days):
                rows.append({"date": d[0], "ticker": t})
        except Exception:
            pass
    return pd.DataFrame(rows, columns=["date", "ticker"]).sort_values("date").reset_index(drop=True)


def market_news(limit=15):
    rows = []
    try:
        for n in (finnhub("news", category="general") or [])[:limit]:
            rows.append({"date": dt.datetime.fromtimestamp(n["datetime"]).date(), "title": n["headline"],
                         "source": n["source"], "link": n["url"]})
    except Exception:
        pass
    if not rows:
        for sym in ("SPY", "^GSPC"):
            try:
                for n in yf.Ticker(sym).news or []:
                    c = n.get("content", n)
                    rows.append({"date": pd.to_datetime(c.get("pubDate")).date() if c.get("pubDate") else None,
                                 "title": c.get("title", ""), "source": (c.get("provider") or {}).get("displayName", "Yahoo"),
                                 "link": (c.get("canonicalUrl") or {}).get("url")})
            except Exception:
                pass
    df = pd.DataFrame(rows, columns=["date", "title", "source", "link"]).drop_duplicates("title")
    if not df.empty:
        df["tone"] = df["title"].map(tone)
    return df.head(limit)
