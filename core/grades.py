"""Evidence grades (PIVOT_IMPROVEMENTS 5.2/5.3): how much real money each rule may direct.
A rule earns a grade from evidence; the grade, not the rule's confidence, decides what it may do.
Includes the automatic sunset rule: after 20 judged live calls, a rule whose live average trails its
benchmark drops one grade automatically."""
import datetime as dt

MAY_DIRECT = {
    "A": "Core money",
    "B": "Money for individual stocks, within caps",
    "C": "At most 5% of a deposit",
    "D": "Nothing. Paper tracking only.",
}
GRADE_ORDER = ("A", "B", "C", "D")
SUNSET_MIN_CALLS = 20

RULES = [
    ("Gap-filling index core", "A",
     "Regular index buying: SPIVA (most active funds trail their index), Vanguard (investing at once beat phasing in "
     "68% of the time), and Pivot's own timing tests (waiting or timing the deposit did not help).",
     "Directs every deposit: the money goes to the core fund furthest below its target."),
    ("Look-through limits", "A",
     "Risk control, not a return claim: single-stock, stock-count, and sector limits counted through the funds.",
     "Checks every plan and dip buy; reports breaches. Never sells on its own."),
    ("Theme tilt (best 3-month theme)", "C",
     "Industry momentum is documented in research, but Pivot's test is one decade, eight ETFs, before tax.",
     "Paper only: the pick is recorded each month, no money goes to it until it passes a longer after-tax test."),
    ("Top-up of the strongest HOLD", "D",
     "No plan-level test: the old backtest held no stocks, so it never tested this rule.",
     "Stopped. Under your policy stocks get no share of a deposit, and no stock-pick model has passed the evidence test."),
    ("ADD (trend plus earnings beat)", "D",
     "Pivot's own test: t about 0.8. Martineau (2022) finds the earnings-drift effect gone in large stocks since 2006.",
     "Information only."),
    ("HOLD / WATCH / TRIM", "D",
     "Pivot's own test: TRIM was a coin flip.",
     "Review prompts only. No sell amounts."),
    ("Dip buys", "C",
     None,  # generated from core/slice_evidence.json, see table()
     "The dip slice of each deposit, plus extra savings, within the single-stock, stock-count and sector limits."),
    ("News catalysts", "D",
     "No test yet.",
     "Paper tracking only."),
]


def _downgrade(grade: str) -> str:
    idx = GRADE_ORDER.index(grade) if grade in GRADE_ORDER else 3
    return GRADE_ORDER[min(idx + 1, 3)]


def _live_records(live_stats: dict | None = None) -> dict:
    """Compute live judged-call counts from stored logs (and optional precomputed outcomes)."""
    from core import store
    out = dict(live_stats or {})
    if "Dip buys" not in out:
        today = dt.date.today()
        sugs = store.setting("dip_suggestions", [])
        judged = [s for s in sugs if s.get("date") and (today - dt.date.fromisoformat(s["date"])).days >= 365
                  and s.get("rule_vs_voo") is not None]
        if judged:
            avg = sum(s["rule_vs_voo"] for s in judged) / len(judged)
            beat = sum(s["rule_vs_voo"] > 0 for s in judged) / len(judged)
            out["Dip buys"] = {"judged": len(judged), "avg_vs_bench": avg, "beat_rate": beat}
        else:
            out["Dip buys"] = {"judged": 0, "avg_vs_bench": None, "beat_rate": None}
    if "News catalysts" not in out:
        flags = store.setting("catalysts", [])
        matured = [f for f in flags if f.get("matured") and f.get("excess") is not None]
        if matured:
            avg = sum(f["excess"] for f in matured) / len(matured)
            beat = sum(f["excess"] > 0 for f in matured) / len(matured)
            out["News catalysts"] = {"judged": len(matured), "avg_vs_bench": avg, "beat_rate": beat}
        else:
            out["News catalysts"] = {"judged": 0, "avg_vs_bench": None, "beat_rate": None}
    return out


def table(pol=None, live_stats=None):
    from core import evidence, policy
    pol = pol or policy.get()
    share = (pol.get("slice") or {}).get("share") or 0.0
    records = _live_records(live_stats)
    over = {"Dip buys": (f"Your dip slice ({share:.0%} of each deposit, your choice; a grade-C rule would normally get 5%), "
                         f"plus extra savings within their own monthly limit") if share else "Extra savings only, within their own monthly limit"}
    ev = {"Dip buys": evidence.slice_text(share or 0.2) + " A fundamentals ranking tested no better than a coin flip, so "
                      "fundamentals are shown on each pick as information only."}
    rows = []
    for r, base_g, e, a in RULES:
        rec = records.get(r)
        g = base_g
        sunset = False
        ev_text = ev.get(r, e)
        if rec and rec["judged"] >= SUNSET_MIN_CALLS and rec["avg_vs_bench"] is not None and rec["avg_vs_bench"] < 0:
            g = _downgrade(base_g)
            sunset = g != base_g
            if sunset:
                ev_text += (f" Automatic sunset applied: after {rec['judged']} judged live calls, average vs benchmark is "
                            f"{rec['avg_vs_bench']:+.1%}, downgrading {base_g} -> {g}.")
        elif rec and rec["judged"] > 0 and rec["avg_vs_bench"] is not None:
            ev_text += f" Live record: {rec['judged']}/{SUNSET_MIN_CALLS} judged calls ({rec['avg_vs_bench']:+.1%} avg vs benchmark)."
        rows.append({
            "rule": r, "grade": g, "base_grade": base_g, "sunset_applied": sunset,
            "live_record": rec, "evidence": ev_text,
            "may_direct": over.get(r, MAY_DIRECT[g]), "action": a,
        })
    return rows


def grade_of(rule):
    return next((row["grade"] for row in table() if row["rule"] == rule), "D")
