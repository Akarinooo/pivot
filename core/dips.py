"""Dip buys with extra savings (outside the monthly deposit).

Rule: stock is 25%+ below its 52-week high AND still above its 200-day average. The first study (78 hand-picked
large stocks) looked strong; the broader point-in-time test that replaced it (core/slice_evidence.json,
research/dip_slice) found the typical buy lags VOO and a few big winners carry the average.
The rule is judged on finished US daily closes only. A call, once made, stays open for FOLLOW_WINDOW_DAYS after the last
close that met the rule: 80% of past calls flicker within 7 trading days, with no detectable difference in results
(research/dip_slice/hold_open.py).
Fires about twice a year across ~13 stocks. Capped by the policy's single-stock, sleeve (when dips count in the sleeve)
and look-through sector limits. Not financial advice: the user's own rule, applied mechanically.
"""
import datetime as dt
import re
import threading
import uuid
from zoneinfo import ZoneInfo

import pandas as pd

from core import evidence, store
from core.funds import bucket_of, canonical_company, is_fund

DEFAULTS = {"trigger": -0.25, "tiers": [[-0.45, 500.0], [-0.35, 350.0], [-0.25, 200.0]], "monthly_cap": 500.0,
            "cooldown_days": 182}
FOLLOW_WINDOW_DAYS = 10  # calendar days a call stays open after the last close that met the rule
PASS_QUIET_DAYS = 30  # after "Not buying", how long before the same stock can be called again
LOCK = threading.RLock()  # alerts, Today and Plan all update the call log
GRADE = "C"  # on trial: promising but shrinking edge, single-stock risk (core.grades)


def cfg():
    return {**DEFAULTS, **store.setting("dip_cfg", {})}


def completed(close, now=None, anchor="SPY"):
    """Finished US trading days only. Drops days the US was shut (a shared price table also holds SGX and currency days,
    and forward-filling those skews the 200-day average) and today's bar until 16:15 New York, when it is final."""
    ny = ZoneInfo("America/New_York")
    now = now.astimezone(ny) if now else dt.datetime.now(ny)
    last = now.date() if now.time() >= dt.time(16, 15) else now.date() - dt.timedelta(days=1)
    if anchor in close:
        close = close[close[anchor].notna()]
    return close[close.index.date <= last]


def amount_for(dd, c):
    for depth, sgd in c["tiers"]:  # deepest tier first
        if dd <= depth:
            return float(sgd)
    return 0.0


def log():
    return store.setting("dip_log", [])


def _norm(name):
    return re.sub(r"[^a-z]", "", (name or "").lower())


def _room(cap, now, total):
    """S$ that can be added before `now` (S$) reaches `cap` of a portfolio that grows by the same amount."""
    if not total or cap >= 1.0:
        return float("inf")
    return max(0.0, (cap * total - now) / (1 - cap))


def limit_caps(t, values, pol, sector, sector_w, unknown=None):
    """[(S$ room, reason)] for each policy limit that applies to buying stock t.
    unknown: holdings with no sector data, which would make a sector look emptier than it is."""
    lim = pol["targets"]
    total = sum(values.values())
    v = values.get(t, 0.0)
    out = [(_room(lim["stock_cap"], v, total),
            f"{t} is {v / total if total else 0:.1%} of your portfolio vs your {lim['stock_cap']:.0%} single-stock limit")]
    if pol["dips"]["in_sleeve"] and lim["sleeve_cap"] is not None:  # no sleeve: nothing to count against
        sleeve = sum(x for k, x in values.items() if bucket_of(k) == "sleeve")
        out.append((_room(lim["sleeve_cap"], sleeve, total),
                    f"Stocks are {sleeve / total if total else 0:.0%} of your portfolio vs your {lim['sleeve_cap']:.0%} sleeve limit"))
    if unknown and lim["sector_cap"] < 1.0:
        out.append((0.0, f"No sector data for {', '.join(unknown)} right now, so your {lim['sector_cap']:.0%} sector limit can't be checked"))
    w = next((x for k, x in (sector_w or {}).items() if sector and _norm(k) == _norm(sector)), None)
    if w is not None:
        out.append((_room(lim["sector_cap"], w * total, total),
                    f"{sector} is {w:.0%} of your portfolio counting inside your funds, vs your {lim['sector_cap']:.0%} sector limit"))
    return out


