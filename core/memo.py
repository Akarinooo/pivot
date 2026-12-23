"""Monthly decision memo (PIVOT_IMPROVEMENTS 6) and the "did I follow my plan" record.
The memo is built from the plan's computed numbers only. Claude may reword it, never add to it."""
import datetime as dt
import math
import re
import logging

from core.engine import LIMIT_POLICY, sg_fee_sgd

log = logging.getLogger("pivot.memo")

SYSTEM = (
    "You rewrite a monthly investing memo in plain English for the account owner. Use ONLY the numbers and facts in "
    "the memo you are given. Do not add facts, forecasts, advice or opinions. Keep every amount, percentage, ticker and "
    "date exactly as written. Short sentences, no jargon, SGD amounts first. Keep the same sections. At most 220 words. "
    "End with one line: 'Not financial advice.'"
)


def _money(x):
    return f"S${x:,.0f}"


def build(plan, prev=None, purchases_month=None, crash_plan=None):
    """plan: the /api/plan payload (or a saved log entry's output). prev: last month's plan-log entry (old entries have
    only lines). purchases_month: last month's row from /api/purchases. Returns the memo as structured facts."""
    lines = plan.get("lines", [])
    buy = [{"ticker": l["ticker"], "sgd": l["sgd"], "why": l.get("why", ""), "grade": l.get("grade")} for l in lines]
    theme = (plan.get("theme") or {}).get("why")
    rejected = [w for l in lines for w in l.get("why_not", []) if not (theme and w.startswith("No theme ETF"))]
    changes = []
    if prev:
        prev_lines = ", ".join(f"{_money(l['sgd'])} {l['ticker']}" for l in prev.get("lines", []))
        changes.append(f"Last month's plan ({prev['month']}): {prev_lines}.")
        before = {b["key"]: b["weight"] for b in (prev.get("output") or {}).get("buckets", [])}
        for b in plan.get("buckets", []):
            if b["key"] in before:
                changes.append(f"{b['label']}: {b['weight']:.0%} of your portfolio, was {before[b['key']]:.0%}.")
    if purchases_month:
        regular = purchases_month.get("regular_sgd") or 0.0
        changes.append(f"In {purchases_month['month']} your regular buys came to {_money(regular)} (dip buys not counted).")
    limits = [l["why"].replace(LIMIT_POLICY, "") for l in plan.get("limits", []) if l.get("breached")]
    reb = plan.get("rebalance") or {}
    dep = plan.get("deposit") or {}
    return {
        "month": plan.get("month"), "deposit_sgd": dep.get("amount_sgd"),
        "deposit_seen": dep.get("detected") if dep.get("this_month") else None, "buy": buy,
        "fees_sgd": plan.get("total_fees_sgd"), "changes": changes, "rejected": rejected,
        "theme": theme, "sleeve": (plan.get("sleeve") or {}).get("note"),
        "limits": limits, "deposits_only": reb.get("deposits_only"),
        "crash_plan": crash_plan,
    }


def render(m):
    """Plain-text memo from the structured facts (the template, and the fallback when Claude is not available)."""
    out = [f"Monthly plan, {m['month']}"]
    if m.get("deposit_sgd"):
        seen = m.get("deposit_seen")
        src = f" (your policy amount; moomoo shows a deposit of {_money(seen['sgd'])} on {seen['date']})" if seen else ""
        out.append(f"Deposit: {_money(m['deposit_sgd'])}{src}.")
    out.append("What to buy:")
    out += [f"- {_money(b['sgd'])} {b['ticker']}" + (f": {b['why']}" if b["why"] else "") for b in m["buy"]] or ["- Nothing this month."]
    if m.get("fees_sgd") is not None:
        out.append(f"Fees and currency cost: about S${m['fees_sgd']:.2f}.")
    if m["changes"]:
        out.append("Since last month:")
        out += [f"- {c}" for c in m["changes"]]
    if m["rejected"] or m.get("theme"):
        out.append("Considered and not chosen:")
        out += [f"- {r}" for r in m["rejected"]]
        if m.get("theme"):
            out.append(f"- Theme tilt: {m['theme']}")
    if m["limits"]:
        out.append("Limits:")
        out += [f"- {l}" for l in m["limits"]]
        out.append("- " + LIMIT_POLICY.strip().replace("avoids it", "avoids them"))
        if m.get("deposits_only"):
            out.append(f"- Back within your targets by deposits alone: {m['deposits_only']}.")
    if m.get("crash_plan"):
        out.append(f"Crash plan: {m['crash_plan']}")
    out.append("Not financial advice: your own policy, applied mechanically.")
    return "\n".join(out)


def rewrite(text):
    """Claude rewrites the template in plain English from its numbers only; None if declined or unavailable."""
    from core import ai
    from core.config import CLAUDE_MODEL
    if not ai.available():
        return None
    resp = ai._create(model=CLAUDE_MODEL, max_tokens=1500, system=SYSTEM, output_config={"effort": "low"},
                      messages=[{"role": "user", "content": f"Memo:\n{text}"}])
    if resp.stop_reason == "refusal":
        return None
    return "".join(b.text for b in resp.content if b.type == "text").strip() or None


