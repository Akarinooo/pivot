"""Gap-filling deposit engine (PIVOT_IMPROVEMENTS 4.2) and its backtest.

decide(inputs) is pure: everything it reads (holdings, prices, FX, policy, sector weights, theme stats) arrives in one
dict that is saved with the plan, so a past month's decision can be reproduced exactly.
Each deposit goes to the core bucket furthest below its target (a second order only when both core buckets are more
than the band under). Sleeve money joins the core until a stock-pick model passes the evidence test. With no sleeve (policy sleeve_cap None)
the targets apply to the core funds alone and stocks get no share of a deposit. Never sells.
Not financial advice: the user's own policy, applied mechanically.
"""
import math

import numpy as np
import pandas as pd

from core import evidence
from core.fees import order_fee_usd
from core.funds import EXUS_FUNDS, US_FUNDS, WORLD_FUNDS, bucket_of, canonical_company, is_fund

LABELS = {"us": "US broad market", "exus": "Rest of world", "sleeve": "Stock sleeve"}
PART = {"us": "US", "exus": "rest-of-world", "sleeve": "stock"}
CORE = ("us", "exus")
LIMIT_POLICY = " Your policy: new money avoids it, and you sell only to restore a limit, at the yearly review."


def no_sleeve(pol):
    """True when the policy has no stock sleeve: targets then cover the core funds only."""
    return pol["targets"].get("sleeve_cap") is None


def targets(pol):
    """Target weights. With no sleeve they are shares of the core funds (summing to 1) and the sleeve has none (0.0)."""
    t = pol["targets"]
    s, u = t["sleeve_cap"] or 0.0, t["us_share_of_core"]
    return {"us": (1 - s) * u, "exus": (1 - s) * (1 - u), "sleeve": s}


def split_values(values, pol):
    """{ticker: SGD} -> {bucket: SGD}, {bucket: [(ticker, SGD)]}; world funds split by the US share."""
    u = pol["targets"]["us_share_of_core"]
    tot, funds = {"us": 0.0, "exus": 0.0, "sleeve": 0.0}, {"us": [], "exus": [], "sleeve": []}
    for t, v in values.items():
        b = bucket_of(t)
        parts = [("us", u), ("exus", 1 - u)] if b == "world" else [(b, 1.0)]
        for bk, share in parts:
            tot[bk] += v * share
            funds[bk].append((t, v * share))
    return tot, funds


def allocate(bucket_values, deposit, tg, band, min_order):
    """Core money to the core bucket furthest below target (weights counting the deposit).
    Two orders only when both are more than `band` under; split by gap. Returns [(bucket, SGD)] and the gaps."""
    total = sum(bucket_values.values()) + deposit
    gaps = {b: tg[b] - (bucket_values[b] / total if total else 0.0) for b in CORE}
    first, second = sorted(CORE, key=lambda b: -gaps[b])
    if gaps[second] > band:
        a = deposit * gaps[first] / (gaps[first] + gaps[second])
        if min(a, deposit - a) >= min_order:
            return [(first, a), (second, deposit - a)], gaps
    return [(first, deposit)], gaps


def sg_fee_sgd(sgd):
    """moomoo SG standard custodian fee for an SGX order (post-Year-1): 0.03% commission (min S$0.99) +
    0.03% platform fee (min S$0.99) + 0.0075% SGX trading + 0.0325% SGX clearing, all plus 9% GST."""
    if sgd <= 0:
        return 0.0
    comm = max(0.99, 0.0003 * sgd)
    plat = max(0.99, 0.0003 * sgd)
    sgx = (0.000075 + 0.000325) * sgd
    return round((comm + plat + sgx) * 1.09, 2)


def whole_unit_leftover(sgd, price):
    """S$ of an SGX order that cannot buy a whole unit: moomoo SG has no fractional SGX units."""
    if not price or price <= 0 or sgd <= 0:
        return 0.0
    net = sgd - sg_fee_sgd(sgd)
    return max(0.0, net - int(net / price) * price)


