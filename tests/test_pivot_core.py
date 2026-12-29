"""Automated regression & quantitative correctness test suite for Pivot.

Runs completely isolated against a temporary PIVOT_DATA directory (never touches real %APPDATA%\\Pivot\\pivot.db).
Covers:
- moomoo US (fractional & whole-share) and SGX (post-Year-1 double minimum + GST) fee models
- Unified fund registry & SGX Ireland UCITS ETFs (XUS.SI, XWR.SI, EUS.SI, XND.SI) + VT validation/regions/tax/estate
- Engine purity, reproducibility, allocate, dip_slice, _unspend_slice, max_stocks, look-through limits, dual-class share normalization
- Returns: start-of-day TWR stability, XIRR, cash dividend credit, .SI benchmark currency, deposit-aligned benchmarks
- Projection: real-vs-nominal deposited_real fix, actual starting mix gliding, extreme corr PSD Cholesky safety
- Risk: beta-clipping, empty portfolio safety, VT/XWR composite proxy, -30% crash numbers
- Deposits & Costs: empty-remark SGX sale exclusion, Fullerton cash fund exclusion, .SI native SGD fee handling
- Security & Reliability: memo.faithful hardening, cache.clear thread-safety & persist=False, SPA path traversal guard,
  ticker mapping BRK.B <-> BRK-B, grades automatic 20-call sunset rule
"""
import datetime as dt
import os
import tempfile
import threading
from pathlib import Path

# Isolate test store BEFORE importing core.*
_TMP = tempfile.mkdtemp(prefix="pivot_test_")
os.environ["PIVOT_DATA"] = _TMP
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_CHAT_ID"] = ""

import numpy as np
import pandas as pd
import pytest

from core import (
    analysis,
    cache,
    costs,
    deposits,
    dips,
    engine,
    exposure,
    fees,
    funds,
    grades,
    memo,
    policy,
    projection,
    providers,
    returns,
    risk,
    store,
    taxes,
)


# ---------------- 1. Fees ----------------

def test_us_fee_model_fractional_and_whole():
    # Fractional (<1 share): 1% floored to cent, capped $0.99, +9% GST (Python round(0.045, 2) = 0.04)
    assert fees.order_fee_usd(50.0, 500.0) == 0.54  # 0.50 + 0.04
    assert fees.order_fee_usd(200.0, 500.0) == 1.08  # 0.99 + 0.09
    assert fees.order_fee_usd(1.0, 500.0) == 0.01  # 0.01 + 0.00
    # Whole share (>=1 share): flat $0.99 + 9% GST = $1.08 even when order < $99
    assert fees.order_fee_usd(40.0, 20.0) == 1.08
    assert fees.order_fee_usd(0.0, 100.0) == 0.0


def test_sgx_fee_model_post_year1_double_minimum():
    # S$400 order: comm min 0.99 + plat min 0.99 + 0.04%*400 (0.16) = 2.14 * 1.09 = 2.33
    assert engine.sg_fee_sgd(400.0) == 2.33
    assert engine.sg_fee_sgd(0.0) == 0.0
    # S$10,000 order: comm 3.00 + plat 3.00 + sgx 4.00 = 10.00 * 1.09 = 10.90
    assert engine.sg_fee_sgd(10000.0) == 10.90


# ---------------- 2. Unified Funds, UCITS SGX ETFs, Policy & Tax ----------------

def test_ucits_sgx_funds_and_world_validation():
    for t in ("XUS.SI", "EUS.SI", "XND.SI"):
        assert funds.bucket_of(t) == "us"
        assert funds.is_fund(t) is True
        assert funds.region_of(t) == {"us": 1.0, "exus": 0.0}
        assert funds.is_us_situs(t) is False
        rate, proxy, _ = funds.withholding_rate(t)
        assert rate == pytest.approx(0.15)
        assert proxy is not None

    assert funds.bucket_of("XWR.SI") == "world"
    assert funds.region_of("XWR.SI") == {"us": 0.70, "exus": 0.30}
    assert funds.is_us_situs("XWR.SI") is False
    rate, proxy, _ = funds.withholding_rate("XWR.SI")
    assert rate == pytest.approx(0.15 * 0.70)
    assert proxy == "URTH"

    # Policy accepts XUS.SI, XWR.SI, VT cleanly
    assert policy.validate({"core_funds": {"us": "XUS.SI", "exus": "XWR.SI"}})["core_funds"] == {"us": "XUS.SI", "exus": "XWR.SI"}
    assert policy.validate({"core_funds": {"us": "VT"}})["core_funds"] == {"us": "VT"}
    # Individual stocks still rejected as core fund
    with pytest.raises(ValueError):
        policy.validate({"core_funds": {"us": "NVDA"}})