_NUM = re.compile(r"(?<![A-Za-z0-9])[+-]?\d+(?:[.,]\d+)*")
_TICK = re.compile(r"\b[A-Z][A-Z0-9]{0,5}(?:-[A-Z])?(?:\.SI)?\b")
_BUY_LINE = re.compile(r"-\s*S\$([\d,]+)\s+([A-Z][A-Z0-9.\-]{0,10})\b")
_PLAIN = {
    "A", "B", "C", "D", "I", "OK", "US", "USD", "SGD", "SG", "AI", "ETF", "ETFS", "FX", "CPI", "GDP", "SGT",
    "TL", "DR", "NOTE", "PS", "IRAS", "MAS", "FOMC", "PCE", "NYSE", "RSI", "PE", "ROE", "SGX", "UCITS", "GST",
    "USD", "S", "NO", "NOT", "IN", "ON", "BY", "TO", "OF", "OR", "IF", "AT", "IT", "IS", "AS", "AM", "PM",
}


def faithful(template, text):
    """The rewrite may reword, never add, flip signs, drop orders/disclaimer, or swap ticker-amount pairs."""
    norm = lambda x: x.replace(",", "")
    nums = {norm(n) for n in _NUM.findall(template)}
    # Also allow unsigned form of any positive-prefixed number, but never allow flipping '-' to '+' or vice versa
    nums |= {n.lstrip("+") for n in nums if n.startswith("+")}
    bad = [n for n in _NUM.findall(text) if norm(n) not in nums]
    ticks = set(_TICK.findall(template))
    bad += [t for t in _TICK.findall(text) if t not in ticks and t not in _PLAIN]
    # Every buy line's (amount, ticker) pair from the template must appear together in close proximity
    # (without swapping amounts across tickers on the same line)
    for amt, tick in _BUY_LINE.findall(template):
        amt_n = norm(amt)
        t_esc = re.escape(tick)
        # Match "S$400 ... VOO" or "VOO ... S$400" within 28 chars without another S$ amount in between
        pat = re.compile(
            rf"(?:S\${amt_n}(?!\d)[^$\n]{{0,28}}\b{t_esc}\b|\b{t_esc}\b[^$\n]{{0,28}}S\${amt_n}(?!\d))"
        )
        if not pat.search(norm(text)):
            bad.append(f"missing_order:{tick}:S${amt}")
    if "not financial advice" in template.lower() and "not financial advice" not in text.lower():
        bad.append("missing_disclaimer")
    return not bad, bad


def write(m):
    """Adds `template`, `text` and `source` ('ai' or 'template') to the memo."""
    template = render(m)
    text, source = template, "template"
    try:
        ai_text = rewrite(template)
        ok, bad = faithful(template, ai_text) if ai_text else (False, [])
        if ai_text and ok:
            text, source = ai_text, "ai"
        elif ai_text:
            log.warning("memo rewrite rejected, it added %s; sending the template", bad[:5])
    except Exception as e:
        log.warning("memo rewrite failed: %s", e)
    return {**m, "template": template, "text": text, "source": source,
            "generated": dt.datetime.now().isoformat(timespec="seconds")}


def _line_kept(line, got_sgd):
    """How much of a planned line counts as followed. For SGX whole-unit tickers (.SI), buying the full executable
    whole-unit count (with unavoidable rollover cash left below 1 unit) counts as following the full planned amount."""
    want = float(line["sgd"])
    if got_sgd <= 0 or want <= 0:
        return 0.0
    if line["ticker"].endswith(".SI") and line.get("price") and line["price"] > 0:
        px = float(line["price"])
        units = math.floor(max(0.0, want - sg_fee_sgd(want)) / px)
        if units >= 1 and got_sgd >= 0.95 * (units * px):
            return want
    return min(got_sgd, want)


def following(purchases, plan_log, today=None):
    """How much of each month's planned money went where the plan said. A planned line counts up to its planned
    amount; dip buys and other picks do not count. The current month is shown but left out of the score."""
    month_now = (today or dt.date.today()).strftime("%Y-%m")
    bought = {}
    for p in purchases or []:
        b = bought.setdefault(p["month"], {})
        for l in p.get("lines", []):
            if not l.get("dip"):
                b[l["ticker"]] = b.get(l["ticker"], 0.0) + (l.get("sgd") or 0.0)
    months, plan_sum, kept_sum = [], 0.0, 0.0
    for e in sorted(plan_log or [], key=lambda e: e["month"], reverse=True):
        # money carried over from the previous plan was already counted there
        new = {id(l): 1 - (l.get("carry_sgd") or 0.0) / l["sgd"] if l["sgd"] else 1.0 for l in e["lines"]}
        planned = sum(l["sgd"] * new[id(l)] for l in e["lines"])
        got = bought.get(e["month"], {})
        kept = sum(_line_kept(l, got.get(l["ticker"], 0.0)) * new[id(l)] for l in e["lines"])
        pending = e["month"] == month_now
        months.append({"month": e["month"], "planned_sgd": planned, "as_planned_sgd": kept,
                       "followed_pct": kept / planned if planned else None, "pending": pending})
        if not pending:
            plan_sum += planned
            kept_sum += kept
    return {"months": months, "score": kept_sum / plan_sum if plan_sum else None}