def last_buys():
    """{canonical_ticker: date of the latest dip buy}, from extra savings or confirmed/pending dip-slice plans."""
    last = {}
    for e in log():
        k = canonical_company(e["ticker"])
        last[k] = max(last.get(k, ""), e["date"])
    for e in store.setting("plan_log", []):  # dip-slice buys share the cooldown once filled (or while open <= 10d)
        st = (e.get("output") or {}).get("slice") or {}
        if st.get("skipped") and not st.get("filled"):
            continue
        saved_date = dt.date.fromtimestamp(e["saved"]).isoformat() if e.get("saved") else (e["month"] + "-01")
        for ln in e["lines"]:
            if ln.get("role") == "Dip slice":
                # Only apply cooldown if confirmed filled, or still within the fill window (not already abandoned)
                if st.get("filled") or (dt.date.today() - dt.date.fromisoformat(saved_date)).days <= FOLLOW_WINDOW_DAYS:
                    k = canonical_company(ln["ticker"])
                    last[k] = max(last.get(k, ""), saved_date)
    return last


def in_cooldown(t, today=None):
    lb = last_buys().get(canonical_company(t))
    return bool(lb and ((today or dt.date.today()) - dt.date.fromisoformat(lb)).days < cfg()["cooldown_days"])


def scan(close):
    """The dip rule over a wide list (the slice's S&P 500 + Nasdaq-100 scan): qualifying stocks, deepest first."""
    out = []
    trig = cfg()["trigger"]
    for t in close.columns:
        p = close[t].dropna()
        if len(p) < 210:
            continue
        hi = float(p.iloc[-252:].max()); last = float(p.iloc[-1]); sma = float(p.iloc[-200:].mean())
        dd = last / hi - 1
        if dd <= trig and last > sma:
            out.append({"ticker": t, "drawdown": dd, "price": last, "high_52w": hi, "sma200": sma})
    return sorted(out, key=lambda r: r["drawdown"])


def radar(stocks, close, values, earnings, held, pol, sectors=None, sector_w=None, today=None, unknown=None):
    """stocks: tickers to check. values: {ticker: SGD value} of current holdings. pol: the written policy.
    sectors: {ticker: sector}; sector_w: {sector: look-through weight of the whole portfolio}.
    Returns one row per stock with the rule check and an amount capped by the policy limits."""
    c = cfg()
    sectors = sectors or {}
    today = today or dt.date.today()
    month = today.strftime("%Y-%m")
    used = sum(e["sgd"] for e in log() if e["date"][:7] == month and not e.get("own"))
    budget_left = max(0.0, c["monthly_cap"] - used)
    last_buy = last_buys()
    rows = []
    called, passed = open_calls(today), passed_recently(today)
    for t in stocks:
        if t not in close or close[t].dropna().shape[0] < 210:
            continue
        p = close[t].dropna()
        hi = p.iloc[-252:].max()
        dd = float(p.iloc[-1] / hi - 1)
        sma200 = float(p.rolling(200).mean().iloc[-1])
        above = bool(p.iloc[-1] > sma200)
        met = dd <= c["trigger"] and above
        call = called.get(t)
        qualifies = (met or bool(call)) and t not in passed
        why, amt, blocked, cooling, room_lim = [], 0.0, None, False, None
        if not above:
            why.append(f"Below its 200-day average ({p.iloc[-1]:.2f} vs {sma200:.2f}): the long-term trend has broken, so the rule skips it")
        if dd > c["trigger"]:
            why.append(f"{dd:.0%} from its 52-week high; the rule needs {c['trigger']:.0%} or deeper")
        if met:
            why.append(f"{abs(dd):.0%} below its 52-week high and above its 200-day average")
        if qualifies:
            # an open call keeps the size it was made at; today's limits below can still only lower it
            amt = float(call.get("base_sgd") or amount_for(call["drawdown"], c)) if call else amount_for(dd, c)
            lb = last_buy.get(canonical_company(t))
            if lb and (today - dt.date.fromisoformat(lb)).days < c["cooldown_days"]:
                blocked, amt, cooling = f"Already dip-bought on {lb}; one buy per {c['cooldown_days'] // 30} months", 0.0, True
            max_stocks = pol["targets"].get("max_stocks")
            held_stock_count = sum(1 for k, v in values.items() if not is_fund(k) and v > 0)
            if max_stocks is not None and t not in held and held_stock_count >= max_stocks:
                why.append(f"At your {max_stocks}-stock limit ({held_stock_count} held): sell one existing stock first before adding {t}")
            lim_caps = limit_caps(t, values, pol, sectors.get(t), sector_w, unknown)
            room_lim = min(r for r, _ in lim_caps)
            caps = [(budget_left, f"S${budget_left:.0f} left in this month's dip budget")] + lim_caps
            room, reason = min(caps, key=lambda x: x[0])
            if amt and room < amt:
                blocked = blocked or (f"Reduced to S${room:.0f}: {reason}" if room >= 50 else f"Blocked: {reason}")
                amt = room if room >= 50 else 0.0
        rows.append({"ticker": t, "held": t in held, "price": float(p.iloc[-1]), "high_52w": float(hi), "drawdown": dd,
                     "sma200": sma200, "above_200d": above, "qualifies": qualifies, "rule_met": met,
                     "as_of": p.index[-1].date().isoformat(), "base_sgd": amount_for(dd, c), "call": call,
                     "passed": passed.get(t), "suggested_sgd": round(amt, 0),
                     "blocked": blocked, "why": why, "next_earnings": earnings.get(t), "sector": sectors.get(t),
                     "cooldown": cooling, "limit_room": room_lim, "grade": GRADE, "near": (not met) and above and dd <= c["trigger"] + 0.05})
    rows.sort(key=lambda r: (not r["qualifies"], not r["near"], r["drawdown"]))
    lim = pol["targets"]
    return {"rows": rows, "budget_left": budget_left, "used_this_month": used, "cfg": c, "stats": evidence.dip_stats(), "grade": GRADE,
            "limits": {"stock_cap": lim["stock_cap"], "sleeve_cap": lim["sleeve_cap"], "sector_cap": lim["sector_cap"],
                       "in_sleeve": pol["dips"]["in_sleeve"] and lim["sleeve_cap"] is not None}}