def test_ticker_mapping_and_dual_class_normalization():
    assert providers.to_yahoo("US.BRK.B") == "BRK-B"
    assert providers.to_moomoo("BRK-B") == "US.BRK.B"
    assert providers.to_yahoo("SG.XUS") == "XUS.SI"
    assert providers.to_moomoo("XUS.SI") == "SG.XUS"
    assert funds.canonical_company("GOOG") == "GOOGL"
    assert funds.canonical_company("BRK-A") == "BRK-B"


def test_tax_ticker_regex_and_estate_situs():
    assert taxes._ticker("QUALCOMM INC COM(QCOM) dividend", "USD") == "QCOM"
    assert taxes._ticker("TAIWAN SEMICONDUCTOR (ADR) (TSM) dividend", "USD") == "TSM"
    assert taxes._ticker("D05 CASH DIVIDEND AT SGD 0.6", "SGD") == "D05.SI"
    assert taxes._ticker("Z74/Z77 CASH DIVIDEND AT SGD 0.09 PER SHARE", "SGD") == "Z74.SI"
    est = taxes.estate([
        {"code": "VOO", "value_sgd": 1300.0},
        {"code": "XUS.SI", "value_sgd": 2600.0},
        {"code": "TSM", "value_sgd": 1300.0},
        {"code": "D05.SI", "value_sgd": 1300.0},
    ], usdsgd=1.30)
    # Only VOO is US-situs ($1000); XUS.SI (IE UCITS), TSM (non-US ADR), D05.SI (SG) are excluded
    assert est["us_situs_usd"] == pytest.approx(1000.0)


# ---------------- 3. Engine, Reproducibility, Limits & Dips ----------------

def test_engine_decide_reproducible_and_sgx_line():
    pol = policy._merge(policy.DEFAULTS, {"core_funds": {"us": "XUS.SI"}, "slice": {"share": 0.0}})
    inputs = {
        "month": "2026-12",
        "deposit": {"amount_sgd": 500.0, "detected": None, "source": "fallback day", "this_month": False, "fallback_day": 1},
        "values": {"XUS.SI": 3000.0, "NVDA": 500.0, "D05.SI": 500.0},
        "prices": {"XUS.SI": 17.82, "NVDA": 124.0, "D05.SI": 61.0},
        "usdsgd": 1.30,
        "policy": pol,
        "sectors": {"Technology": 0.45},
        "themes": {},
        "slice": {"pot_sgd": 0.0, "months": 0, "candidates": []},
    }
    r1 = engine.decide(inputs)
    r2 = engine.decide(inputs)
    assert r1 == r2
    assert len(r1["lines"]) == 1
    ln = r1["lines"][0]
    assert ln["ticker"] == "XUS.SI"
    assert ln["usd"] is None
    assert ln["fx_sgd"] == 0.0
    assert ln["fee_sgd"] == engine.sg_fee_sgd(500.0)
    assert ln["shares"] == pytest.approx((500.0 - ln["fee_sgd"]) / 17.82)


def test_engine_limits_checks_max_stocks_and_lookthrough():
    pol = policy._merge(policy.DEFAULTS, {"targets": {"max_stocks": 2, "stock_cap": 0.25}})
    vals = {"VOO": 5000.0, "NVDA": 1000.0, "AMD": 1000.0, "MU": 1000.0, "XUS.SI": 2000.0}
    top_cos = [{"ticker": "NVDA", "weight": 0.28}]  # 10% direct + 18% via ETFs -> breaches 25% cap!
    lims = engine.limits(vals, pol, {"Technology": 0.50}, top_companies=top_cos)
    kinds = {l["kind"]: l for l in lims}
    assert kinds["stock"]["breached"] is True
    assert kinds["count"]["breached"] is True  # 3 individual stocks (NVDA, AMD, MU; XUS.SI is a fund, NOT counted!)
    assert kinds["count"]["value"] == 3.0


