"""The dip slice's test result, loaded from core/slice_evidence.json (made by research/dip_slice). Every sentence the
app shows about the slice is generated here, so the screens cannot disagree."""
import json
from pathlib import Path

from core.config import BUNDLE_DIR

_PATH = Path(BUNDLE_DIR) / "core" / "slice_evidence.json"


def data():
    return json.loads(_PATH.read_text(encoding="utf-8"))


def _rng(vals):
    lo, hi = min(vals), max(vals)
    f = lambda v: f"{v:+.1f}"
    return f"{f(lo)} to {f(hi)}" if abs(hi - lo) >= 0.05 else f(lo)


def slice_text(share):
    """One paragraph: the tested result nearest to `share` (a fraction of the deposit), then the per-buy reality."""
    d = data()
    tested = {float(k): v for k, v in d["by_share"].items()}
    near = min(tested, key=lambda k: abs(k - share))
    r = tested[near]
    pb = d["per_buy_12m"]
    size = f"a {near:.0%} slice" + ("" if abs(near - share) < 1e-9 else f" (your {share:.0%} was not tested; this is the nearest)")
    return (f"Pivot's test ({d['universe']}, {d['period']}, fees and dividend tax): {size} ended "
            f"{_rng(r['excess_pts'].values())} points a year vs all-VOO, depending on the start year, but only thanks to a few "
            f"huge winners: without the top 5 it was {_rng(r['without_top5_pts'].values())} points. The typical single buy "
            f"lagged VOO after 12 months (median {pb['median']:+.1%}, {pb['beat']:.0%} beat it, worst tenth {pb['worst10']:+.0%}).")


def dip_stats():
    """For the dip panels: the per-buy result and the source."""
    d = data()
    return {**d["per_buy_12m"], "universe": d["universe"], "period": d["period"], "text":
            f"Test of {d['per_buy_12m']['n']} dip buys ({d['universe']}, {d['period']}), 12 months later vs the same money in VOO: "
            f"median {d['per_buy_12m']['median']:+.1%}, {d['per_buy_12m']['beat']:.0%} beat VOO, worst tenth "
            f"{d['per_buy_12m']['worst10']:+.0%}, best tenth {d['per_buy_12m']['best10']:+.0%}. A few big winners carry the average; "
            f"most single buys lag. Only use money you will not need."}