def record(ticker, sgd, price, voo_price, usdsgd):
    entries = log()
    today = dt.date.today()
    # Avoid duplicate log entry if auto-reconciliation already logged this buy within the last 5 days
    for e in reversed(entries):
        if e["ticker"] == ticker and not e.get("own") and abs((today - dt.date.fromisoformat(e["date"])).days) <= 5:
            e.update(sgd=float(sgd), price=float(price), voo_price=float(voo_price), usdsgd=float(usdsgd))
            store.set_setting("dip_log", entries[-200:])
            return
    entries.append({"ticker": ticker, "date": today.isoformat(), "sgd": float(sgd), "price": float(price),
                    "voo_price": float(voo_price), "usdsgd": float(usdsgd)})
    store.set_setting("dip_log", entries[-200:])


def record_own(ticker, sgd, date, price, voo_price, usdsgd, note=""):
    """A dip buy the user chose by their own strategy (not a rule call). It shares the 6-month cooldown and is
    tracked against VOO, but does not use up the rule's monthly budget."""
    entries = log()
    entries.append({"id": uuid.uuid4().hex[:10], "ticker": ticker, "date": date, "sgd": float(sgd), "price": float(price),
                    "voo_price": float(voo_price), "usdsgd": float(usdsgd), "own": True, "note": (note or "").strip()[:300]})
    entries.sort(key=lambda e: e["date"])
    store.set_setting("dip_log", entries[-200:])


def remove_own(entry_id):
    entries = log()
    keep = [e for e in entries if not (e.get("own") and e.get("id") == entry_id)]
    if len(keep) == len(entries):
        return False
    store.set_setting("dip_log", keep)
    return True


def track(prices, fx_now):
    """Each logged dip buy: value now vs the same money in VOO on the same day."""
    out = []
    for e in log():
        px, voo = prices.get(e["ticker"]), prices.get("VOO")
        if not px or not voo:
            continue
        fxr = fx_now / e["usdsgd"] if not e["ticker"].endswith(".SI") else 1.0
        now = e["sgd"] * px / e["price"] * fxr
        alt = e["sgd"] * voo / e["voo_price"] * (fx_now / e["usdsgd"])
        days = (dt.date.today() - dt.date.fromisoformat(e["date"])).days
        out.append({**e, "value_now": now, "voo_alt": alt, "vs_voo": now / alt - 1, "days": days, "judged": days >= 365})
    return out


# ---------- did the user follow the suggestion? ----------
MIN_EXTRA_USD = 20.0


def suggestions():
    return store.setting("dip_suggestions", [])


def open_until(s):
    """Last day a call can still be acted on."""
    return dt.date.fromisoformat(max(s["date"], s.get("last_met") or "")) + dt.timedelta(days=FOLLOW_WINDOW_DAYS)


def open_calls(today=None):
    """{ticker: call} still waiting for a decision."""
    today = today or dt.date.today()
    return {s["ticker"]: {**s, "until": open_until(s).isoformat()} for s in suggestions()
            if s["status"] == "pending" and today <= open_until(s)}


def passed_recently(today=None):
    """{ticker: date} the user said "Not buying" to, in the last PASS_QUIET_DAYS."""
    today = today or dt.date.today()
    out = {}
    for s in suggestions():
        day = s.get("passed_on") or s["date"]
        if s.get("by_choice") and s["status"] == "skipped" and (today - dt.date.fromisoformat(day)).days < PASS_QUIET_DAYS:
            out[s["ticker"]] = day
    return out