def price_line(ticker, sgd, price, usdsgd, fx_cost):
    """Order amounts after FX cost and the exact moomoo fee. SGX listings need no conversion."""
    if ticker.endswith(".SI"):
        fee = sg_fee_sgd(sgd)
        net = sgd - fee
        return {"usd": None, "price": price, "shares": net / price if price else None, "fee_usd": None,
                "fee_sgd": fee, "fx_sgd": 0.0}
    gross = sgd / usdsgd * (1 - fx_cost)
    fee = order_fee_usd(gross, price)
    usd = gross - fee
    return {"usd": usd, "price": price, "shares": usd / price if price else None, "fee_usd": fee,
            "fee_sgd": fee * usdsgd + sgd * fx_cost, "fx_sgd": sgd * fx_cost}


def _pct(x):
    return f"{x:.0%}"


def theme_paper(themes, pol, deposit):
    """What the old 3-month-momentum theme rule would pick this month. Recorded, never funded (grade C, paper)."""
    tt = pol["theme_tilt"]
    if tt["mode"] == "off":
        return {"mode": "off", "pick": None, "why": "The theme tilt is switched off in your policy."}
    ranked = sorted(themes, key=lambda th: -themes[th]["ret_3m"])
    if not ranked:
        return {"mode": "paper", "pick": None, "why": "No theme had enough price history this month."}
    top = ranked[0]
    s = themes[top]
    amt = deposit * tt["max_share_of_deposit"]
    nxt = f"; next is {ranked[1]} at {themes[ranked[1]]['ret_3m']:+.1%}" if len(ranked) > 1 else ""
    return {"mode": "paper", "pick": {"etf": s["etf"], "theme": top, "ret_3m": s["ret_3m"]},
            "why": f"On paper only. {top} has the best 3-month return ({s['ret_3m']:+.1%}{nxt}). If the tilt were live, "
                   f"S${amt:.0f} ({tt['max_share_of_deposit']:.0%} of the deposit) would go to {s['etf']}. The rule is on "
                   f"trial (grade C), so no money goes there until it passes a longer, after-tax test."}


def limits(values, pol, sectors, top_companies=None):
    """Single stock (look-through when top_companies provided), stock count, sleeve and largest sector.
    Reports only; never sells."""
    t = pol["targets"]
    total = sum(values.values()) or 1.0
    # Aggregate direct stock holdings by canonical company so dual-class shares (e.g. GOOG + GOOGL) count together
    by_co = {}
    for k, v in values.items():
        if bucket_of(k) == "sleeve" and v > 0:
            c = canonical_company(k)
            by_co[c] = by_co.get(c, 0.0) + v / total
    if top_companies:
        # Use look-through company weight for any directly held stock (direct + inside ETFs)
        lt_map = {canonical_company(c["ticker"]): float(c["weight"]) for c in top_companies}
        stocks = sorted(((c, max(w, lt_map.get(c, w))) for c, w in by_co.items()), key=lambda kv: -kv[1])
    else:
        stocks = sorted(by_co.items(), key=lambda kv: -kv[1])
    out = []
    over = [(k, w) for k, w in stocks if w > t["stock_cap"]]
    for k, w in over or stocks[:1]:
        b = w > t["stock_cap"]
        via_txt = " (counting what is inside your funds)" if top_companies else ""
        out.append({"kind": "stock", "name": k, "value": w, "cap": t["stock_cap"], "breached": b,
                    "why": f"{k} is {w:.1%} of your portfolio{via_txt}" + (f", above your {_pct(t['stock_cap'])} single-stock limit."
                                                                           if b else f", the largest stock, within your {_pct(t['stock_cap'])} limit.")})
    max_stocks = t.get("max_stocks")
    if max_stocks is not None:
        held_count = sum(1 for k, v in values.items() if not is_fund(k) and v > 0)
        b = held_count > max_stocks
        if b:
            out.append({"kind": "count", "name": "Stock count", "value": float(held_count), "cap": float(max_stocks), "breached": True,
                        "why": f"You hold {held_count} individual stocks, above your {max_stocks}-stock limit."})
    if t["sleeve_cap"] is not None:
        sleeve = sum(by_co.values())
        b = sleeve > t["sleeve_cap"]
        out.append({"kind": "sleeve", "name": "Stock sleeve", "value": sleeve, "cap": t["sleeve_cap"], "breached": b,
                    "why": f"Individual stocks are {sleeve:.0%} of your portfolio vs your {_pct(t['sleeve_cap'])} sleeve limit."})
    secs = sorted((sectors or {}).items(), key=lambda kv: -kv[1])
    over = [(k, w) for k, w in secs if w > t["sector_cap"]]
    for k, w in over or secs[:1]:
        b = w > t["sector_cap"]
        out.append({"kind": "sector", "name": k, "value": w, "cap": t["sector_cap"], "breached": b,
                    "why": f"{k} is {w:.0%} of your portfolio counting what is inside your funds"
                           + (f", above your {_pct(t['sector_cap'])} sector limit." if b else f", within your {_pct(t['sector_cap'])} limit.")})
    for r in out:
        if r["breached"]:
            r["why"] += LIMIT_POLICY
    return out