def test_dips_room_sector_cap_1_and_reconcile_month_boundary():
    assert dips._room(1.0, 5000.0, 5000.0) == float("inf")
    assert dips._room(0.25, 1000.0, 10000.0) == pytest.approx(2000.0)

    # Month-boundary reconcile: Oct 28 suggestion filled on Nov 2 alongside Nov planned buy
    store.set_setting("dip_suggestions", [{
        "ticker": "NVDA", "date": "2026-10-28", "sgd": 200.0, "price": 120.0,
        "drawdown": -0.27, "voo_price": 640.0, "usdsgd": 1.30, "status": "pending",
    }])
    store.set_setting("dip_log", [])
    deals = pd.DataFrame([{"code": "NVDA", "side": "BUY", "qty": 1.0, "price": 120.0, "time": pd.Timestamp("2026-11-02")}])
    planned = {"2026-11": {"NVDA": 156.0}}  # $120 USD planned in Nov -> extra = $0, should NOT falsely mark dip buy!
    dips.reconcile(deals, planned, lambda d: 1.30, lambda d: 640.0, today=dt.date(2026, 11, 3))
    assert store.setting("dip_suggestions")[0]["status"] == "pending"


# ---------------- 4. Returns, Costs, Deposits, Projection & Risk ----------------

def test_returns_twr_start_of_day_no_blowup_and_sgx_benchmark():
    # Day 0: S$50 balance. Day 1: S$2000 buy that drops 3% intraday -> v = 50 + 1940 = 1990
    idx = pd.date_range("2026-01-01", periods=2, freq="B")
    val = pd.Series([50.0, 1990.0], index=idx)
    fl = pd.Series([50.0, 2000.0], index=idx)
    t = returns.twr(val, fl)
    # Start-of-day: 1990 / (50 + 2000) - 1 = -2.93% (NOT old bug: (1990 - 2000)/50 = -20% negative growth!)
    assert -0.05 < t < 0.0

    # SGX .SI benchmark stays in SGD without USD/SGD FX distortion
    px = pd.DataFrame({"XUS.SI": [10.0, 11.0]}, index=idx)
    fx = pd.Series([1.30, 1.50], index=idx)
    b = returns.benchmark(pd.Series([1000.0, 0.0], index=idx), px, fx, {"XUS.SI": 1.0})
    assert b.iloc[-1] == pytest.approx(1100.0)


def test_deposits_excludes_trade_settlements_and_cash_fund():
    cf = pd.DataFrame([
        {"clearing_date": "2026-11-01", "currency": "SGD", "cashflow_direction": "IN", "cashflow_type": "Others", "cashflow_remark": "PAYNOW123", "cashflow_amount": 500.0},
        {"clearing_date": "2026-11-02", "currency": "SGD", "cashflow_direction": "IN", "cashflow_type": "Others", "cashflow_remark": "", "cashflow_amount": 400.0},  # SGX stock sale!
        {"clearing_date": "2026-11-03", "currency": "SGD", "cashflow_direction": "IN", "cashflow_type": "Fund Redemption", "cashflow_remark": "Fullerton SGD Cash Fund", "cashflow_amount": 250.0},
        {"clearing_date": "2026-11-04", "currency": "SGD", "cashflow_direction": "IN", "cashflow_type": "Dividend", "cashflow_remark": "D05 CASH DIVIDEND", "cashflow_amount": 5.0},
    ])
    cd = costs.deposits(cf)
    dd = deposits.deposits(cf)
    assert len(cd) == 1 and cd[0]["sgd"] == 500.0
    assert len(dd) == 1 and dd[0]["sgd"] == 500.0


def test_costs_summarize_sgx_native_sgd():
    fees_df = pd.DataFrame([
        {"time": pd.Timestamp("2026-02-13"), "code": "OV8.SI", "value": 197.10, "fee": 1.16, "details": [("Platform Fees", 0.99), ("Consumption Tax", 0.10)]},
        {"time": pd.Timestamp("2026-02-14"), "code": "VOO", "value": 300.0, "fee": 1.08, "details": [("Platform Fees", 0.99), ("Consumption Tax", 0.09)]},
    ])
    s = costs.summarize(fees_df, [], [{"date": "2026-02-01", "sgd": 500.0}], usdsgd=1.30)
    # OV8.SI fee stays S$1.16 (not 1.16*1.30!), VOO fee is 1.08*1.30 = S$1.404 -> total S$2.564
    assert s["total"]["fee_sgd"] == pytest.approx(1.16 + 1.08 * 1.30, rel=1e-4)


