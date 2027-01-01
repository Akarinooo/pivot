"""Company facts with sources and dates: news, analyst actions, insider trades, earnings.
yfinance is the base source; Finnhub adds broader news coverage when a key is set."""
import datetime as dt
import threading

import pandas as pd
import requests
import yfinance as yf

from core.config import FINNHUB_API_KEY

_tones_lock = threading.Lock()

NEG = ("downgrade", "miss", "cut", "lawsuit", "probe", "investigation", "falls", "plunge", "slump",
       "weak", "warns", "layoff", "decline", "sell-off", "tumble", "lower guidance", "sinks")
POS = ("upgrade", "beat", "raise", "record", "surge", "soar", "jumps", "strong", "rally",
       "partnership", "buyback", "outperform", "tops", "higher guidance")


def tone(text):
    t = text.lower()
    n, p = sum(w in t for w in NEG), sum(w in t for w in POS)
    return "negative" if n > p else "positive" if p > n else "neutral"


def finnhub(path, **params):
    if not FINNHUB_API_KEY:
        return None
    r = requests.get(f"https://finnhub.io/api/v1/{path}", params={**params, "token": FINNHUB_API_KEY}, timeout=15)
    r.raise_for_status()
    return r.json()


def company_news(ticker, days=14):
    rows = []
    since = dt.date.today() - dt.timedelta(days=days)
    if not ticker.endswith(".SI"):
        try:
            for n in finnhub("company-news", symbol=ticker, **{"from": since.isoformat(), "to": dt.date.today().isoformat()}) or []:
                rows.append({"date": dt.datetime.fromtimestamp(n["datetime"]).date(), "title": n["headline"],
                             "source": n["source"], "link": n["url"]})
        except Exception:
            pass
    try:
        for n in yf.Ticker(ticker).news or []:
            c = n.get("content", n)
            date = pd.to_datetime(c.get("pubDate")).date() if c.get("pubDate") else None
            link = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
            rows.append({"date": date, "title": c.get("title", ""),
                         "source": (c.get("provider") or {}).get("displayName", "Yahoo"), "link": link})
    except Exception:
        pass
    df = pd.DataFrame(rows, columns=["date", "title", "source", "link"])
    if df.empty:
        return df
    df = df.dropna(subset=["date"]).drop_duplicates("title")
    df = df[df["date"] >= since].sort_values("date", ascending=False).head(15).reset_index(drop=True)
    df["tone"] = ai_tones(ticker, list(df["title"])) or list(df["title"].map(tone))
    return df


def ai_tones(ticker, titles):
    """Claude labels headlines (cached per headline so each is only paid for once); None falls back to keywords."""
    from core import ai, store
    if not ai.available() or not titles:
        return None
    with _tones_lock:
        known = dict(store.setting("tones", {}))
    todo = [t for t in titles if f"{ticker}|{t}" not in known]
    if todo:
        try:
            labels = ai.classify_headlines(ticker, todo)
        except Exception:
            labels = None
        if labels is None:
            return None
        with _tones_lock:
            fresh = dict(store.setting("tones", {}))
            fresh.update({f"{ticker}|{t}": l for t, l in zip(todo, labels)})
            store.set_setting("tones", dict(list(fresh.items())[-3000:]))
            known = fresh
    return [known[f"{ticker}|{t}"] for t in titles]


def analyst_actions(ticker, days=90):
    try:
        ud = yf.Ticker(ticker).upgrades_downgrades
        if ud is None or ud.empty:
            return pd.DataFrame()
        ud = ud.reset_index()
        gd = pd.to_datetime(ud["GradeDate"], errors="coerce")
        if getattr(gd.dt, "tz", None) is not None:
            gd = gd.dt.tz_localize(None)
        ud = ud[gd >= pd.Timestamp.now() - pd.Timedelta(days=days)]
        cols = [c for c in ["GradeDate", "Firm", "Action", "FromGrade", "ToGrade", "priorPriceTarget", "currentPriceTarget"] if c in ud]
        return ud[cols].reset_index(drop=True)
    except Exception:
        return pd.DataFrame()


def insider_activity(ticker, days=90):
    """Open-market buys/sells only (awards, gifts and option grants are excluded)."""
    try:
        it = yf.Ticker(ticker).insider_transactions
        # Yahoo omits columns for some tickers (e.g. no "Value" when no trade has a price)
        if it is None or it.empty or "Start Date" not in it:
            return pd.DataFrame(), {}
        it = it.copy()
        for col, default in (("Value", 0.0), ("Text", ""), ("Transaction", "")):
            if col not in it:
                it[col] = default
        sd = pd.to_datetime(it["Start Date"], errors="coerce")
        if getattr(sd.dt, "tz", None) is not None:
            sd = sd.dt.tz_localize(None)
        it = it[sd >= pd.Timestamp.now() - pd.Timedelta(days=days)].copy()
        text = (it["Text"].fillna("") + " " + it["Transaction"].fillna("")).str.lower()
        it["type"] = pd.Series("other", index=it.index).mask(text.str.contains("sale"), "sell").mask(text.str.contains("purchase"), "buy")
        it = it[it["type"] != "other"]
        if it.empty:
            return pd.DataFrame(), {}
        summary = {k: {"count": int((it["type"] == k).sum()), "value": float(it.loc[it["type"] == k, "Value"].fillna(0).sum())}
                   for k in ("buy", "sell")}
        cols = [c for c in ["Start Date", "Insider", "Position", "type", "Shares", "Value"] if c in it]
        return it[cols].reset_index(drop=True), summary
    except Exception:
        return pd.DataFrame(), {}


def earnings(ticker):
    t, out = yf.Ticker(ticker), {}
    try:
        d = (t.calendar or {}).get("Earnings Date") or []
        out["next_date"] = d[0] if d else None
    except Exception:
        out["next_date"] = None
    try:
        h = t.earnings_history
        out["history"] = h.tail(4) if h is not None and not h.empty else pd.DataFrame()
    except Exception:
        out["history"] = pd.DataFrame()
    return out


def sector_of(ticker, strict=False):
    try:
        info = yf.Ticker(ticker).info or {}
        if not info.get("quoteType"):
            raise RuntimeError(f"no Yahoo info for {ticker}")
    except Exception:
        if strict:
            raise
        return None
    if info.get("quoteType") == "ETF":  # funds have no sector; use their category
        return f"ETF: {info.get('category') or 'Index'}"
    if strict and not info.get("sector"):  # an incomplete answer must not be kept as "no sector"
        raise RuntimeError(f"no Yahoo sector for {ticker}")
    return info.get("sector")


def facts(ticker):
    from core.funds import is_fund
    if is_fund(ticker):  # ETFs have no analyst upgrades, insider filings, or earnings; skip guaranteed Yahoo 404s
        return {"news": company_news(ticker), "analysts": pd.DataFrame(),
                "insiders": pd.DataFrame(), "insider_summary": {}, "earnings": {"next_date": None, "history": pd.DataFrame()}}
    ins_rows, ins_sum = insider_activity(ticker)
    return {"news": company_news(ticker), "analysts": analyst_actions(ticker),
            "insiders": ins_rows, "insider_summary": ins_sum, "earnings": earnings(ticker)}