def _within_band(bv, tg, band, cap):
    total = sum(bv.values())
    if not total:
        return False
    if cap is None:  # no sleeve: bv holds the core buckets only
        return all(abs(bv[b] / total - tg[b]) <= band for b in CORE)
    s = bv["sleeve"] / total
    core_room = 1 - min(s, cap)  # a sleeve under its cap leaves its room to the core
    return s <= cap + band and all(abs(bv[b] / total - tg[b] / (1 - cap) * core_room) <= band for b in CORE)


def deposits_only_months(bv, deposit, tg, band, min_order, cap, limit=600):
    """Months of deposits (no market growth) until every bucket is within its band. None if more than `limit`."""
    bv = dict(bv)
    for m in range(limit + 1):
        if _within_band(bv, tg, band, cap):
            return m
        if deposit <= 0:
            return None
        for b, sgd in allocate(bv, deposit, tg, band, min_order)[0]:
            bv[b] += sgd
    return None


def _waterfill(vals, excess):
    """Sell from the largest first: bring the largest positions down to a common level until `excess` is sold."""
    if excess <= 0 or not vals:
        return {}
    v = sorted(vals.values(), reverse=True)
    level, cum = 0.0, 0.0
    for i, x in enumerate(v):
        cum += x
        nxt = v[i + 1] if i + 1 < len(v) else 0.0
        if cum - (i + 1) * nxt >= excess:
            level = (cum - excess) / (i + 1)
            break
    return {k: x - level for k, x in vals.items() if x > level + 1e-9}


def rebalance_trade(values, pol, prices, usdsgd, fx_cost):
    """The sells and buys that reach the targets in one go: stocks over the single-stock cap first, then the largest
    sleeve stocks, then any core fund over its target; proceeds buy the core funds below target."""
    t = pol["targets"]
    tg = targets(pol)
    total = sum(values.values())
    if not total:
        return {"sells": [], "buys": [], "cost_sgd": 0.0, "tax_sgd": 0.0, "note": "Nothing held yet."}
    sells = {}
    stocks = {k: v for k, v in values.items() if bucket_of(k) == "sleeve"}
    for k, v in stocks.items():
        if v > t["stock_cap"] * total:
            sells[k] = v - t["stock_cap"] * total
    if not no_sleeve(pol):
        left = {k: v - sells.get(k, 0.0) for k, v in stocks.items()}
        for k, x in _waterfill(left, sum(left.values()) - tg["sleeve"] * total).items():
            sells[k] = sells.get(k, 0.0) + x
    bv, funds = split_values({k: v for k, v in values.items() if bucket_of(k) != "sleeve"}, pol)
    if no_sleeve(pol):  # targets are shares of the core funds (plus whatever the stock sells add to them)
        total = sum(bv.values()) + sum(sells.values())
    for b in CORE:
        excess = bv[b] - tg[b] * total
        if excess > t["band"] * total:
            own = pol["core_funds"][b]
            for k, v in sorted(funds[b], key=lambda kv: (kv[0] == own, -kv[1])):  # other funds first, then the core fund
                if excess <= 0:
                    break
                x = min(v, excess)
                sells[k] = sells.get(k, 0.0) + x
                bv[b] -= x
                excess -= x
    proceeds = sum(sells.values())
    need = {b: max(0.0, tg[b] * total - bv[b]) for b in CORE}
    buys = {pol["core_funds"][b]: proceeds * need[b] / sum(need.values()) for b in CORE if need[b] > 0} if sum(need.values()) else {}
    cost, sell_rows, buy_rows = 0.0, [], []
    for k, sgd in sorted(sells.items(), key=lambda kv: -kv[1]):
        px = prices.get(k)
        fee = sg_fee_sgd(sgd) if k.endswith(".SI") else order_fee_usd(sgd / usdsgd, px) * usdsgd
        fx = sgd * fx_cost if k.endswith(".SI") and buys else 0.0  # SGD proceeds must be converted to buy US funds
        cost += fee + fx
        sell_rows.append({"ticker": k, "sgd": sgd, "fee_sgd": fee + fx})
    for k, sgd in sorted(buys.items(), key=lambda kv: -kv[1]):
        fee = sg_fee_sgd(sgd) if k.endswith(".SI") else order_fee_usd(sgd / usdsgd, prices.get(k)) * usdsgd
        cost += fee
        buy_rows.append({"ticker": k, "sgd": sgd, "fee_sgd": fee})
    note = ("Singapore does not tax capital gains, so these sells owe no tax: the cost is fees and currency conversion "
            "only. Confirm your own case with IRAS." if sell_rows else "Nothing needs selling: every limit and target is met.")
    return {"sells": sell_rows, "buys": buy_rows, "cost_sgd": cost, "tax_sgd": 0.0, "note": note}