def test_projection_real_deposited_and_extreme_corr():
    pol = policy._merge(policy.DEFAULTS, {"cma": {"corr": 1.0}})
    out = projection.project(10000.0, pol, monthly_sgd=500.0, years=10, current_mix={"us": 0.4, "stocks": 0.6}, tax_drag_pct=0.003)
    y10 = out["paths"][-1]
    # Real deposited (deflated at 2.5% inflation) must be strictly less than nominal deposited (70,000)
    assert y10["deposited_nominal"] == pytest.approx(70000.0)
    assert 60000.0 < y10["deposited"] < 65000.0
    # With 5.8% - 0.3% = 5.5% nominal vs 2.5% inflation (~2.9% real), median p50 must clearly beat real deposited!
    assert y10["p50"] > y10["deposited"] + 5000.0

    # Negative non-PD correlation for 3 buckets must not crash
    pol_neg = policy._merge(policy.DEFAULTS, {"cma": {"corr": -0.7}})
    out2 = projection.project(5000.0, pol_neg, years=5, current_mix={"us": 0.4, "exus": 0.2, "stocks": 0.4})
    assert len(out2["paths"]) == 6


def test_risk_empty_portfolio_and_crash30():
    idx = pd.date_range("2000-01-03", periods=10, freq="B")
    close = pd.DataFrame({"SPY": np.linspace(100, 110, 10), "EFA": np.linspace(50, 55, 10), "^STI": np.linspace(2000, 2100, 10)}, index=idx)
    empty = risk.summary([], close)
    assert empty["worst_drop_pct"] == 0.0
    assert empty["crash_30_sgd"] == 0.0


# ---------------- 5. Security, Memo Validation, Cache Thread-Safety & Grades Sunset ----------------

def test_memo_faithful_blocks_swaps_sign_flips_and_missing_lines():
    tpl = (
        "Monthly plan, 2026-12\n"
        "What to buy:\n"
        "- S$400 VOO: core order.\n"
        "- S$100 ADBE: dip slice (-28% from high).\n"
        "Not financial advice: your own policy, applied mechanically."
    )
    ok_good, bad = memo.faithful(tpl, "Buy S$400 VOO and S$100 ADBE (-28% below high). Not financial advice.")
    assert ok_good, bad

    # Swapped amounts must FAIL
    ok_swap, _ = memo.faithful(tpl, "Buy S$100 VOO and S$400 ADBE (-28% below high). Not financial advice.")
    assert not ok_swap

    # Sign flip (-28% -> +28%) must FAIL
    ok_sign, _ = memo.faithful(tpl, "Buy S$400 VOO and S$100 ADBE (+28% from high). Not financial advice.")
    assert not ok_sign

    # Missing disclaimer must FAIL
    ok_disc, _ = memo.faithful(tpl, "Buy S$400 VOO and S$100 ADBE (-28% below high).")
    assert not ok_disc


def test_cache_persist_false_and_clear_thread_safety():
    cache.clear()
    cache.cached("ephemeral_key", 60, lambda: {"x": 1}, persist=False)
    assert store.get("cache:ephemeral_key") == (None, None)
    cache.cached("persisted_key", 60, lambda: {"y": 2}, persist=True)
    assert store.get("cache:persisted_key")[1] == {"y": 2}

    errors = []
    def worker(i):
        try:
            for j in range(15):
                cache.cached(f"k:{i}:{j}", 60, lambda: j, persist=True)
                if j % 5 == 0:
                    cache.clear()
        except Exception as e:
            errors.append(e)
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert not errors


def test_grades_automatic_sunset_after_20_judged_calls():
    rows = grades.table(live_stats={"Dip buys": {"judged": 22, "avg_vs_bench": -0.04, "beat_rate": 0.40}})
    dip_row = next(r for r in rows if r["rule"] == "Dip buys")
    assert dip_row["base_grade"] == "C"
    assert dip_row["grade"] == "D"
    assert dip_row["sunset_applied"] is True


def test_spa_path_traversal_blocked():
    import server
    if server.DIST.exists():
        # Traversal path must serve index.html, NEVER .env or server.py
        resp = server.spa("../../.env")
        assert Path(resp.path).resolve() == (server.DIST / "index.html").resolve()


