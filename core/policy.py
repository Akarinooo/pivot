"""The user's written investment policy: goal, limits, deposit rules and return assumptions.
Saved choices are merged over DEFAULTS, so new keys get a sensible value without a migration."""
import copy
import datetime as dt

from core.store import set_setting, setting

DEFAULTS = {
    "profile": {"goal": "Long-term wealth", "horizon_years": 10, "target_sgd": None, "max_loss_sgd": None,
                "emergency_fund_ok": None, "set_on": None},
    # sleeve_cap None: no stock sleeve (stocks are not capped as a group, and get no share of a deposit)
    "targets": {"us_share_of_core": 1.0, "sleeve_cap": None, "stock_cap": 0.25, "sector_cap": 0.60, "band": 0.05,
                "max_stocks": 12},  # most individual stocks held; a new one at the cap comes with a sell shortlist
    "core_funds": {"us": "VOO", "exus": "VXUS"},
    "deposit": {"amount_sgd": 500.0, "detect_from_moomoo": True, "fallback_day": 1, "min_order_sgd": 50.0},
    "theme_tilt": {"mode": "paper", "max_share_of_deposit": 0.05},
    "dips": {"in_sleeve": False},  # True: dip buys count against the sleeve cap; False: only their own monthly S$ cap
    # dip slice: this share of each deposit is saved toward a dip buy; spent when the pot reaches min_order_sgd and a
    # stock qualifies on the dip rule, else swept to the core fund once max_months of shares have built up (share 0 = off).
    # Evidence: core/slice_evidence.json (research/dip_slice).
    "slice": {"share": 0.20, "min_order_sgd": 200.0, "max_months": 3},
    "crash_plan": "If the portfolio falls 30%, I keep depositing and change nothing.",
    "sell_rule": "Only to restore a limit, at the yearly review. Never on a price signal.",
    "review_date": None,
    "cma": {"source": "Vanguard 2027 outlook (10-yr, nominal, Dec 2026)", "us": 0.058, "exus": 0.061, "stocks": 0.058,
            "inflation": 0.025, "vol_us": 0.16, "vol_exus": 0.17, "vol_stocks": 0.30, "corr": 0.8},
    "fx_cost": 0.0045,
}

# what each key may hold: ("num", lo, hi) | ("int", lo, hi) | ("bool",) | ("str", maxlen) | ("enum", options) | ("date",)
# | ("ticker",); a trailing "null" allows None
SCHEMA = {
    "profile": {"goal": ("str", 200), "horizon_years": ("int", 1, 80), "target_sgd": ("num", 0, 1e9, "null"),
                "max_loss_sgd": ("num", 0, 1e9, "null"), "emergency_fund_ok": ("bool", "null"), "set_on": ("date", "null")},
    "targets": {"us_share_of_core": ("num", 0.5, 1), "sleeve_cap": ("num", 0.05, 0.5, "null"), "stock_cap": ("num", 0, 0.25),
                "sector_cap": ("num", 0.1, 1), "band": ("num", 0.01, 0.2),
                "max_stocks": ("int", 1, 60, "null")},
    "core_funds": {"us": ("ticker",), "exus": ("ticker",)},
    "deposit": {"amount_sgd": ("num", 0, 100000), "detect_from_moomoo": ("bool",), "fallback_day": ("int", 1, 28),
                "min_order_sgd": ("num", 0, 10000)},
    "theme_tilt": {"mode": ("enum", ("paper", "off")), "max_share_of_deposit": ("num", 0, 0.05)},
    "dips": {"in_sleeve": ("bool",)},
    "slice": {"share": ("num", 0, 0.5), "min_order_sgd": ("num", 50, 5000), "max_months": ("int", 1, 12)},
    "crash_plan": ("str", 500), "sell_rule": ("str", 500), "review_date": ("date", "null"),
    "cma": {"source": ("str", 200), "us": ("num", -0.2, 0.3), "exus": ("num", -0.2, 0.3), "stocks": ("num", -0.2, 0.3),
            "inflation": ("num", -0.05, 0.2), "vol_us": ("num", 0, 1), "vol_exus": ("num", 0, 1), "vol_stocks": ("num", 0, 2),
            "corr": ("num", -1, 1)},
    "fx_cost": ("num", 0, 0.05),
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = {**out[k], **v} if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def _check(path, rule, v):
    """Returns the cleaned value or raises ValueError with a plain-English reason."""
    kind, *args = rule
    if v is None:
        if "null" in args:
            return None
        raise ValueError(f"{path} cannot be empty")
    if kind in ("num", "int"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{path} must be a number")
        if not args[0] <= v <= args[1]:
            raise ValueError(f"{path} must be between {args[0]} and {args[1]}")
        if kind == "int" and v != int(v):
            raise ValueError(f"{path} must be a whole number")
        return int(v) if kind == "int" else float(v)
    if kind == "bool":
        if not isinstance(v, bool):
            raise ValueError(f"{path} must be true or false")
        return v
    if kind == "str":
        if not isinstance(v, str) or len(v) > args[0]:
            raise ValueError(f"{path} must be text of at most {args[0]} characters")
        return v
    if kind == "enum":
        if v not in args[0]:
            raise ValueError(f"{path} must be one of {', '.join(args[0])}")
        return v
    if kind == "date":
        try:
            return dt.date.fromisoformat(str(v)).isoformat()
        except ValueError:
            raise ValueError(f"{path} must be a date like 2026-12-31")
    if kind == "ticker":
        if not isinstance(v, str) or not 1 <= len(v.strip()) <= 12:
            raise ValueError(f"{path} must be a ticker")
        return v.strip().upper()
    raise ValueError(f"{path}: unknown rule")


def validate(partial: dict):
    """Cleans a partial policy; unknown keys or out-of-range values raise ValueError."""
    if not isinstance(partial, dict):
        raise ValueError("Policy must be an object")
    out = {}
    for k, v in partial.items():
        if k not in SCHEMA:
            raise ValueError(f"Unknown policy key: {k}")
        rule = SCHEMA[k]
        if isinstance(rule, dict):
            if not isinstance(v, dict):
                raise ValueError(f"{k} must be an object")
            bad = [s for s in v if s not in rule]
            if bad:
                raise ValueError(f"Unknown policy key: {k}.{bad[0]}")
            out[k] = {s: _check(f"{k}.{s}", rule[s], x) for s, x in v.items()}
        else:
            out[k] = _check(k, rule, v)
    from core.funds import bucket_of  # the core funds must sit in the bucket they fill (world funds like VT / XWR.SI work as core too)
    for side in ("us", "exus"):
        t = out.get("core_funds", {}).get(side)
        if not t:
            continue
        b = bucket_of(t)
        if b != side and b != "world":
            raise ValueError(f"core_funds.{side}: {t} is not a known {'US' if side == 'us' else 'rest-of-world'} or global index fund")
    return out


def get():
    return _merge(DEFAULTS, setting("policy", {}))


def preview(partial: dict):
    """The policy as it would be after `partial`, without saving."""
    return _merge(get(), validate(partial))


def save(partial: dict):
    """Validates and merges `partial` into the saved policy (one level deep for sections); returns the full policy."""
    set_setting("policy", _merge(setting("policy", {}), validate(partial)))
    return get()