def stock_swap(inputs, pol, new, st):
    """At the stock-count cap, buying a stock not already held needs one sale first. Returns the shortlist or None.
    Order (the user's choice): SGX stocks first, then older non-dip stocks, then dip buys; smallest first in each."""
    cap = pol["targets"].get("max_stocks")
    held = {t: v for t, v in inputs["values"].items() if not is_fund(t) and v > 0}
    if cap is None or new in held or len(held) < cap:
        return None
    dipped, pl = set(st.get("dip_tickers") or []), st.get("pl") or {}
    rank = lambda t: (0 if t.endswith(".SI") else 2 if t in dipped else 1, held[t])
    return {"cap": cap, "count": len(held),
            "options": [{"ticker": t, "value_sgd": held[t], "pl_pct": pl.get(t), "dip": t in dipped}
                        for t in sorted(held, key=rank)]}


def dip_slice(inputs, pol, dep):
    """The dip slice for this deposit. inputs["slice"]: {pot_sgd (saved before this deposit), months (deposits saved
    since the last spend), candidates: [{ticker, drawdown, price, limit_room, checks}] deepest dip first}.
    Returns (S$ that joins the core, stock line or None, state saved with the plan)."""
    c = pol.get("slice") or {}
    share = c.get("share") or 0.0
    st = inputs.get("slice") or {}
    if share <= 0:
        return 0.0, None, {"on": False, "pot_before": 0.0, "added": 0.0, "spent": 0.0, "swept": 0.0, "pot_after": 0.0,
                           "months": 0, "ticker": None, "note": "The dip slice is off: the whole deposit goes to the core."}
    add = dep * share
    pot_before = float(st.get("pot_sgd") or 0.0)
    pot = pot_before + add
    months = int(st.get("months") or 0) + 1
    mo, full = c["min_order_sgd"], dep * share * c["max_months"] - 1e-6
    pick = next((x for x in st.get("candidates") or [] if (x.get("limit_room") or 0) >= mo), None) if pot >= mo else None
    state = {"on": True, "share": share, "pot_before": pot_before, "added": add, "spent": 0.0, "swept": 0.0,
             "months": months, "months_before": months, "ticker": None, "min_order": mo, "max_months": c["max_months"]}
    if pick:
        sgd = min(pot, pick["limit_room"])
        state.update(spent=sgd, ticker=pick["ticker"], pot_after=pot - sgd, months=0,
                     note=f"S${add:.0f} of this deposit joins S${pot_before:.0f} already saved, and the S${sgd:.0f} goes to "
                          f"{pick['ticker']}, the deepest dip that qualifies.")
        why = (f"Dip slice: {pick['ticker']} is {abs(pick['drawdown']):.0%} below its 52-week high and still above its 200-day "
               f"average, the deepest qualifying dip in the S&P 500 and Nasdaq-100. The slice holds S${pot:.0f}: this month's "
               f"{share:.0%} (S${add:.0f}) plus S${pot_before:.0f} saved from earlier months.")
        if sgd < pot - 0.5:
            why += f" Capped at S${sgd:.0f} by your limits; S${pot - sgd:.0f} stays saved."
        others = [x["ticker"] for x in st.get("candidates") or [] if x is not pick]
        why_not = ([f"Not {' / '.join(others)}: also qualify, but {pick['ticker']} is the deepest dip." ] if others else []) + [
            "The dip rule is grade C. " + evidence.slice_text(share) + " Hold it at least 12 months: the result depends on "
            "keeping the few big winners."]
        swap = stock_swap(inputs, pol, pick["ticker"], st)
        if swap:
            why += (f" You hold {swap['count']} individual stocks and your limit is {swap['cap']}, so sell one of the "
                    f"shortlisted stocks first (your choice); the slice buy can wait until you have.")
        line = {"ticker": pick["ticker"], "bucket": "sleeve", "role": "Dip slice", "sgd": sgd, "swap": swap,
                **price_line(pick["ticker"], sgd, pick.get("price"), inputs["usdsgd"], pol["fx_cost"]),
                "why": why, "why_not": why_not, "grade": "C", "checks": pick.get("checks") or []}
        return 0.0, line, state
    if pot >= full:
        state.update(swept=pot, pot_after=0.0, months=0,
                     note=f"No dip qualified while S${pot:.0f} built up over {c['max_months']} months, so it joins this "
                          f"month's {pol['core_funds']['us']} order.")
        return pot, None, state
    reason = (f"saving until it reaches S${mo:.0f}" if pot < mo else "no S&P 500 or Nasdaq-100 stock qualifies on the dip rule today")
    state.update(pot_after=pot, note=f"S${add:.0f} of this deposit is saved toward a dip buy (S${pot:.0f} saved now): {reason}. "
                                     f"If nothing qualifies by the time {c['max_months']} months have built up, it goes to "
                                     f"{pol['core_funds']['us']}.")
    return 0.0, None, state


