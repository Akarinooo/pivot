"""Adviser-style reports: look-through, real returns vs benchmarks, tax, goal projection and worst-drop risk.
Read-only. `server` is imported inside handlers because server.py includes this router at import time."""
import datetime as dt
import json
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException

from core import costs, grades, lookthrough, memo, policy, projection, returns, risk, store, taxes
from core.cache import cached, cached_with_ts
from core.funds import UCITS_SGX
from core.providers import history_net

router = APIRouter()
DAY = 86400


def _clean(obj):
    if isinstance(obj, pd.DataFrame):
        return [_clean(r) for r in obj.reset_index(drop=obj.index.name is None).to_dict("records")]
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (pd.Timestamp, dt.datetime, dt.date)):
        return obj.isoformat()
    if isinstance(obj, np.generic):
        obj = obj.item()
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    return obj


def _iso_ts(epoch: float | None = None):
    if epoch is None:
        return dt.datetime.now().isoformat(timespec="seconds")
    return dt.datetime.fromtimestamp(epoch).isoformat(timespec="seconds")


def _now():
    return _iso_ts()


def _moomoo():
    from server import provider
    p = provider()
    if not hasattr(p, "deals"):
        raise HTTPException(503, "This needs moomoo OpenD to be running and logged in.")
    return p


def _start(p):
    return cached("first_order", 30 * DAY, p.first_order_date) or dt.date.today().replace(day=1)


def _cash_flows(p, start):
    """Saved moomoo cash-flow days; coordinates sync heals across concurrent callers so no screen sees pre-heal totals."""
    return costs.ensure_cash_flows(p, start, dt.date.today())


@router.get("/api/lookthrough")
def get_lookthrough():
    from server import snap
    pos = snap()["positions"]
    key = "insights:lookthrough:v2:" + ",".join(sorted(p["code"] for p in pos))
    val, ts = cached_with_ts(key, 3600, lambda: lookthrough.summary(pos), max_stale=DAY)
    if val.get("missing"):  # a failed lookup must not stand for an hour
        val, ts = cached_with_ts(key + ":retry", 60, lambda: lookthrough.summary(pos), persist=False, max_stale=120)
    return _clean({**val, "as_of": _iso_ts(ts)})