def note_suggestions(rows, prices_voo, usdsgd, today=None):
    """Log each new call once, and keep an open one going while finished closes still meet the rule."""
    today = today or dt.date.today()
    sug = suggestions()
    changed = False
    for r in rows:
        if not (r["qualifies"] and r["rule_met"]):
            continue
        live = next((s for s in reversed(sug) if s["ticker"] == r["ticker"] and s["status"] == "pending"
                     and today <= open_until(s)), None)
        if live:
            if r["as_of"] > (live.get("last_met") or ""):
                live["last_met"] = r["as_of"]
                changed = True
            continue
        if r["suggested_sgd"] <= 0:
            continue
        sug.append({"ticker": r["ticker"], "date": today.isoformat(), "last_met": r["as_of"], "sgd": r["suggested_sgd"],
                    "base_sgd": r["base_sgd"], "price": r["price"],
                    "drawdown": r["drawdown"], "voo_price": prices_voo, "usdsgd": usdsgd, "status": "pending"})
        changed = True
    if changed:
        store.set_setting("dip_suggestions", sug[-200:])


def reconcile(deals, planned_by_month, usdsgd_on, voo_on, today=None):
    """Match pending suggestions to real moomoo fills. deals: DataFrame(code, side, qty, price, time).
    planned_by_month: {"YYYY-MM": {ticker: sgd}} so the regular monthly buy is not mistaken for a dip buy."""
    today = today or dt.date.today()
    sug = suggestions()
    entries = log()
    changed = False
    for s in sug:
        if s["status"] != "pending":
            continue
        d0 = pd.Timestamp(s["date"])
        d1 = pd.Timestamp(open_until(s))
        fills = deals[(deals["code"] == s["ticker"]) & deals["side"].str.upper().str.contains("BUY")
                      & (deals["time"] >= d0) & (deals["time"] <= d1 + pd.Timedelta(days=1))] if not deals.empty else deals
        usd = float((fills["qty"] * fills["price"]).sum()) if len(fills) else 0.0
        fill_day = fills["time"].min().normalize() if len(fills) else d0
        month = fill_day.strftime("%Y-%m")  # match against the fill's month, not the suggestion's month
        plan_usd = planned_by_month.get(month, {}).get(s["ticker"], 0.0) / usdsgd_on(fill_day)
        extra = usd - plan_usd
        if extra >= MIN_EXTRA_USD:
            qty = float(fills["qty"].sum())
            day = fill_day
            fx = usdsgd_on(day)
            s.update(status="followed", bought_sgd=extra * fx, bought_price=usd / qty, bought_date=day.date().isoformat(), auto=True)
            if not any(e["ticker"] == s["ticker"] and e["date"] >= s["date"] for e in entries):
                entries.append({"ticker": s["ticker"], "date": day.date().isoformat(), "sgd": extra * fx, "price": usd / qty,
                                "voo_price": voo_on(day), "usdsgd": fx, "auto": True})
            changed = True
        elif today > d1.date():
            s["status"] = "skipped"
            changed = True
    if changed:
        store.set_setting("dip_suggestions", sug)
        store.set_setting("dip_log", entries[-200:])


def mark_followed_manually(ticker, bought_sgd=None, only_open=False):
    sug = suggestions()
    for s in reversed(sug):
        if s["ticker"] == ticker and s["status"] in (("pending",) if only_open else ("pending", "skipped")):
            s.update(status="followed", auto=False, **({"bought_sgd": float(bought_sgd)} if bought_sgd else {}))
            break
    store.set_setting("dip_suggestions", sug)


def mark_skipped(ticker):
    """The user decided not to follow an open call; it stays tracked as 'what the rule would have done'."""
    sug = suggestions()
    for s in reversed(sug):
        if s["ticker"] == ticker and s["status"] == "pending":
            s.update(status="skipped", by_choice=True, passed_on=dt.date.today().isoformat())
            break
    store.set_setting("dip_suggestions", sug)


def outcomes(prices, fx_now):
    """Every suggestion with what happened: followed (real buy) or skipped (what it would have done)."""
    out = []
    for s in suggestions():
        px, voo = prices.get(s["ticker"]), prices.get("VOO")
        if not px or not voo:
            out.append({**s})
            continue
        fxr = fx_now / s["usdsgd"]
        would = s["sgd"] * px / s["price"] * fxr
        alt = s["sgd"] * voo / s["voo_price"] * fxr
        out.append({**s, "rule_value_now": would, "voo_alt": alt, "rule_vs_voo": would / alt - 1,
                    "days": (dt.date.today() - dt.date.fromisoformat(s["date"])).days})
    return out


def note_results(results):
    """Keep the result of calls that are a year old: core.grades reads it to lower the grade if live calls trail VOO."""
    done = {(o["ticker"], o["date"]): o["rule_vs_voo"] for o in results if o.get("rule_vs_voo") is not None and o["days"] >= 365}
    sug = suggestions()
    new = [s for s in sug if s.get("rule_vs_voo") is None and (s["ticker"], s["date"]) in done]
    for s in new:
        s["rule_vs_voo"] = done[(s["ticker"], s["date"])]
    if new:
        store.set_setting("dip_suggestions", sug)
