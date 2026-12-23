"""Turns a signal into a concrete action ("Review", "Over limit"). Caps come from the written policy;
it never gives a sell amount: the policy sells only to restore a limit, at the yearly review. Not financial advice."""
import numpy as np

from core.funds import INDEX_FUNDS, is_fund


def volatility(px):
    r = px.dropna().pct_change().dropna().iloc[-60:]
    return float(r.std() * np.sqrt(252)) if len(r) > 20 else None


REVIEW = ["What changed since you bought?", "Is the reason you bought still true?", "Is it over a size limit?"]


def suggest(signal, score, weight, vol, ticker="", stock_cap=0.25):
    over = not is_fund(ticker) and weight > stock_cap
    if over:
        checklist = ["New deposits already skip it, so its weight falls as the portfolio grows.",
                     "At the yearly review, sell only the part above the limit if it is still over."]
        if signal == "TRIM / EXIT":
            checklist.append("Its price trend also turned weak; that signal alone tested as a coin flip.")
        return {"action": "Over limit", "sell_pct": 0.0,
                "why": f"Above your {stock_cap:.0%} single-stock limit. Your policy: sell only to restore a limit, "
                       f"at the yearly review.", "checklist": checklist}
    if signal == "TRIM / EXIT":  # the backtest found TRIM a coin flip, so it asks for a review, never a sale amount
        return {"action": "Review", "sell_pct": 0.0,
                "why": "Price trend turned weak. Check whether your reason for owning it still holds; "
                       "this signal alone tested as a coin flip.", "checklist": REVIEW}
    if signal == "ADD":
        return {"action": "Add", "sell_pct": 0.0, "why": "Trend plus a fresh earnings beat. Information only: "
                                                         "this rule is unproven (grade D).", "checklist": []}
    return {"action": "Hold", "sell_pct": 0.0, "why": "Within your size limits", "checklist": []}
