"""What tax is costing: dividends received and US tax withheld (from moomoo cash flows), the expected yearly
drag per holding, and US estate-tax exposure. A Singapore holder keeps 70% of US dividends; SGX dividends are untaxed."""
import re

import pandas as pd

from core.funds import is_us_situs, withholding_rate
from core.lookthrough import info, is_fund

WITHHOLDING = 0.30
ESTATE_EXEMPTION_USD = 60_000
EXUS_FUND = "VXUS"
# moomoo cashflow_type values seen in real cash flows: 'Cash Dividend' (US, USD), 'Dividend' (SGX, SGD),
# 'Dividend Tax' and, from Sep 2026, 'NRA Withholding Tax' (US withholding)
TAX_RE = re.compile(r"Tax|Withholding", re.I)
PAREN_RE = re.compile(r"\(([A-Z0-9.\-]+)\)")  # 'QUALCOMM INC COM(QCOM) dividend, ...'
LEAD_RE = re.compile(r"^\s*([A-Z0-9.\-]+)(?:/[A-Z0-9.\-]+)?\s")  # 'VOO 0.3287 ...', 'D05 CASH ...', 'Z74/Z77 CASH ...'
NON_TICKER_PARENS = {"ETF", "ADR", "ADS", "USD", "SGD", "HKD", "COM", "ORD", "CL", "CLASS", "INC", "CORP", "LTD"}


def _ticker(remark, currency):
    remark = str(remark or "")
    matches = [m for m in PAREN_RE.findall(remark) if m not in NON_TICKER_PARENS]
    if matches:
        t = matches[-1]
    else:
        m = LEAD_RE.match(remark)
        if not m:
            return "?"
        t = m.group(1)
    return f"{t}.SI" if currency == "SGD" and not t.endswith(".SI") else t


def _kind(cashflow_type):
    t = str(cashflow_type)
    if TAX_RE.search(t) and ("Dividend" in t or "Withholding" in t):
        return "tax"
    return "div" if "Dividend" in t else None


def dividends(cf: pd.DataFrame, usdsgd: float):
    """Per year and ticker: gross dividend (native currency and USD) and US tax withheld (USD)."""
    if cf.empty:
        return []
    kind = cf["cashflow_type"].map(_kind)
    rows = cf[kind.notna()].assign(kind=kind[kind.notna()])
    if rows.empty:
        return []
    rows["ticker"] = [_ticker(r, c) for r, c in zip(rows["cashflow_remark"], rows["currency"])]
    rows["year"] = rows["clearing_date"].astype(str).str[:4]
    out = {}
    for _, r in rows.iterrows():
        k = (r["year"], r["ticker"])
        x = out.setdefault(k, {"year": int(r["year"]), "ticker": r["ticker"], "currency": r["currency"], "gross": 0.0,
                               "gross_usd": 0.0, "withheld_usd": 0.0})
        amt = float(r["cashflow_amount"])
        to_usd = 1 / usdsgd if r["currency"] == "SGD" else 1.0
        if r["kind"] == "tax":
            x["withheld_usd"] += -amt * to_usd
        else:
            x["gross"] += amt
            x["gross_usd"] += amt * to_usd
    return sorted(out.values(), key=lambda x: (-x["year"], -x["gross_usd"]))


def dividend_yield(ticker):
    """Forward/12-month yield as a fraction. Yahoo's `dividendYield` is in percent (1.07 = 1.07%), `yield` (funds)
    and `trailingAnnualDividendYield` are fractions."""
    i = info(ticker)
    if i.get("yield") is not None:
        return float(i["yield"])
    if i.get("dividendYield") is not None:
        return float(i["dividendYield"]) / 100
    if i.get("trailingAnnualDividendYield") is not None:
        return float(i["trailingAnnualDividendYield"])
    return None


def drag(positions):
    """Expected yearly cost of US dividend withholding per holding: yield x effective withholding rate.
    Accounts for Ireland-domiciled SGX UCITS ETFs (15% internal US withholding via underlying index yield)."""
    rows, total = [], sum(float(p["value_sgd"]) for p in positions if p.get("value_sgd"))
    for p in sorted(positions, key=lambda p: -(p.get("value_sgd") or 0)):
        t, v = p["code"], float(p.get("value_sgd") or 0)
        rate, proxy, basis = withholding_rate(t)
        y = dividend_yield(proxy) if proxy else dividend_yield(t)
        d = (y or 0.0) * rate
        rows.append({"ticker": t, "yield": y, "withholding": rate, "drag_pct": d, "drag_sgd_year": d * v, "value_sgd": v,
                     "fund": is_fund(t), "basis": basis})
    port = sum(r["drag_sgd_year"] for r in rows) / total if total else 0.0
    exus_y = dividend_yield(EXUS_FUND)
    return rows, port, (exus_y or 0.0) * WITHHOLDING, exus_y


def estate(positions, usdsgd):
    us = sum(float(p["value_sgd"]) for p in positions if p.get("value_sgd") and is_us_situs(p["code"])) / usdsgd
    return {"us_situs_usd": us, "exemption_usd": ESTATE_EXEMPTION_USD, "share": us / ESTATE_EXEMPTION_USD,
            "note": "US-domiciled stocks and US-listed ETFs (like VOO/QQQ) can count as US-situs assets for US estate tax "
                    "(first US$60,000 exempt for non-residents; up to 40% above). SGX-listed Ireland UCITS ETFs (like XUS.SI / XWR.SI) "
                    "and non-US companies are generally excluded. Information only: confirm with a tax professional."}
