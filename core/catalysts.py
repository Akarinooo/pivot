"""News catalysts, paper-tracked: once a day Claude reads new headlines for each holding and flags material
partnerships, contracts, product launches or regulatory wins. Each positive flag is logged with the price on that
day; after 60 trading days Pivot checks whether the stock beat SPY. Flags never change the deposit plan until the
track record shows they work.

Cost: one batched Claude request per day with only headlines not seen before (about US$0.01-0.05/day)."""
import datetime as dt
import json
import logging
import threading
import time

import pandas as pd

from core import ai, store

log = logging.getLogger("pivot.catalysts")
HORIZON_DAYS = 60          # trading days until a flag is judged
MAX_HEADLINES = 60         # per daily scan, to cap cost

SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "catalyst": {"type": "boolean"},
            "kind": {"type": "string", "enum": ["partnership", "contract", "product", "regulatory", "acquisition", "other", "none"]},
            "materiality": {"type": "string", "enum": ["high", "medium", "low"]},
            "direction": {"type": "string", "enum": ["positive", "negative", "neutral"]},
            "why": {"type": "string"},
        },
        "required": ["n", "catalyst", "kind", "materiality", "direction", "why"], "additionalProperties": False}}},
    "required": ["items"], "additionalProperties": False,
}

PROMPT = """For each numbered headline, decide whether it reports a concrete business catalyst for the named company:
a partnership, customer contract, product launch, regulatory approval or acquisition that could change future revenue.
Opinion pieces, price-move recaps, analyst commentary, "stocks to buy" lists and general market news are NOT catalysts.
materiality: high = likely to move revenue or earnings estimates noticeably; medium = real but modest; low = minor or vague.
Judge only from the headline text; if unclear, mark catalyst false. Keep "why" under 20 words.

"""


def classify(items):
    """items: [(ticker, title)] -> list of dicts aligned with items, or None on failure."""
    numbered = "\n".join(f"{i + 1}. [{t}] {title}" for i, (t, title) in enumerate(items))
    resp = ai._create(model=ai.CLAUDE_FAST_MODEL, max_tokens=4000,
                      output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                      messages=[{"role": "user", "content": PROMPT + numbered}])
    if resp.stop_reason == "refusal":
        return None
    out = json.loads("".join(b.text for b in resp.content if b.type == "text"))["items"]
    by_n = {o["n"]: o for o in out}
    return [by_n.get(i + 1) for i in range(len(items))]


def scan(tickers, get_news, get_prices):
    """Classify headlines not seen before; log positive material catalysts with today's price."""
    if not ai.available():
        return 0
    seen = set(store.setting("catalyst_seen", []))
    todo = []
    for t in tickers:
        try:
            news = get_news(t)
        except Exception:
            continue
        for _, n in news.iterrows():
            key = f"{t}|{n['title']}"
            if key not in seen:
                todo.append((t, n))
    todo = todo[:MAX_HEADLINES]
    if not todo:
        return 0
    labels = classify([(t, n["title"]) for t, n in todo])
    if labels is None:
        return 0
    prices = get_prices(sorted({t for t, _ in todo} | {"SPY"}))
    flags = store.setting("catalysts", [])
    added = 0
    for (t, n), lab in zip(todo, labels):
        seen.add(f"{t}|{n['title']}")
        if not lab or not lab["catalyst"] or lab["materiality"] == "low" or lab["direction"] != "positive":
            continue
        # one event reported by several outlets counts once: same ticker and kind within 5 days
        recent = [f for f in flags if f["ticker"] == t and f["kind"] == lab["kind"]
                  and abs((pd.Timestamp(f["flagged"]) - pd.Timestamp(dt.date.today())).days) <= 5]
        if recent:
            continue
        px, spy = prices.get(t), prices.get("SPY")
        if not px or not spy:
            continue
        flags.append({"ticker": t, "date": str(n["date"]), "flagged": dt.date.today().isoformat(), "title": n["title"],
                      "link": n.get("link"), "source": n.get("source"), "kind": lab["kind"], "materiality": lab["materiality"],
                      "why": lab["why"], "price": float(px), "spy": float(spy)})
        added += 1
    store.set_setting("catalysts", flags[-500:])
    store.set_setting("catalyst_seen", list(seen)[-5000:])
    store.set_setting("catalyst_last_scan", dt.date.today().isoformat())
    log.info("catalyst scan: %d headlines, %d new flags", len(todo), added)
    return added


def evaluate(close: pd.DataFrame):
    """Each flag's return vs SPY so far, and the verdict once HORIZON_DAYS trading days have passed."""
    rows = []
    for f in store.setting("catalysts", []):
        t = f["ticker"]
        if t not in close or "SPY" not in close:
            continue
        px, spy = close[t].dropna(), close["SPY"].dropna()
        since = px[px.index >= pd.Timestamp(f["flagged"])]
        days = max(0, len(since) - 1)  # flagged today, before the close: day 0, not -1
        end = min(days, HORIZON_DAYS)
        if days < 1 or not f.get("price") or not f.get("spy"):
            excess = None
        else:
            end_date = since.index[end]
            p_end = float(since.iloc[end])
            s_end = spy.asof(end_date)
            if pd.isna(s_end) or s_end <= 0:
                excess = None
            else:
                excess = (p_end / f["price"] - 1) - (float(s_end) / f["spy"] - 1)
        rows.append({**f, "trading_days": days, "matured": days >= HORIZON_DAYS, "excess": excess})
    done = [r for r in rows if r["matured"] and r["excess"] is not None]
    summary = {"flags": len(rows), "matured": len(done),
               "avg_excess": sum(r["excess"] for r in done) / len(done) if done else None,
               "hit_rate": sum(r["excess"] > 0 for r in done) / len(done) if done else None,
               "last_scan": store.setting("catalyst_last_scan")}
    return {"summary": summary, "flags": sorted(rows, key=lambda r: r["flagged"], reverse=True)}


def start(get_tickers, get_news, get_prices, every=3 * 3600):
    """Scan once per day (checked every few hours while Pivot is open)."""
    def loop():
        time.sleep(90)  # after warm-up
        while True:
            try:
                if store.setting("catalyst_last_scan") != dt.date.today().isoformat():
                    scan(get_tickers(), get_news, get_prices)
            except Exception as e:
                log.warning("catalyst scan failed: %s", e)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="catalysts").start()
