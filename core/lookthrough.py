"""What is inside the funds: look-through sectors, regions, top companies and overlap between funds.
Fund internals come from Yahoo's fund data (sector weights and the top ~10 holdings per fund)."""
import logging
import time

import yfinance as yf

from core import funds as fund_reg, research, store
from core.cache import cached

log = logging.getLogger("pivot.lookthrough")
DAY = 86400

SECTOR_NAMES = {
    "technology": "Technology", "communication_services": "Communication Services", "consumer_cyclical": "Consumer Cyclical",
    "consumer_defensive": "Consumer Defensive", "financial_services": "Financial Services", "healthcare": "Healthcare",
    "industrials": "Industrials", "energy": "Energy", "utilities": "Utilities", "realestate": "Real Estate",
    "basic_materials": "Basic Materials",
}
EXUS_FUNDS = fund_reg.EXUS_FUNDS
WORLD_FUNDS = fund_reg.WORLD_FUNDS
EXUS_WORDS = fund_reg.EXUS_WORDS
WORLD_SPLIT = fund_reg.WORLD_SPLIT
SAME_COMPANY = fund_reg.SAME_COMPANY


def info(ticker):
    """The few Yahoo `info` fields the insight modules need, cached for a week."""
    def fetch():
        i = yf.Ticker(ticker).info or {}
        if not i.get("quoteType"):
            raise RuntimeError(f"no Yahoo info for {ticker}")  # don't cache a failed lookup for a week
        keys = ("quoteType", "category", "shortName", "longName", "sector", "dividendYield", "yield",
                "trailingAnnualDividendYield", "beta", "beta3Year")
        return {k: i.get(k) for k in keys}
    try:
        return cached(f"info:{ticker}", 7 * DAY, fetch)
    except Exception as e:
        log.debug("info %s: %s", ticker, e)
        return {}


def is_fund(ticker):
    return fund_reg.known_bucket(ticker) is not None or info(ticker).get("quoteType") == "ETF"


_partial: dict[str, tuple[float, dict]] = {}  # funds whose sectors failed to load: retried every RETRY seconds
RETRY = 60
PAUSE = 1.0  # Yahoo turns away some parallel requests at startup with an empty answer; asking again a moment later works


def fund(ticker):
    """{sectors: {readable name: weight}, top: [{symbol, name, pct}]} or None for a non-fund. Only a complete answer is
    kept for the week; if Yahoo's sector lookup fails, the last good sectors are used and it is tried again soon."""
    def fetch():
        if not is_fund(ticker):
            return None
        for attempt in range(3):
            if attempt:
                time.sleep(PAUSE * attempt)
            fd = yf.Ticker(ticker).funds_data
            try:
                sw = fd.sector_weightings or {}
            except Exception:
                sw = {}
            if sw:
                break
        try:
            th = fd.top_holdings
            top = [{"symbol": str(s), "name": str(r["Name"]), "pct": float(r["Holding Percent"])} for s, r in th.iterrows()]
        except Exception:
            top = []
        secs = {SECTOR_NAMES.get(k, k.replace("_", " ").title()): float(v) for k, v in sw.items() if v}
        good = store.setting("fund_last_good", {})
        if not secs:
            old = good.get(ticker) or {"sectors": {}, "top": []}
            _partial[ticker] = (time.time(), {"sectors": old["sectors"], "top": top or old["top"]})
            raise RuntimeError(f"no Yahoo sector data for {ticker}")
        out = {"sectors": secs, "top": top or (good.get(ticker) or {}).get("top", [])}
        store.set_setting("fund_last_good", {**good, ticker: out})
        _partial.pop(ticker, None)
        return out
    held = _partial.get(ticker)
    if held and time.time() - held[0] < RETRY:
        return held[1]
    try:
        return cached(f"fundlt2:{ticker}", 7 * DAY, fetch)
    except Exception as e:
        log.warning("fund data %s: %s", ticker, e)
        return _partial[ticker][1] if ticker in _partial else store.setting("fund_last_good", {}).get(ticker)


def missing_sectors(positions):
    """Holdings whose sector is unknown right now, so a sector limit cannot be fully checked."""
    return [t for t in _weights(positions) if not ((fund(t) or {}).get("sectors") if is_fund(t) else stock_sector(t))]


def stock_sector(ticker):
    try:
        return cached(f"sector2:{ticker}", 7 * DAY, lambda: research.sector_of(ticker, strict=True))
    except Exception:
        return None


def _weights(positions):
    vals = {}
    for p in positions:
        if (p.get("value_sgd") or 0) > 0:
            vals[p["code"]] = vals.get(p["code"], 0.0) + float(p["value_sgd"])
    total = sum(vals.values())
    return {t: v / total for t, v in vals.items()} if total else {}