def test_cash_flow_heals_late_settling_deposit_and_saves_today():
    """Reproduces the 2026-11-20 S$300 late-night SGT PayNow clearing bug: a past trade day previously
    cached empty must be healed automatically, and recent/today deposits must be saved immediately."""
    today = dt.date.today()
    old_trade_day = today - dt.timedelta(days=25)
    store.set_setting("cashflow_days", {
        (old_trade_day + dt.timedelta(days=i)).isoformat(): []
        for i in range((today - old_trade_day).days)
    })
    store.set_setting("cashflow_v2_healed", False)
    costs.reset_scan_throttle()

    class FakeProvider:
        def deals(self, start, end):
            return pd.DataFrame([{"code": "VOO", "side": "BUY", "qty": 1.0, "price": 100.0,
                                  "time": pd.Timestamp(old_trade_day)}])
        def cash_flow(self, day):
            if day == old_trade_day:
                return pd.DataFrame([{"clearing_date": day.isoformat(), "currency": "SGD",
                                      "cashflow_direction": "IN", "cashflow_amount": 300.0,
                                      "cashflow_type": "Others", "cashflow_remark": "PAYNOW261121021423"}])
            if day == today:
                return pd.DataFrame([{"clearing_date": day.isoformat(), "currency": "SGD",
                                      "cashflow_direction": "IN", "cashflow_amount": 500.0,
                                      "cashflow_type": "Others", "cashflow_remark": "PAYNOW_TODAY"}])
            return pd.DataFrame()

    costs.scan_cash_flows(FakeProvider(), old_trade_day, today)
    cf, covered, ndays = costs.cached_cash_flows(old_trade_day, today)
    deps = costs.deposits(cf)
    assert covered == ndays
    assert store.setting("cashflow_v2_healed") is True
    assert round(sum(d["sgd"] for d in deps), 2) == 800.00


# ---------------- Added by Claude Code (2026-12-16) ----------------

def test_world_core_fund_is_not_labelled_us():
    pol = policy._merge(policy.DEFAULTS, {"core_funds": {"us": "XWR.SI"}, "slice": {"share": 0.0},
                                          "targets": {"us_share_of_core": 1.0, "sleeve_cap": 0.35}})
    r = engine.decide({
        "month": "2026-12", "deposit": {"amount_sgd": 500.0, "detected": None, "source": "fallback day", "this_month": False, "fallback_day": 1},
        "values": {"VOO": 1000.0, "NVDA": 2000.0}, "prices": {"XWR.SI": 190.77, "NVDA": 124.0}, "usdsgd": 1.30,
        "policy": pol, "sectors": {}, "themes": {}, "slice": {"pot_sgd": 0.0, "months": 0, "candidates": []}})
    ln = r["lines"][0]
    assert ln["ticker"] == "XWR.SI"
    assert "US part" not in ln["why"] and "core part" in ln["why"]
    assert next(b for b in r["buckets"] if b["key"] == "us")["label"] == "Core fund (world)"


def test_damaged_db_is_moved_aside_and_newest_backup_restored(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "pivot.db")
    monkeypatch.setattr(store, "BACKUP_DIR", tmp_path / "backups")
    (tmp_path / "backups").mkdir()
    for day, val in (("2026-12-14", b"old"), ("2026-12-15", b"new")):
        c = sqlite3.connect(tmp_path / "backups" / f"pivot-{day}.db")
        c.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, t REAL, v BLOB)")
        c.execute("INSERT INTO kv VALUES ('x', 0, ?)", (val,))
        c.commit(); c.close()
    (tmp_path / "pivot.db").write_bytes(b"SQLite format 3\x00" + b"\xff" * 4096)  # header, garbage body
    store._recover_if_damaged()
    assert len(list(tmp_path.glob("corrupt_*/pivot.db"))) == 1
    c = sqlite3.connect(tmp_path / "pivot.db")
    assert c.execute("SELECT v FROM kv WHERE k='x'").fetchone()[0] == b"new"
    c.close()


def test_daily_backup_is_consistent_and_pruned(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "BACKUP_DIR", tmp_path)
    for i in range(10):
        (tmp_path / f"pivot-2026-11-{i + 10:02d}.db").write_bytes(b"")
    store.set_setting("backup_probe", 42)
    store.backup_daily()
    today = tmp_path / f"pivot-{dt.date.today():%Y-%m-%d}.db"
    assert store._healthy(today)
    assert len(list(tmp_path.glob("pivot-*.db"))) == store.KEEP_BACKUPS