def decide(inputs):
    """The month's plan from saved inputs: {month, deposit:{amount_sgd,...}, values:{ticker: SGD}, prices:{ticker: price},
    usdsgd, policy, sectors:{sector: look-through weight}, themes:{theme: stats}}."""
    pol, values, prices, usdsgd = inputs["policy"], inputs["values"], inputs["prices"], inputs["usdsgd"]
    t = pol["targets"]
    dep_total = inputs["deposit"]["amount_sgd"]
    swept, slice_line, slice_state = dip_slice(inputs, pol, dep_total)
    carry = float(inputs.get("carry_sgd") or 0.0)  # last month's SGX whole-unit leftover, still in cash
    dep = dep_total - slice_state["added"] + swept + carry  # the core's part of this deposit
    fxc, band, min_order = pol["fx_cost"], t["band"], pol["deposit"]["min_order_sgd"]
    tg = targets(pol)
    bv, funds = split_values(values, pol)
    ns = no_sleeve(pol)
    total = sum(bv[b] for b in CORE) if ns else sum(bv.values())  # no sleeve: weights are shares of the core funds
    after = total + dep
    alloc, gaps = allocate({b: bv[b] for b in CORE} if ns else bv, dep, tg, band, min_order)
    w_dep = {b: bv[b] / after if after else 0.0 for b in bv}
    if ns:
        w_dep["sleeve"] = 0.0
        sleeve_share = 0.0
        sleeve_note = ("Individual stocks are not capped as a group and get no share of the deposit: your policy targets "
                       f"cover the core funds only. Each stock still has the {_pct(t['stock_cap'])} single-stock limit.")
    elif w_dep["sleeve"] < t["sleeve_cap"]:
        sleeve_share = dep * t["sleeve_cap"]
        sleeve_note = (f"S${sleeve_share:.0f} of this deposit is the stock sleeve's share. No stock-pick model has passed "
                       f"the evidence test yet, so it joins the core order.")
    else:
        sleeve_share = 0.0
        sleeve_note = (f"Individual stocks are {w_dep['sleeve']:.0%} of your portfolio (counting this deposit), above your "
                       f"{_pct(t['sleeve_cap'])} sleeve limit, so no new money goes to stocks. No stock-pick model has "
                       f"passed the evidence test yet either.")
    theme = theme_paper(inputs.get("themes") or {}, pol, dep)
    # A world fund (e.g. XWR.SI) in the core slot holds ~30% outside the US, so calling its bucket "US" misleads.
    part, label = dict(PART), dict(LABELS)
    if bucket_of(pol["core_funds"]["us"]) == "world":
        part["us"], label["us"] = "core", "Core fund (world)"

    def desc(b):
        return f"{part[b][0].upper() + part[b][1:]} is {w_dep[b]:.0%} vs a {tg[b]:.0%} target"

    lines = []
    bought = {b for b, _ in alloc}
    for i, (b, sgd) in enumerate(alloc):
        fund = pol["core_funds"][b]
        whole = "your core funds" if ns else "your portfolio"
        if ns and len(alloc) == 1 and tg["exus" if b == "us" else "us"] == 0:
            why = (f"{fund} takes the whole deposit: your policy puts all of the core in {fund}"
                   f" (it is {w_dep[b]:.0%} of your core funds counting this deposit, target {tg[b]:.0%}).")
        else:
            why = (f"{fund} fills the {part[b]} part: together, the funds in it are {w_dep[b]:.0%} of {whole} counting this deposit, "
                   f"vs a {tg[b]:.0%} target ({abs(gaps[b]) * 100:.0f} points {'under' if gaps[b] >= 0 else 'over'}).")
        if len(alloc) == 2:
            why += f" Both core parts are more than {band * 100:.0f} points under, so the deposit is split by gap."
        why_not = []
        for o in CORE:
            if o not in bought:
                if tg[o] == 0:
                    why_not.append(f"Not {pol['core_funds'][o]}: your policy has no {part[o]} part (0% target).")
                else:
                    why_not.append(f"Not {pol['core_funds'][o]}: {desc(o)}, {fund} is further below "
                                   f"({w_dep[b]:.0%} vs {tg[b]:.0%}).")
        others = sorted({k for k, _ in funds[b] if k != fund})
        if others:
            why_not.append(f"Not {' / '.join(others)}: they count in the {part[b]} part; new money there goes to "
                           f"{fund}, your chosen core fund.")
        if i == 0:
            if slice_state["on"]:
                why = why.replace("takes the whole deposit", f"takes the core's S${sgd:.0f}" if not swept else
                                  f"takes S${sgd:.0f}, including S${swept:.0f} of dip-slice savings no dip used")
                if not slice_line:
                    why_not.append("No stock this month: " + slice_state["note"])
            else:
                why_not.append("No stock pick: your policy gives stocks no share of the deposit." if ns
                               else "No stock pick: " + sleeve_note[0].lower() + sleeve_note[1:])
            if theme["pick"]:
                why_not.append(f"No theme ETF: the theme tilt is on paper (grade C); this month it would pick "
                               f"{theme['pick']['etf']} ({theme['pick']['theme']}).")
        px = prices.get(fund)
        own_carry = {}
        if carry and i == 0:
            why += f" Includes S${carry:.0f} left over from the last order, which could not buy a whole unit."
            own_carry = {"carry_sgd": carry}
        lines.append({"ticker": fund, "bucket": b, "sgd": sgd, **price_line(fund, sgd, px, usdsgd, fxc), **own_carry,
                      "why": why, "why_not": why_not, "grade": "A"})

    if slice_line:
        lines.append(slice_line)
    bought_by = {b: sgd for b, sgd in alloc}
    buckets = []
    whole = sum(bv.values())
    for b in ("us", "exus", "sleeve"):
        if ns and b == "sleeve":  # stocks: shown for information, no target
            w = bv[b] / whole if whole else 0.0
            buckets.append({"key": b, "label": label[b], "value_sgd": bv[b], "weight": w, "weight_with_deposit": None,
                            "target": None, "gap": None, "after": None,
                            "funds": [{"ticker": k, "value_sgd": v, "weight": v / whole if whole else 0.0}
                                      for k, v in sorted(funds[b], key=lambda kv: -kv[1])]})
            continue
        w = bv[b] / total if total else 0.0
        buckets.append({"key": b, "label": label[b], "value_sgd": bv[b], "weight": w, "weight_with_deposit": w_dep[b],
                        "target": tg[b], "gap": tg[b] - w_dep[b], "after": (bv[b] + bought_by.get(b, 0.0)) / after if after else 0.0,
                        "funds": [{"ticker": k, "value_sgd": v, "weight": v / total if total else 0.0}
                                  for k, v in sorted(funds[b], key=lambda kv: -kv[1])]})
    lim_rows = limits(values, pol, inputs.get("sectors"), inputs.get("top_companies"))
    breached_any = any(r["breached"] for r in lim_rows)
    months = deposits_only_months({b: bv[b] for b in CORE} if ns else bv, dep, tg, band, min_order, t["sleeve_cap"])
    stock_share = bv["sleeve"] / whole if whole else 0.0
    if months == 0:
        us_only = tg["exus"] == 0 and tg["sleeve"] == 0
        if breached_any:
            deposits_only = f"Core targets are met, but a concentration or stock-count limit is breached (individual stocks are {stock_share:.0%})"
        elif ns and stock_share > 0.35:
            deposits_only = (f"All core money goes to {pol['core_funds']['us']}; individual stocks are {stock_share:.0%} of your portfolio "
                             f"(uncapped in policy, so they dilute gradually as you deposit)")
        else:
            deposits_only = (f"All new money goes to {pol['core_funds']['us']}; nothing to rebalance" if us_only
                             else "Your core funds are already within their targets; nothing to rebalance")
    elif months is not None:
        deposits_only = f"{months} months of S${dep:.0f} deposits, with no market growth"
    else:
        deposits_only = "more than 50 years"
    return {
        "month": inputs["month"], "deposit": inputs["deposit"], "usdsgd": usdsgd, "buckets": buckets, "lines": lines,
        "total_fees_sgd": sum(l["fee_sgd"] for l in lines),
        "sleeve": {"status": "uncapped" if ns else "paper", "note": slice_state["note"] if slice_state["on"] else sleeve_note,
                   "share_sgd": sleeve_share},
        "slice": slice_state,
        "theme": theme, "limits": lim_rows,
        "rebalance": {"deposits_only_months": months,
                      "deposits_only": deposits_only,
                      "trade": rebalance_trade(values, pol, prices, usdsgd, fxc)},
    }