def sector_weights(positions):
    """Portfolio weight per sector: funds split by their own sector weights, stocks by their Yahoo sector.
    A fund without sector data counts as 'Other'."""
    out = {}
    for t, w in _weights(positions).items():
        f = fund(t) if is_fund(t) else None
        if f is not None:
            secs = f["sectors"]
            tot = sum(secs.values())
            if tot <= 0:
                out["Other"] = out.get("Other", 0.0) + w
                continue
            for s, x in secs.items():
                out[s] = out.get(s, 0.0) + w * x / tot
        else:
            s = stock_sector(t) or "Other"
            if s.startswith("ETF"):
                s = "Other"
            out[s] = out.get(s, 0.0) + w
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def region_of(ticker):
    """{'us': share, 'exus': share} for one holding, based on holdings/domicile (supports SGX UCITS ETFs like XUS.SI / XWR.SI)."""
    return fund_reg.region_of(ticker)


def regions(positions):
    out = {"us": 0.0, "exus": 0.0}
    for t, w in _weights(positions).items():
        r = region_of(t)
        out["us"] += w * r["us"]
        out["exus"] += w * r["exus"]
    return out


def top_companies(positions, n=15):
    """Combined exposure per company: held directly plus its share inside each fund (fund weight x holding %).
    Only each fund's top ~10 holdings are known, so smaller in-fund positions are missing."""
    w = _weights(positions)
    comp = {}

    def add(sym, name, amount, via=None, direct=0.0):
        sym = SAME_COMPANY.get(sym, sym)
        c = comp.setdefault(sym, {"ticker": sym, "name": name, "weight": 0.0, "direct": 0.0, "via": []})
        c["weight"] += amount
        c["direct"] += direct
        if name and (not c["name"] or c["name"] == sym):
            c["name"] = name
        if via:
            prev = next((v for v in c["via"] if v["fund"] == via), None)
            if prev:
                prev["weight"] += amount
            else:
                c["via"].append({"fund": via, "weight": amount})

    for t, x in w.items():
        f = fund(t) if is_fund(t) else None
        if f is not None:
            for h in f["top"]:
                add(h["symbol"], h["name"], x * h["pct"], via=t)
        else:
            i = info(t)
            add(t, i.get("shortName") or t, x, direct=x)
    rows = sorted(comp.values(), key=lambda c: -c["weight"])[:n]
    for c in rows:
        c["via"].sort(key=lambda v: -v["weight"])
    return rows


def overlap(a, b):
    """How much of fund b's top-holdings weight is also among fund a's top holdings (e.g. QQQ inside VOO).
    Also the classic overlap: the sum over shared names of the smaller of the two weights."""
    fa, fb = fund(a), fund(b)
    if not fa or not fb or not fb["top"]:
        return None
    pa = {}
    for h in fa["top"]:
        k = SAME_COMPANY.get(h["symbol"], h["symbol"])
        pa[k] = pa.get(k, 0.0) + h["pct"]
    pb = {}
    for h in fb["top"]:
        k = SAME_COMPANY.get(h["symbol"], h["symbol"])
        pb[k] = pb.get(k, 0.0) + h["pct"]
    shared = set(pa) & set(pb)
    b_top = sum(pb.values())
    return {"a": a, "b": b, "shared_pct": sum(pb[k] for k in shared) / b_top if b_top else 0.0,
            "shared_names": sorted(shared, key=lambda k: -pb[k]),
            "weight_overlap": sum(min(pa[k], pb[k]) for k in shared), "b_top_covers": b_top}


def tech_share(positions):
    s = sector_weights(positions)
    return {"technology": s.get("Technology", 0.0), "communication_services": s.get("Communication Services", 0.0)}


def summary(positions):
    """The /api/lookthrough payload, minus as_of."""
    w = _weights(positions)
    total = sum(float(p.get("value_sgd") or 0) for p in positions if (p.get("value_sgd") or 0) > 0)
    secs = sector_weights(positions)
    funds = [t for t in sorted(w, key=lambda t: -w[t]) if is_fund(t)]
    pairs = [overlap(funds[i], funds[j]) for i in range(len(funds)) for j in range(i + 1, len(funds))]
    no_data = [t for t in funds if not (fund(t) or {}).get("sectors")]
    world = [t for t in w if t in WORLD_FUNDS or (is_fund(t) and region_of(t) == WORLD_SPLIT)]
    notes = [
        "Fund sector weights and top holdings: Yahoo Finance fund data. Stock sectors: Yahoo company profile.",
        "Yahoo lists only each fund's top ~10 holdings, so company exposure inside funds is understated "
        "and fund overlap is measured on those top holdings only.",
        "Regions follow fund holdings where known (e.g., XUS.SI counts as 100% US and XWR.SI as ~70% US / 30% ex-US), else listing.",
        "Technology and Communication Services are shown separately (Alphabet and Meta are Communication Services).",
    ]
    if world:
        notes.append(f"{', '.join(world)}: Yahoo gives no country split, so 62% US / 38% rest of world is assumed.")
    if no_data:
        notes.append(f"No sector data for {', '.join(no_data)}: counted as Other.")
    return {
        "sectors": [{"sector": s, "weight": x, "sgd": x * total} for s, x in secs.items()],
        "regions": regions(positions),
        "top_companies": top_companies(positions),
        "overlap": [p for p in pairs if p],
        "tech_share": tech_share(positions),
        "notes": notes,
        "missing": missing_sectors(positions),
    }
