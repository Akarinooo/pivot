"""Am I on track? A Monte Carlo projection of today's value plus the monthly deposit to the horizon, using
published forward return assumptions (not the last decade), shown as poor / middle / good in today's dollars.

Accounts for:
- Real purchasing power on BOTH the simulated paths and the "Money you put in" benchmark line (apples-to-apples).
- The user's actual starting holdings mix (US core, Ex-US core, individual stocks) gliding toward future deposit
  allocations (including any active dip slice) rather than assuming 100% index volatility on day 1.
- Optional estimated dividend withholding drag deducted from nominal expected return.
"""
import numpy as np

PATHS = 2000
SEED = 7


def _psd_factor(corr: np.ndarray) -> np.ndarray:
    """Cholesky factor with eigenvalue-clipped PSD fallback so extreme corr (e.g. 1.0 or -0.6) never crashes."""
    try:
        return np.linalg.cholesky(corr)
    except np.linalg.LinAlgError:
        vals, vecs = np.linalg.eigh(corr)
        vals = np.clip(vals, 0.0, None)
        return vecs @ np.diag(np.sqrt(vals))


def mix(policy):
    """New-money allocation mix: uses the actual dip-slice share for single stocks (individual stocks get 0% of
    new deposits when slice.share == 0) and look-through regions for world ETFs like XWR.SI / VT."""
    from core.funds import region_of
    t = policy["targets"]
    cf = policy["core_funds"]
    stock_share = min(0.8, float((policy.get("slice") or {}).get("share") or 0.0))
    core = 1.0 - stock_share
    us_w = core * float(t["us_share_of_core"])
    ex_w = core * (1.0 - float(t["us_share_of_core"]))
    r_us = region_of(cf["us"])
    r_ex = region_of(cf["exus"])
    w = {
        "us": us_w * r_us["us"] + ex_w * r_ex["us"],
        "exus": us_w * r_us["exus"] + ex_w * r_ex["exus"],
        "stocks": stock_share,
    }
    return {k: v for k, v in w.items() if v > 0}


def actual_mix(positions, policy):
    """Current portfolio weight across {us, exus, stocks} from live positions."""
    from core.funds import bucket_of, region_of
    tot = {"us": 0.0, "exus": 0.0, "stocks": 0.0}
    for p in positions or []:
        v = float(p.get("value_sgd") or 0)
        if v <= 0:
            continue
        t = p["code"]
        b = bucket_of(t)
        if b == "sleeve":
            tot["stocks"] += v
        else:
            r = region_of(t)
            tot["us"] += v * r["us"]
            tot["exus"] += v * r["exus"]
    s = sum(tot.values())
    if s <= 0:
        return mix(policy)
    return {k: v / s for k, v in tot.items() if v > 0}


def project(today_value, policy, monthly_sgd=None, years=None, paths=PATHS, seed=SEED,
            current_mix=None, tax_drag_pct=0.0):
    cma = policy["cma"]
    years = int(years or policy["profile"].get("horizon_years") or 10)
    monthly_sgd = float(policy["deposit"]["amount_sgd"] if monthly_sgd is None else monthly_sgd)
    target = policy["profile"].get("target_sgd")
    dep_mix = mix(policy)
    start_mix = {k: v for k, v in (current_mix or dep_mix).items() if v > 0}
    if not start_mix:
        start_mix = dep_mix
    keys = sorted(set(dep_mix) | set(start_mix))
    w_start = np.array([start_mix.get(k, 0.0) for k in keys], dtype=float)
    w_start = w_start / (w_start.sum() or 1.0)
    w_dep = np.array([dep_mix.get(k, 0.0) for k in keys], dtype=float)
    w_dep = w_dep / (w_dep.sum() or 1.0)

    # Deduct Singapore dividend tax drag from nominal expected returns (capped so return stays realistic)
    drag = max(0.0, float(tax_drag_pct or 0.0))
    ret = np.array([cma[k] - drag for k in keys], dtype=float)
    vol = np.array([cma[f"vol_{k}"] for k in keys], dtype=float)
    corr = np.full((len(keys), len(keys)), float(cma["corr"]), dtype=float)
    np.fill_diagonal(corr, 1.0)
    chol = _psd_factor(corr)

    # Match each asset's lognormal median compound growth to its stated geometric return without
    # artificially inflating volatile single-stock arithmetic mean via monthly rebalancing.
    sd_m = vol / np.sqrt(12)
    mu_m = np.log1p(ret) / 12

    rng = np.random.default_rng(seed)
    n = years * 12
    # Track bucket values independently per path so existing holdings glide naturally as new deposits arrive
    buckets = np.outer(np.full(paths, float(today_value)), w_start)
    yearly = [buckets.sum(axis=1).copy()]
    infl = float(cma["inflation"])
    dep_real_cum = [float(today_value)]
    real_acc = float(today_value)
    for m in range(1, n + 1):
        z = rng.standard_normal((paths, len(keys))) @ chol.T
        growth = np.exp(mu_m + sd_m * z)
        buckets = buckets * growth + monthly_sgd * w_dep
        real_acc += monthly_sgd / ((1 + infl) ** (m / 12))
        if m % 12 == 0:
            yearly.append(buckets.sum(axis=1).copy())
            dep_real_cum.append(real_acc)

    out = []
    for y, v in enumerate(yearly):
        real = v / (1 + infl) ** y
        p10, p50, p90 = np.percentile(real, [10, 50, 90])
        out.append({
            "year": y,
            "p10": float(p10), "p50": float(p50), "p90": float(p90),
            "deposited": float(dep_real_cum[y]),  # real today's dollars: same scale as p10/p50/p90
            "deposited_nominal": float(today_value + monthly_sgd * 12 * y),
        })
    final_real = yearly[-1] / (1 + infl) ** years
    # Report headline expected return on the starting/blended mix
    exp_nominal = float(w_dep @ ret)
    return {
        "years": years, "today_value": float(today_value), "monthly_sgd": monthly_sgd, "target_sgd": target,
        "paths": out,
        "prob_reach_target": float((final_real >= float(target)).mean()) if target else None,
        "assumptions": {
            "source": cma.get("source", "policy return assumptions"),
            "mix": {k: float(w_dep[i]) for i, k in enumerate(keys)},
            "start_mix": {k: float(w_start[i]) for i, k in enumerate(keys)},
            "returns": {k: float(ret[i]) for i, k in enumerate(keys)},
            "vols": {k: float(vol[i]) for i, k in enumerate(keys)},
            "corr": float(cma["corr"]), "inflation": infl, "tax_drag_pct": drag,
            "expected_return": exp_nominal,
            "expected_real_return": (1 + exp_nominal) / (1 + infl) - 1,
            "method": f"{paths:,} simulated paths, monthly steps, lognormal returns, fixed seed {seed}. "
                      "Starts from your current holdings mix and adds monthly deposits according to your policy "
                      "(including any active dip slice), with no forced selling. Both the range and 'Money you put in' "
                      "are in today's dollars (deflated by inflation), after estimated dividend withholding drag.",
        },
    }