# ---------------- backtest ----------------

def deposit_days(index, start, day):
    """First trading day on or after `day` in each month from `start`."""
    idx = index[index >= pd.Timestamp(start)]
    s = pd.Series(idx, index=idx)
    out = []
    for _, g in s.groupby([idx.year, idx.month]):
        hit = g[g.dt.day >= day]
        out.append(hit.iloc[0] if len(hit) else g.iloc[-1])
    return out


def simulate(net, raw, fx, pol, start, strategy, old_cfg=None, volume=None):
    """Monthly S$ deposits from an empty portfolio. net: after-tax total-return index (units are valued on it);
    raw: real traded prices (for the whole-share fee rule); fx: SGD per USD.
    strategy: 'engine' (gap-filling, sleeve money to core) | 'voo' | 'old' (the old 70/30 rules, core.plan.decide)."""
    dep, fxc = pol["deposit"]["amount_sgd"], pol["fx_cost"]
    sim_pol = {**pol, "targets": {**pol["targets"], "sleeve_cap": 0.0}}  # no stocks in the sim: sleeve money is core money
    tg = targets(sim_pol)
    days = deposit_days(net.index, start, pol["deposit"]["fallback_day"])
    units, adds, flows, fees = {}, [], [], 0.0
    rng = np.random.default_rng(0)
    from core.funds import UCITS_SGX
    fund = {}
    for b, default in (("us", "VOO"), ("exus", "VXUS")):
        want = pol["core_funds"][b]
        # Recently launched SGX UCITS ETFs use their underlying index fund proxy for 10-year history
        if want in net and net[want].first_valid_index() <= pd.Timestamp(start) + pd.Timedelta(days=30):
            fund[b] = want
        elif want in UCITS_SGX and UCITS_SGX[want]["backtest_proxy"] in net:
            fund[b] = UCITS_SGX[want]["backtest_proxy"]
        else:
            fund[b] = want if want in net else default
    for day in days:
        rate = float(fx.loc[day])
        px = net.loc[day]
        if strategy == "voo":
            orders = {"VOO": dep}
        elif strategy == "engine":
            bv = {b: units.get(fund[b], 0.0) * px[fund[b]] * (1.0 if fund[b].endswith(".SI") else rate) for b in CORE}
            bv["sleeve"] = 0.0
            alloc, _ = allocate(bv, dep, tg, pol["targets"]["band"], pol["deposit"]["min_order_sgd"])
            orders = {fund[b]: sgd for b, sgd in alloc}
        else:
            from core.plan import decide as old_decide
            value = {k: u * px[k] * (1.0 if k.endswith(".SI") else rate) for k, u in units.items()}
            lines, _ = old_decide(old_cfg, value, net, volume, day, rng=rng)
            orders = {}
            for ln in lines:
                orders[ln["ticker"]] = orders.get(ln["ticker"], 0.0) + ln["sgd"]
        for k, sgd in orders.items():
            if k.endswith(".SI"):
                fee = sg_fee_sgd(sgd)
                net_sgd = max(0.0, sgd - fee)
                fees += fee
                u = net_sgd / float(px[k])
            else:
                gross = sgd / rate * (1 - fxc)
                usd = max(0.0, gross - order_fee_usd(gross, float(raw.loc[day, k])))
                fees += sgd - usd * rate
                u = usd / float(px[k])
            units[k] = units.get(k, 0.0) + u
            adds.append((day, k, u))
        flows.append((day, -dep))
    held = pd.DataFrame(adds, columns=["day", "t", "u"]).pivot_table(index="day", columns="t", values="u", aggfunc="sum")
    span = net.loc[days[0]:]
    held = held.reindex(span.index).fillna(0.0).cumsum()
    fx_span = fx.loc[span.index]
    value = sum(held[c] * span[c] * (1.0 if c.endswith(".SI") else fx_span) for c in held.columns)
    paid = pd.Series(0.0, index=span.index)
    paid.loc[days] = dep
    r = ((value - paid) / value.shift(1) - 1).fillna(0.0)
    unit = (1 + r).cumprod()  # time-weighted: each deposit buys units, so it cannot dilute a drop
    final = float(value.iloc[-1])
    flows.append((span.index[-1], final))
    from core.returns import xirr
    return {"final": final, "invested": dep * len(days), "irr": xirr(flows), "fees": fees,
            "max_drawdown": float((unit / unit.cummax() - 1).min())}