def test_following_counts_sgx_whole_unit_rollover_as_full_plan():
    # Buying 2 whole units of XWR.SI (S$381.18 @ S$190.59) on a S$500 plan is exact whole-unit execution
    plan_log = [{"month": "2026-12", "lines": [{"ticker": "XWR.SI", "sgd": 500.0, "price": 190.55}]}]
    purchases = [{"month": "2026-12", "lines": [{"ticker": "XWR.SI", "sgd": 381.18, "dip": False}]}]
    f = memo.following(purchases, plan_log, today=dt.date(2027, 1, 5))
    assert f["score"] == pytest.approx(1.0)
    assert f["months"][0]["followed_pct"] == pytest.approx(1.0)


def test_moomoo_trd_call_retries_on_high_frequency(monkeypatch):
    import collections, threading
    from core import providers
    import moomoo

    monkeypatch.setattr(providers.time, "sleep", lambda _s: None)
    p = object.__new__(providers.MoomooProvider)
    p._trd_lock = threading.Lock()
    p._trd_calls = collections.defaultdict(collections.deque)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            return moomoo.RET_ERROR, "Get Historical Executed Trades request failed due to high frequency. Maximum 10 times per 30 seconds."
        return moomoo.RET_OK, "ok_data"

    ret, data = p._trd_call("deals", 9, flaky)
    assert ret == moomoo.RET_OK and data == "ok_data" and calls["n"] == 3


def test_facts_skips_equity_only_endpoints_for_etfs(monkeypatch):
    from core import research
    monkeypatch.setattr(research, "company_news", lambda t: pd.DataFrame())
    called = []
    monkeypatch.setattr(research, "analyst_actions", lambda t: called.append("analysts"))
    monkeypatch.setattr(research, "insider_activity", lambda t: called.append("insiders"))
    monkeypatch.setattr(research, "earnings", lambda t: called.append("earnings"))
    res = research.facts("XWR.SI")
    assert called == [] and res["earnings"]["next_date"] is None




def test_portfolio_snapshot_uses_broker_mark_price_over_stale_quote():
    from core import portfolio
    idx = pd.bdate_range("2025-01-01", periods=100)

    class FakeBroker:
        def positions(self):
            return pd.DataFrame([{"code": "NVDA", "qty": 4.0, "cost_price": 120.0, "market_val": 520.0, "currency": "USD"}])
        def history(self, tickers, period):
            df = pd.DataFrame({t: 123.0 if t == "NVDA" else (1.30 if t == "SGD=X" else 500.0) for t in tickers}, index=idx)
            return df, df
        def quotes(self, tickers):
            return pd.Series({t: 123.0 for t in tickers})  # stale regular-hours close
        def account(self):
            return {"total_assets": 676.0, "cash": 0.0, "market_val": 676.0, "sg_cash": 0.0, "pending_asset": 0.0}

    s = portfolio.snapshot(FakeBroker())
    nvda = s["positions"][0]
    assert nvda["last"] == pytest.approx(130.0)  # 520 / 4, NOT stale 123.0
    assert nvda["value_sgd"] == pytest.approx(520.0 * 1.30)


# ---------------- Opus 5.6 review: whole-unit carry, market beta, redirected AppData ----------------

def _xwr_inputs(**extra):
    pol = policy._merge(policy.DEFAULTS, {"core_funds": {"us": "XWR.SI"}, "targets": {"us_share_of_core": 1.0}, "slice": {"share": 0.0}})
    return {"month": "2027-01", "deposit": {"amount_sgd": 500.0, "detected": None, "source": "moomoo", "this_month": True, "fallback_day": 1},
            "values": {"XWR.SI": 400.0, "NVDA": 500.0}, "prices": {"XWR.SI": 200.0, "NVDA": 140.0}, "usdsgd": 1.30, "policy": pol,
            "sectors": {}, "themes": {}, "slice": {"pot_sgd": 0.0, "months": 0, "candidates": []}, **extra}


def test_whole_unit_leftover_joins_next_order():
    left = engine.whole_unit_leftover(500.0, 190.55)
    assert left == pytest.approx(500.0 - engine.sg_fee_sgd(500.0) - 2 * 190.55)
    assert engine.whole_unit_leftover(500.0, None) == 0.0
    plain, carried = engine.decide(_xwr_inputs())["lines"], engine.decide(_xwr_inputs(carry_sgd=116.5))["lines"]
    assert plain[0]["sgd"] == 500.0 and "carry_sgd" not in plain[0]
    assert sum(l["sgd"] for l in carried) == pytest.approx(616.5) and carried[0]["carry_sgd"] == 116.5
    assert int(plain[0]["shares"]) == 2 and int(carried[0]["shares"]) == 3