@router.get("/api/returns")
def get_returns():
    from server import snap
    p = _moomoo()

    def compute():
        start = _start(p)
        today = dt.date.today()
        fills = returns.all_fills(p, start, today)
        if fills.empty:
            raise HTTPException(404, "No trades found in moomoo yet.")
        fees = cached(f"fees:{start}:{today}", 300, lambda: p.order_fees(start, today), persist=False)
        tickers = sorted({c for c in fills["code"] if not re.search(returns.OPTION_RE, c)} | {"SGD=X"})
        close = returns.raw_close(tickers, start.replace(day=1) - dt.timedelta(days=7))
        fx = close["SGD=X"].dropna()
        pol = policy.get()
        years = max(2, (today - start).days // 365 + 2)
        proxies = [UCITS_SGX[t]["backtest_proxy"] for t in pol["core_funds"].values() if t in UCITS_SGX]
        bench_t = sorted({"VOO", "VT", pol["core_funds"]["us"], pol["core_funds"]["exus"], *proxies})
        bench, _ = history_net(bench_t, f"{years}y")
        cf, covered, ndays = _cash_flows(p, start.replace(day=1))
        deps = returns.deposits_from(cf)
        acct = snap().get("account")
        pending_dep = costs.infer_unsettled_deposit(cf, fees, acct) if covered >= ndays - 1 else None
        if pending_dep:
            extra = pd.Series([float(pending_dep["sgd"])], index=[pd.Timestamp(pending_dep["date"])])
            deps = pd.concat([deps, extra]).groupby(level=0).sum().sort_index()
        out = returns.summary(fills, fees, close, fx, bench, pol, deps=deps, deps_complete=covered >= ndays - 1,
                              account_total=acct["total_assets"] if acct else None, cf=cf)
        if pending_dep:
            out.setdefault("notes", []).append(
                f"Includes S${pending_dep['sgd']:,.2f} pending deposit ({pending_dep['date']}) verified by live moomoo SGD cash balance (awaiting clearing statement)."
            )
        out["cash_flow_days"] = {"covered": covered, "total": ndays}
        return out
    # the policy benchmark depends on the policy, so a policy change must not serve the old one
    key = "insights:returns:v4:" + json.dumps(policy.get()["targets"], sort_keys=True) + json.dumps(policy.get()["core_funds"], sort_keys=True)
    val, ts = cached_with_ts(key, 1800, compute, max_stale=6 * 3600)
    return _clean({**val, "as_of": _iso_ts(ts)})


@router.get("/api/tax")
def get_tax():
    from server import snap
    p = _moomoo()
    s = snap()
    start = _start(p).replace(day=1)
    cf, covered, ndays = _cash_flows(p, start)
    divs = taxes.dividends(cf, s["usdsgd"])
    (rows, _, exus_drag, exus_y), ts = cached_with_ts(
        "insights:drag:v2:" + ",".join(sorted(x["code"] for x in s["positions"])), 6 * 3600,
        lambda: taxes.drag(s["positions"]), max_stale=DAY)
    # rescale S$/year and portfolio % to today's values (cached rows may be a few hours old)
    vals = {x["code"]: float(x["value_sgd"] or 0) for x in s["positions"]}
    rows = [{**r, "value_sgd": vals.get(r["ticker"], r["value_sgd"]), "drag_sgd_year": r["drag_pct"] * vals.get(r["ticker"], r["value_sgd"])}
            for r in rows]
    tot_val = sum(r["value_sgd"] for r in rows)
    tot_drag = sum(r["drag_sgd_year"] for r in rows)
    port = tot_drag / tot_val if tot_val else 0.0
    types = sorted(cf["cashflow_type"].astype(str).unique()) if not cf.empty else []
    gross, withheld = sum(d["gross_usd"] for d in divs), sum(d["withheld_usd"] for d in divs)
    notes = [
        "Dividends and tax withheld: moomoo cash flows ('Cash Dividend', 'Dividend', 'Dividend Tax' and "
        "'NRA Withholding Tax' rows).",
        "Yields: Yahoo Finance (or the underlying US index yield for accumulating SGX Ireland UCITS ETFs like XUS.SI / XWR.SI). "
        "US-listed securities pay 30% US withholding; Ireland UCITS ETFs pay 15% internally on US dividends; local SGX shares pay 0%.",
        f"For comparison, US-listed {taxes.EXUS_FUND} yields about {(exus_y or 0):.1%}, costing about {exus_drag:.2%}/yr in US withholding; "
        f"SGX-listed Ireland UCITS alternatives (XUS.SI / XWR.SI) cut US dividend tax in half and avoid US estate tax.",
        "SGD figures use today's SGD/USD rate.",
    ]
    if covered < ndays - 1:
        notes.append(f"Cash-flow history is still downloading ({covered} of {ndays} days), so dividend totals are incomplete.")
    return _clean({
        "dividends": divs,
        "totals": {"gross_usd": gross, "withheld_usd": withheld, "withheld_sgd": withheld * s["usdsgd"]},
        "drag": rows, "portfolio_drag_pct": port, "portfolio_drag_sgd_year": tot_drag,
        "exus_fund_drag_pct": exus_drag, "exus_fund": taxes.EXUS_FUND,
        "estate": taxes.estate(s["positions"], s["usdsgd"]),
        "cash_flow_days": {"covered": covered, "total": ndays}, "cash_flow_types": types,
        "notes": notes, "as_of": _iso_ts(ts),
    })


@router.get("/api/projection")
def get_projection(monthly_sgd: float | None = None, years: int | None = None):
    from server import snap
    s = snap()
    pol = policy.get()
    acct = s.get("account")
    today_value = acct["total_assets"] if acct else sum(float(p["value_sgd"] or 0) for p in s["positions"])
    cur_mix = projection.actual_mix(s["positions"], pol)
    try:
        _, drag_pct, _, _ = cached("insights:drag:v2:" + ",".join(sorted(x["code"] for x in s["positions"])),
                                   6 * 3600, lambda: taxes.drag(s["positions"]), max_stale=DAY)
    except Exception:
        drag_pct = 0.003  # conservative fallback (~0.30%/yr US dividend tax drag)
    out = projection.project(today_value, pol, monthly_sgd=monthly_sgd, years=years,
                             current_mix=cur_mix, tax_drag_pct=drag_pct)
    out["notes"] = [
        f"Return assumptions: {out['assumptions']['source']} (from your policy), net of ~{drag_pct:.2%}/yr estimated dividend tax drag.",
        "Starting value: " + ("moomoo account total." if acct else "holdings value (moomoo not connected).")
        + " Projection starts from your actual current holdings mix and adds new monthly deposits per your policy.",
        "Both the projected bands and 'Money you put in' are in today's dollars (inflation-adjusted) so the comparison is apples-to-apples.",
        "A range, not a promise: 1 in 10 outcomes is worse than 'poor' and 1 in 10 better than 'good'.",
    ]
    out["as_of"] = _now()
    return _clean(out)


@router.get("/api/risk")
def get_risk():
    from server import snap
    pos = snap()["positions"]
    codes = sorted({p["code"] for p in pos})
    need = risk.tickers_needed(codes)
    close, ts = cached_with_ts("insights:riskhist:v2:" + ",".join(need), DAY, lambda: history_net(need, "max")[0], max_stale=3 * DAY)
    return _clean({**risk.summary(pos, close), "as_of": _iso_ts(ts)})


@router.get("/api/review/yearly")
def get_yearly_review():
    """Structured adviser yearly review: performance vs benchmarks, costs + tax, behaviour gap, rule grades & sunset,
    concentration/drift, and the three CFP review questions."""
    import server
    pol = policy.get()
    s = server.snap()
    lt = get_lookthrough()
    ret = None
    try:
        ret = get_returns()
    except Exception:
        pass
    cost_summary = None
    try:
        cost_summary = server.get_costs()
    except Exception:
        pass
    tax_summary = None
    try:
        tax_summary = get_tax()
    except Exception:
        pass
    purch = None
    try:
        purch = server.purchases(months=12)
    except Exception:
        pass
    follow = memo.following(purch or [], store.setting("plan_log", []))
    grade_rows = grades.table(pol)
    p = server.plan_payload()
    questions = [
        {"id": "goal", "q": "Has your goal or target timeline changed?",
         "context": f"Current policy: {pol['profile'].get('goal') or 'Long-term wealth'}, {pol['profile'].get('horizon_years') or 10}-year horizon."},
        {"id": "drawdown", "q": "Did any drop this year make you want to sell or stop depositing?",
         "context": f"Your written crash plan: {pol.get('crash_plan')}"},
        {"id": "limits", "q": "Are any holdings or sectors above your policy limits and ready for a yearly trim?",
         "context": f"Policy limits: {pol['targets']['stock_cap']:.0%} single stock, {pol['targets']['sector_cap']:.0%} sector, {pol['targets'].get('max_stocks') or 'no'} max stocks."},
    ]
    return _clean({
        "generated": _now(),
        "review_date": pol.get("review_date"),
        "policy": pol,
        "returns": ret,
        "costs": cost_summary["total"] if cost_summary else None,
        "tax": {"totals": tax_summary["totals"], "portfolio_drag_pct": tax_summary["portfolio_drag_pct"],
                "portfolio_drag_sgd_year": tax_summary["portfolio_drag_sgd_year"], "estate": tax_summary["estate"]} if tax_summary else None,
        "following": follow,
        "grades": grade_rows,
        "limits": p.get("limits", []),
        "rebalance": p.get("rebalance"),
        "top_sector": lt["sectors"][0] if lt.get("sectors") else None,
        "top_company": lt["top_companies"][0] if lt.get("top_companies") else None,
        "questions": questions,
    })


# ---------- /api/today: the home screen in one call ----------

IDLE_CASH_SGD = 50.0  # cash above this, still uninvested more than IDLE_DAYS after a deposit, is "idle"
IDLE_DAYS = 3
SEVERITY = {"action": 0, "review": 1, "info": 2}
GRADES = "ABCD"


class _Lazy:
    """Computes once, shared by every block that needs it; a failure is remembered and re-raised."""

    def __init__(self, fn):
        self.fn, self.lock, self.done, self.val, self.err = fn, threading.Lock(), False, None, None

    def __call__(self):
        with self.lock:
            if not self.done:
                try:
                    self.val = self.fn()
                except Exception as e:
                    self.err = e
                self.done = True
        if self.err:
            raise self.err
        return self.val


def _why(e):
    return str(getattr(e, "detail", None) or e) or type(e).__name__


def grade_by(x, cuts):
    """First grade whose bound `x` does not exceed: cuts = (A, B, C) inclusive bounds; above the last is D."""
    return next((g for g, c in zip("ABC", cuts) if x <= c), "D")


def health_diversification(lt):
    """A <= 35% in the largest look-through sector, B <= 45%, C <= 60%, D above; one step worse if one company
    (counting what is inside funds) is over 15%."""
    sec = max(lt["sectors"], key=lambda s: s["weight"], default=None)
    top = max(lt["top_companies"], key=lambda c: c["weight"], default=None)
    if not sec:
        return {"key": "diversification", "label": "Diversification", "grade": None, "value": None,
                "detail": "No holdings to measure yet."}
    g = grade_by(sec["weight"], (0.35, 0.45, 0.60))
    note = ""
    if top and top["weight"] > 0.15:
        g = GRADES[min(GRADES.index(g) + 1, 3)]
        note = f" One step lower because {top['ticker']} is {top['weight']:.0%} of your portfolio (over 15%)."
    return {"key": "diversification", "label": "Diversification", "grade": g, "value": sec["weight"],
            "detail": f"Largest sector: {sec['sector']} at {sec['weight']:.0%}, counting what is inside your funds. "
                      f"A is 35% or less, B 45%, C 60%, D above.{note}"}


def health_cost(costs_payload, today=None):
    """Fees plus currency cost over the last 12 months as a share of money deposited: A < 0.5%, B < 1%, C < 2%, D from 2%."""
    today = today or dt.date.today()
    since = (pd.Timestamp(today.replace(day=1)) - pd.DateOffset(months=11)).strftime("%Y-%m")
    rows = [m for m in costs_payload["months"] if m["month"] >= since]
    spent, dep = sum(m["total_sgd"] for m in rows), sum(m["deposited_sgd"] for m in rows)
    if dep <= 0:
        return {"key": "cost", "label": "Costs", "grade": None, "value": None,
                "detail": f"S${spent:,.0f} in fees and currency cost in the last 12 months; no deposits seen to compare with."}
    pct = spent / dep
    g = "A" if pct < 0.005 else "B" if pct < 0.01 else "C" if pct < 0.02 else "D"
    return {"key": "cost", "label": "Costs", "grade": g, "value": pct,
            "detail": f"S${spent:,.0f} in fees and currency cost over the last 12 months is {pct:.2%} of the S${dep:,.0f} you "
                      f"deposited. A is under 0.5%, B under 1%, C under 2%, D 2% or more."}


def health_tax(drag_pct):
    """Expected yearly US dividend withholding as a share of the portfolio: A < 0.3%, B < 0.6%, C < 1%, D from 1%."""
    g = "A" if drag_pct < 0.003 else "B" if drag_pct < 0.006 else "C" if drag_pct < 0.01 else "D"
    return {"key": "tax", "label": "Dividend tax", "grade": g, "value": drag_pct,
            "detail": f"US tax withheld on dividends costs about {drag_pct:.2%} of your portfolio a year. "
                      f"A is under 0.3%, B under 0.6%, C under 1%, D 1% or more."}


def health_following(score):
    """Share of planned money that went where the plan said: A >= 90%, B >= 75%, C >= 50%, D below."""
    if score is None:
        return {"key": "following", "label": "Following your plan", "grade": None, "value": None,
                "detail": "Not enough history yet: a finished month with a saved plan is needed."}
    g = "A" if score >= 0.9 else "B" if score >= 0.75 else "C" if score >= 0.5 else "D"
    return {"key": "following", "label": "Following your plan", "grade": g, "value": score,
            "detail": f"{score:.0%} of the money your plans set aside went where they said. "
                      f"A is 90% or more, B 75%, C 50%, D below."}


@router.get("/api/today")
def get_today():
    """Everything the home screen shows. Each block is computed on its own and fails soft: null plus an `errors` entry."""
    import server
    from core import dips, memo, store

    L = {"plan": _Lazy(lambda: server.plan_payload()),
         "purch": _Lazy(lambda: server.purchases(months=12)),
         "lt": _Lazy(lambda: get_lookthrough()),
         "ret": _Lazy(lambda: get_returns()),
         "dep": _Lazy(lambda: server.deposit_status(policy.get(), wait=5)),
         "snap": _Lazy(lambda: server.snap())}
    errors = {}

    def _idle_floor():
        """Minimum cash that could actually buy 1 more unit of the policy core fund.
        For whole-unit SGX funds (e.g. XWR.SI ~S$191), uninvestable rollover cash below 1 unit + fee is not idle."""
        pol = policy.get()
        core_t = (pol.get("core_funds") or {}).get("us") or ""
        if not core_t.endswith(".SI"):
            return IDLE_CASH_SGD
        snap_ = L["snap"]()
        px = next((float(x["last"]) for x in snap_.get("positions", []) if x["code"] == core_t and x.get("last")), None)
        if not px or px <= 0:
            px = (server.quote_prices([core_t]) or {}).get(core_t)
        if not px or px <= 0:
            return IDLE_CASH_SGD
        return max(IDLE_CASH_SGD, float(px) + server.engine.sg_fee_sgd(float(px)))

    def progress():
        pol = policy.get()
        snap_ = L["snap"]()
        acct = snap_.get("account")
        live_total = float(acct["total_assets"]) if acct else sum(float(p["value_sgd"] or 0) for p in snap_["positions"])
        out = {"value_sgd": live_total, "deposited_sgd": None, "mwr": None, "voo_value_sgd": None, "voo_mwr": None,
               "gain_sgd": None, "since": None, "projection": None, "mwr_basis": None,
               "crash_plan": pol.get("crash_plan")}
        ok = False
        try:
            r = L["ret"]()
            voo = next((b for b in r["benchmarks"] if b["key"] == "voo"), {})
            dep_sgd = r.get("deposited_sgd", r["invested_sgd"])
            # Always keep headline portfolio total live from snap() so Today never lags behind Portfolio/moomoo
            cur_val = live_total if acct else r["value_sgd"]
            gain = (cur_val - dep_sgd) if (acct and dep_sgd is not None) else r["gain_sgd"]
            out.update(value_sgd=cur_val, deposited_sgd=dep_sgd, mwr=r["mwr"],
                       mwr_basis=r.get("mwr_basis"), voo_value_sgd=voo.get("value_sgd"), voo_mwr=voo.get("mwr"),
                       gain_sgd=gain, since=r["since"])
            ok = True
        except Exception as e:
            errors["progress.returns"] = _why(e)
        try:
            pr = get_projection()
            out["projection"] = {"years": pr["years"], "monthly_sgd": pr["monthly_sgd"],
                                 "source": pr["assumptions"]["source"],
                                 "target_sgd": pr["target_sgd"], "prob_reach_target": pr["prob_reach_target"],
                                 "paths": [{k: p[k] for k in ("year", "p10", "p50", "p90", "deposited")} for p in pr["paths"]]}
            ok = True
        except Exception as e:
            errors["progress.projection"] = _why(e)
        if not ok:
            raise RuntimeError("returns and projection are both unavailable")
        return out

    def filled_amounts_for(month):
        row = next((m for m in L["purch"]() if m["month"] == month), None)
        out = {}
        for l in (row or {}).get("lines", []):
            if not l.get("dip"):
                out[l["ticker"]] = out.get(l["ticker"], 0.0) + float(l.get("sgd") or 0.0)
        return out

    def filled_for(month, lines=None):
        amts = filled_amounts_for(month)
        if lines is None:
            return {t for t, v in amts.items() if v > 0}
        return {l["ticker"] for l in lines if amts.get(l["ticker"], 0.0) >= 0.5 * float(l.get("sgd") or 0.0) and amts.get(l["ticker"], 0.0) > 0}

    def month_done(p):
        """The month's money is invested (remaining cash, apart from slice savings, cannot buy another unit) after a
        saved plan: works both once the deposit clears and on the trade day once all planned lines fill."""
        acct = L["snap"]().get("account")
        if not (p["saved"] and acct):
            return False
        funded = bool(L["dep"]().get("this_month"))
        if not funded:
            try:
                got = filled_for(p["month"], p["lines"])
                funded = bool(p["lines"]) and all(l["ticker"] in got for l in p["lines"])
            except Exception:
                funded = False
        if not funded:
            return False
        return float(acct["cash"]) - server.slice_saved() < _idle_floor()

    def orders():
        p = L["plan"]()
        lines = [{"ticker": l["ticker"], "sgd": l["sgd"], "usd": l.get("usd"), "price": l.get("price"),
                  "shares": l.get("shares"), "fee_sgd": l.get("fee_sgd"), "why": l.get("why"),
                  "why_not": l.get("why_not", []), "grade": l.get("grade"), "role": l.get("role"),
                  "checks": l.get("checks", []), "swap": l.get("swap")}
                 for l in p["lines"]]
        try:
            amts = filled_amounts_for(p["month"])
            filled = {l["ticker"]: amts.get(l["ticker"], 0.0) >= 0.5 * float(l["sgd"] or 0.0) and amts.get(l["ticker"], 0.0) > 0 for l in lines}
            filled_sgd = {l["ticker"]: amts.get(l["ticker"], 0.0) for l in lines}
        except Exception as e:
            errors["orders.filled"] = _why(e)
            filled = None
            filled_sgd = None
        return {"month": p["month"], "lines": lines, "deposit": p["deposit"], "total_fees_sgd": p["total_fees_sgd"],
                "saved": p["saved"], "filled": filled, "filled_sgd": filled_sgd, "next": p.get("next"), "done": month_done(p)}

    def cash():
        acct = L["snap"]().get("account")
        if not acct:
            raise RuntimeError("moomoo account not connected")
        d = L["dep"]().get("detected")
        c = float(acct["cash"])
        saved = server.slice_saved()  # the dip slice holds this on purpose: not idle
        floor = _idle_floor()
        idle = (dt.date.today() - dt.date.fromisoformat(d["date"])).days if d else None
        return {"cash_sgd": c, "slice_saved_sgd": saved, "idle_floor_sgd": floor, "last_deposit": d, "idle_days": idle,
                "flag": bool(c - saved > floor and idle is not None and idle > IDLE_DAYS)}

    def allocation():
        """Where the money sits now: each holding, its group, and the policy's new-money split."""
        snap_ = L["snap"]()
        pol = policy.get()
        us_core = pol["core_funds"]["us"]
        ex_core = pol["core_funds"]["exus"]
        us_share = pol["targets"]["us_share_of_core"]
        core_set = {us_core} | ({ex_core} if us_share < 1.0 else set())
        core_label = f"{us_core} (core)" if len(core_set) == 1 else f"{us_core} / {ex_core} (core)"
        dipped = set(dips.last_buys())
        acct = snap_.get("account")
        fx = float(snap_["usdsgd"])
        rows = []
        for p_ in snap_["positions"]:
            v = float(p_["value_sgd"] or 0)
            if v <= 0:
                continue
            t = p_["code"]
            group = ("core" if t in core_set else "funds" if server.engine.is_fund(t)
                     else "dips" if t in dipped else "stocks")
            cost = float(p_["qty"]) * float(p_["cost_price"]) * (1 if t.endswith(".SI") else fx)
            rows.append({"ticker": t, "value_sgd": v, "group": group, "pl_sgd": v - cost if cost else None,
                         "pl_pct": p_.get("pl_pct")})
        cash_total = float(acct.get("cash") or 0) + float(acct.get("pending_asset") or 0) if acct else 0.0
        if cash_total > 1:
            rows.append({"ticker": "Cash", "value_sgd": cash_total, "group": "cash", "pl_sgd": None, "pl_pct": None})
        total = sum(r["value_sgd"] for r in rows) or 1.0
        # Keep the ring center total aligned with moomoo's headline total_assets (accounts for tiny FX rounding)
        if acct and acct.get("total_assets") and abs(total - float(acct["total_assets"])) < 25:
            total = float(acct["total_assets"])
        for r in rows:
            r["weight"] = r["value_sgd"] / total
        rows.sort(key=lambda r: (["core", "funds", "dips", "stocks", "cash"].index(r["group"]), -r["value_sgd"]))
        labels = {"core": core_label, "funds": "Other funds", "dips": "Dip buys", "stocks": "Other stocks", "cash": "Cash"}
        groups = []
        for g in ("core", "funds", "dips", "stocks", "cash"):
            v = sum(r["value_sgd"] for r in rows if r["group"] == g)
            if v > 0:
                groups.append({"key": g, "label": labels[g], "value_sgd": v, "weight": v / total})
        share = (pol.get("slice") or {}).get("share") or 0.0
        target = [{"key": "core", "label": us_core if len(core_set) == 1 else f"{us_core}/{ex_core}", "weight": 1 - share}] + (
            [{"key": "dips", "label": "Dip slice", "weight": share}] if share else [])
        return {"total_sgd": total, "holdings": rows, "groups": groups, "target": target}

    def needs():
        def limits_():
            for l in L["plan"]()["limits"]:
                if l["breached"]:
                    yield {"kind": "limit", "severity": "review", "title": f"{l['name']} is over your limit",
                           "detail": l["why"], "link": "portfolio", **({"ticker": l["name"]} if l["kind"] == "stock" else {})}

        def dips_():
            for row in server.dip_calls()["rows"]:
                c = row["call"]
                if not c or row["cooldown"]:  # already bought: nothing to decide
                    continue
                until = f"{dt.date.fromisoformat(c['until']):%d %b}".lstrip("0")
                if row["suggested_sgd"] > 0:
                    yield {"kind": "dip", "severity": "action", "ticker": row["ticker"], "link": "plan", "plan_tab": "month",
                           "title": f"Dip buy call: {row['ticker']}, up to S${row['suggested_sgd']:.0f}",
                           "detail": f"Open until {until}. {row['ticker']} is {abs(row['drawdown']):.0%} below its 52-week high "
                                     f"at the last close. Optional, from extra savings (grade {row['grade']}, on trial)."}
                else:
                    yield {"kind": "dip", "severity": "review", "ticker": row["ticker"], "link": "plan", "plan_tab": "month",
                           "title": f"Dip call on hold: {row['ticker']}",
                           "detail": f"{row['blocked'] or 'No room under your limits today'}. The call is open until {until}."}

        def deposit_():
            p, d = L["plan"](), L["dep"]()
            if not (d.get("this_month") and d.get("detected")):
                return
            if not p["saved"]:
                yield {"kind": "plan", "severity": "action", "link": "plan", "plan_tab": "month",
                       "title": "Deposit received: save this month's plan",
                       "detail": f"moomoo shows S${d['detected']['sgd']:,.0f} on {d['detected']['date']}. "
                                 f"Review the orders and save the plan."}
            got = filled_for(p["month"], p["lines"])
            todo = [l["ticker"] for l in p["lines"] if l["ticker"] not in got]
            if todo and not month_done(p):
                yield {"kind": "orders", "severity": "action", "link": "plan", "plan_tab": "month",
                       "title": f"{len(todo)} of {len(p['lines'])} orders not placed yet",
                       "detail": "Not in your moomoo fills this month: " + ", ".join(todo) + "."}

        def idle_():
            c = cash()
            if c["flag"]:
                yield {"kind": "idle_cash", "severity": "action", "link": "plan", "plan_tab": "month",
                       "title": f"S${c['cash_sgd'] - c['slice_saved_sgd']:,.0f} cash is sitting idle",
                       "detail": f"Your last deposit was {c['idle_days']} days ago and the money has not been invested"
                                 + (f" (not counting S${c['slice_saved_sgd']:,.0f} the dip slice is saving)." if c['slice_saved_sgd'] else ".")}

        def profile_():
            pol = policy.get()
            pr = pol["profile"]
            miss = [n for n, k in (("your goal amount", "target_sgd"), ("the most you could stand to lose", "max_loss_sgd"))
                    if pr.get(k) is None]
            if miss or pr.get("set_on") is None:
                yield {"kind": "profile", "severity": "info", "link": "plan", "plan_tab": "policy", "title": "Finish your profile",
                       "detail": ("Still to answer: " + " and ".join(miss) + "." if miss else "Confirm your profile.")}
            rd = pol.get("review_date")
            if rd is None or rd < dt.date.today().isoformat():
                yield {"kind": "review", "severity": "info", "link": "evidence", "title": "Yearly review is due",
                       "detail": "Open Evidence > Yearly review and set your next review date in Policy." if rd is None else f"It was due on {rd}."}

        out = []
        for name, fn in (("limits", limits_), ("dips", dips_), ("deposit", deposit_), ("idle_cash", idle_),
                         ("profile", profile_)):  # weak-trend (grade D) items stay on Portfolio only
            try:
                out.extend(fn())
            except Exception as e:
                errors[f"needs.{name}"] = _why(e)
        return sorted(out, key=lambda n: SEVERITY[n["severity"]])

    def health():
        out = []

        def one(key, fn):
            try:
                out.append(fn())
            except Exception as e:
                errors[f"health.{key}"] = _why(e)

        def tax():
            s = L["snap"]()
            _, port, _, _ = cached("insights:drag:v2:" + ",".join(sorted(x["code"] for x in s["positions"])), 6 * 3600,
                                   lambda: taxes.drag(s["positions"]), max_stale=DAY)
            return health_tax(port)

        one("diversification", lambda: health_diversification(L["lt"]()))
        one("cost", lambda: health_cost(server.get_costs()))
        one("tax", tax)
        one("following", lambda: health_following(memo.following(L["purch"](), store.setting("plan_log", []))["score"]))
        order = ["diversification", "cost", "tax", "following"]
        return sorted(out, key=lambda h: order.index(h["key"]))

    blocks = {"progress": progress, "orders": orders, "needs": needs, "health": health, "cash": cash, "allocation": allocation}
    result = {}
    with ThreadPoolExecutor(max_workers=len(blocks)) as ex:
        futs = {k: ex.submit(f) for k, f in blocks.items()}
        for k, f in futs.items():
            try:
                result[k] = f.result()
            except Exception as e:
                result[k] = None
                errors[k] = _why(e)
    return _clean({**result, "errors": errors, "as_of": _now()})