def _pts(x):
    return f"{abs(x) * 100:.1f} points a year"


def conclusion(rows, all_voo=False):
    """One paragraph generated from the backtest numbers; no fixed verdict.
    all_voo: the policy is all-VOO, so its row equals the VOO row and only the old rules are worth comparing."""
    if not rows:
        return "Not enough price history to test the policy."
    r = next((x for x in rows if x["window"] == "10 years"), rows[0])
    if all_voo:
        over = f"Over {r['window']}" if r["window"][0].isdigit() else r["window"]
        text = "The policy is all-VOO, so it matches the VOO row; the old 70/30 rules are shown for comparison."
        if r.get("old_irr") is not None:
            o = r["old_irr"] - r["voo_irr"]
            orel = "about the same as" if abs(o) < 0.0005 else f"{_pts(o)} {'more' if o > 0 else 'less'} than"
            dd = r["old_dd"] - r["voo_dd"]
            drop = "a similar" if abs(dd) < 0.005 else "a smaller" if dd > 0 else "a larger"
            text += (f" {over} the old rules earned {orel} all-VOO after tax and fees, with {drop} worst drop "
                     f"({r['old_dd']:.0%} vs {r['voo_dd']:.0%}); they beat it in "
                     f"{sum(x['old_irr'] > x['voo_irr'] for x in rows if x.get('old_irr') is not None)} of {len(rows)} windows.")
        text += (f" Fees and currency costs: S${r['voo_fees']:,.0f} for all-VOO on S${r['invested']:,.0f} invested. "
                 f"Past results, one market history; not a forecast.")
        return text
    d = r["engine_irr"] - r["voo_irr"]
    rel = "about the same as" if abs(d) < 0.0005 else f"{_pts(d)} {'more' if d > 0 else 'less'} than"
    dd = r["engine_dd"] - r["voo_dd"]
    drop = "a similar" if abs(dd) < 0.005 else "a smaller" if dd > 0 else "a larger"
    over = f"Over {r['window']}" if r["window"][0].isdigit() else r["window"]
    text = (f"{over} the policy mix earned {rel} all-VOO after tax and fees, with {drop} worst drop "
            f"({r['engine_dd']:.0%} vs {r['voo_dd']:.0%}).")
    wins = sum(x["engine_irr"] > x["voo_irr"] for x in rows)
    text += f" It beat all-VOO in {wins} of {len(rows)} windows."
    if r.get("old_irr") is not None:
        o = r["old_irr"] - r["voo_irr"]
        orel = "about the same as" if abs(o) < 0.0005 else f"{_pts(o)} {'more' if o > 0 else 'less'} than"
        text += f" The old 70/30 rules earned {orel} all-VOO over the same period."
    text += (f" Fees and currency costs: S${r['engine_fees']:,.0f} for the policy mix vs S${r['voo_fees']:,.0f} for all-VOO "
             f"on S${r['invested']:,.0f} invested. Past results, one market history; not a forecast.")
    return text