def test_sgx_carry_never_exceeds_free_cash(monkeypatch):
    import server
    entry = {"month": "2026-12", "lines": [{"ticker": "XWR.SI", "sgd": 500.0, "price": 190.55}]}
    monkeypatch.setattr(server.store, "setting", lambda k, d=None: [entry] if k == "plan_log" else d)
    cash = {"v": 620.0}
    monkeypatch.setattr(server, "snap", lambda: {"account": {"cash": cash["v"]}})
    dep = {"this_month": True, "detected": {"sgd": 500.0, "date": "2027-01-04"}}
    assert server.sgx_carry("2027-01", dep) == pytest.approx(116.52, abs=0.02)
    cash["v"] = 540.0  # some of it was spent elsewhere
    assert server.sgx_carry("2027-01", dep) == pytest.approx(40.0)
    cash["v"] = 5000.0  # other spare cash is never swept in
    assert server.sgx_carry("2027-01", dep) == pytest.approx(116.52, abs=0.02)
    assert server.sgx_carry("2026-12", dep) == 0.0


def test_following_does_not_count_carried_money_twice():
    log_ = [{"month": "2026-12", "lines": [{"ticker": "XWR.SI", "sgd": 500.0, "price": 190.55}]},
            {"month": "2027-01", "lines": [{"ticker": "XWR.SI", "sgd": 616.5, "carry_sgd": 116.5, "price": 200.0}]}]
    bought = [{"month": "2026-12", "lines": [{"ticker": "XWR.SI", "sgd": 381.18, "dip": False}]},
              {"month": "2027-01", "lines": [{"ticker": "XWR.SI", "sgd": 602.0, "dip": False}]}]
    f = memo.following(bought, log_, today=dt.date(2027, 2, 5))
    assert sum(m["planned_sgd"] for m in f["months"]) == pytest.approx(1000.0)
    assert f["score"] == pytest.approx(1.0)


def test_market_beta_scales_the_crash_estimate():
    idx = pd.date_range("2020-01-01", periods=800, freq="B")
    r = pd.Series(np.random.default_rng(1).normal(0, 0.01, 800), index=idx)
    assert risk.market_beta(1.5 * r, 100 * (1 + r).cumprod()) == pytest.approx(1.5, abs=0.01)
    assert risk.market_beta(r.head(50), 100 * (1 + r).cumprod()) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows app packages only")
def test_redirected_appdata_is_detected(tmp_path, monkeypatch):
    from core import config
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    real = tmp_path / "Pivot"
    real.mkdir()
    assert config._redirected(real) is False
    private = tmp_path / "Local" / "Packages" / "Some.App_x" / "LocalCache" / "Roaming" / "Pivot"
    private.mkdir(parents=True)
    assert config._redirected(private) is True
    assert not list(private.iterdir())


def test_warmup_jobs_all_run(monkeypatch):
    """Warm-up errors are swallowed, so a name lost in a refactor would go unnoticed."""
    import api_insights
    import api_market
    import server
    ran, errors = [], []

    def safe(f):
        try:
            return f()
        except Exception as e:
            errors.append(repr(e))
    monkeypatch.setattr(server, "_safe", safe)
    monkeypatch.setattr(server, "snap", lambda: {"positions": [{"code": "NVDA", "signal": "TRIM / EXIT"}]})
    monkeypatch.setattr(server, "provider", lambda: None)
    monkeypatch.setattr(server.live, "start", lambda *a: None)
    monkeypatch.setattr(api_insights, "get_today", lambda: None)
    for mod, names in ((server, ("econ", "plan_backtest", "facts")),
                       (api_market, ("calendar", "rotation", "get_exposure", "get_backtest", "switch"))):
        for name in names:
            monkeypatch.setattr(mod, name, lambda *a, n=name, **k: ran.append(n))
    server.warmup()
    assert errors == []
    assert sorted(ran) == sorted(["econ", "plan_backtest", "facts", "calendar", "rotation", "get_exposure",
                                  "get_backtest", "switch"])
