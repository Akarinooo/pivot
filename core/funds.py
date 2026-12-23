"""Single source of truth for fund recognition, region/tax classification, and share-class equivalence.

Replaces the fragmented fund lists previously duplicated across engine, lookthrough, plan, sizing and taxes.
Supports US-listed ETFs, SGX-listed local ETFs, and SGX Ireland-domiciled UCITS ETFs (XUS.SI, XWR.SI, EUS.SI, XND.SI).
"""

# Same economic company across dual-class shares (used for look-through, cooldowns and concentration caps).
SAME_COMPANY = {
    "GOOG": "GOOGL",
    "BRK-A": "BRK-B",
    "FOX": "FOXA",
    "NWS": "NWSA",
}

# SGX-listed Ireland-domiciled accumulating UCITS ETFs (launched 13 Oct 2026 on SGX, tradable in SGD on moomoo).
# Because they accumulate dividends internally, Yahoo reports yield=0.0; underlying_yield_proxy supplies the
# index's live yield so Pivot can estimate the 15% Ireland-US treaty dividend withholding drag accurately.
UCITS_SGX = {
    "XUS.SI": {
        "name": "Xtrackers S&P 500 UCITS ETF (SGD)",
        "bucket": "us",
        "region": {"us": 1.0, "exus": 0.0},
        "domicile": "IE",
        "us_withholding": 0.15,
        "us_situs": False,
        "yield_proxy": "VOO",
        "risk_proxy": ["VOO", "SPY"],
        "backtest_proxy": "VOO",
    },
    "EUS.SI": {
        "name": "Xtrackers S&P 500 Equal Weight UCITS ETF (SGD)",
        "bucket": "us",
        "region": {"us": 1.0, "exus": 0.0},
        "domicile": "IE",
        "us_withholding": 0.15,
        "us_situs": False,
        "yield_proxy": "RSP",
        "risk_proxy": ["RSP", "SPY"],
        "backtest_proxy": "RSP",
    },
    "XND.SI": {
        "name": "Xtrackers Nasdaq 100 UCITS ETF (SGD)",
        "bucket": "us",
        "region": {"us": 1.0, "exus": 0.0},
        "domicile": "IE",
        "us_withholding": 0.15,
        "us_situs": False,
        "yield_proxy": "QQQ",
        "risk_proxy": ["QQQ"],
        "backtest_proxy": "QQQ",
    },
    "XWR.SI": {
        "name": "Xtrackers MSCI World UCITS ETF (SGD)",
        "bucket": "world",
        "region": {"us": 0.70, "exus": 0.30},  # MSCI World developed-market US share (~70%)
        "domicile": "IE",
        "us_withholding": 0.15,  # applies to the ~70% US slice inside the fund
        "us_situs": False,
        "yield_proxy": "URTH",
        "risk_proxy": ["URTH", "VT", "SPY"],
        "backtest_proxy": "URTH",
    },
}

# US-domiciled ETFs cross-listed on SGX (still US-situs for estate tax and 30% US withholding).
US_DOMICILED_SGX = {"S27.SI", "O87.SI"}

# Major non-US corporations listed on US exchanges (ADRs / foreign-incorporated): generally non-US-situs for IRC 2104.
# Information only; confirm with a tax professional.
NON_US_LISTED_ON_US = {
    "TSM", "ASML", "SHOP", "ARM", "MELI", "PDD", "ACN", "LIN", "NVO", "SE",
    "BABA", "JD", "BIDU", "GRAB", "SPOT", "SONY", "SAP", "UL", "AZN", "NVS",
    "SNY", "TTE", "SHEL", "BP", "RIO", "BHP", "HSBC", "RY", "TD", "BN",
    "CNI", "CP", "TRI", "STLA", "RACE", "FERG", "CRH", "AON", "CB", "ETN",
    "TT", "JCI", "MDT", "STE", "NXPI", "ONON", "NU", "TEVA", "GFS", "CCEP",
}

US_FUNDS = {
    "VOO", "SPY", "IVV", "VTI", "SPLG", "QQQ", "QQQM", "RSP", "SCHB", "SCHX", "ITOT", "VV", "MGC", "DIA", "IWM", "IWB",
    "VUG", "VTV", "SCHD", "VIG", "VYM", "VGT", "XLK", "XLF", "XLE", "XLV", "XLU", "XLP", "XLY", "XLI", "XLB", "XLRE",
    "XLC", "SMH", "SOXX", "IGV", "CIBR", "WCLD", "SKYY", "HACK", "BOTZ", "ICLN", "KRE", "XBI", "IBB", "ITA", "PAVE",
    "SCHG", "QUAL", "MTUM", "VLUE", "USMV", "SGOV", "BIL", "SHV", "TLT", "IEF", "BND", "AGG", "GLD", "IAU", "GLDM",
    "XUS.SI", "EUS.SI", "XND.SI", "S27.SI",
}

EXUS_FUNDS = {
    "VXUS", "VEU", "VEA", "VWO", "IXUS", "IEFA", "IEMG", "EFA", "EEM", "ACWX", "SPDW", "SPEM", "VGK", "VPL",
    "EWJ", "EWS", "INDA", "MCHI", "FXI", "ES3.SI", "G3B.SI", "CLR.SI", "CFA.SI", "MBH.SI", "A35.SI",
}

WORLD_FUNDS = {"VT", "ACWI", "URTH", "XWR.SI", "VWRA.L", "IWDA.L", "ISAC.L"}

INDEX_FUNDS = {
    "VOO", "SPY", "IVV", "VTI", "VT", "SPLG", "QQQ", "QQQM", "RSP", "VXUS", "VEU", "VEA", "IXUS",
    "ACWI", "URTH", "ES3.SI", "G3B.SI", "XUS.SI", "XWR.SI", "EUS.SI", "XND.SI", "S27.SI",
}

EXUS_WORDS = ("Foreign", "Emerging", "Europe", "Japan", "China", "Pacific", "India", "Latin", "Asia", "ex-US", "Intl", "Singapore")
WORLD_SPLIT = {"us": 0.62, "exus": 0.38}


def canonical_company(ticker: str) -> str:
    t = str(ticker or "").strip().upper()
    return SAME_COMPANY.get(t, t)


def known_bucket(ticker: str) -> str | None:
    """Fast bucket lookup from known lists ('world' | 'us' | 'exus'), or None if not in the known fund lists."""
    t = str(ticker or "").strip().upper()
    if t in UCITS_SGX:
        return UCITS_SGX[t]["bucket"]
    if t in WORLD_FUNDS:
        return "world"
    if t in US_FUNDS:
        return "us"
    if t in EXUS_FUNDS:
        return "exus"
    return None


def bucket_of(ticker: str, allow_yahoo: bool = False) -> str:
    """'world' | 'us' | 'exus' | 'sleeve'. When allow_yahoo=True, unknown ETFs are classified by Yahoo category
    instead of falling into 'sleeve' (individual stocks)."""
    b = known_bucket(ticker)
    if b is not None:
        return b
    if allow_yahoo:
        from core.lookthrough import info
        i = info(ticker)
        if i.get("quoteType") == "ETF":
            cat = (i.get("category") or "").lower()
            if "world" in cat or "global" in cat:
                return "world"
            if ticker.upper().endswith(".SI") or any(w.lower() in cat for w in EXUS_WORDS):
                return "exus"
            return "us"
    return "sleeve"


def is_fund(ticker: str, allow_yahoo: bool = False) -> bool:
    return bucket_of(ticker, allow_yahoo=allow_yahoo) != "sleeve"


def region_of(ticker: str) -> dict[str, float]:
    """{'us': share, 'exus': share} based on underlying holdings/domicile rather than exchange suffix alone."""
    t = str(ticker or "").strip().upper()
    if t in UCITS_SGX:
        return dict(UCITS_SGX[t]["region"])
    if t in US_DOMICILED_SGX:
        return {"us": 1.0, "exus": 0.0}
    if t in WORLD_FUNDS:
        return dict(WORLD_SPLIT)
    if t in EXUS_FUNDS:
        return {"us": 0.0, "exus": 1.0}
    if t in US_FUNDS:
        return {"us": 1.0, "exus": 0.0}
    if t.endswith(".SI"):
        return {"us": 0.0, "exus": 1.0}
    from core.lookthrough import info
    i = info(t)
    if i.get("quoteType") == "ETF":
        cat = i.get("category") or ""
        if "World" in cat or "Global" in cat:
            return dict(WORLD_SPLIT)
        if any(w.lower() in cat.lower() for w in EXUS_WORDS):
            return {"us": 0.0, "exus": 1.0}
    return {"us": 1.0, "exus": 0.0}


def is_us_situs(ticker: str) -> bool:
    """Whether holding is likely US-situs for US estate tax (IRC 2104). Informational only."""
    t = str(ticker or "").strip().upper()
    if t in UCITS_SGX:
        return False
    if t in US_DOMICILED_SGX:
        return True
    if t.endswith(".SI") or t.endswith(".L") or t.endswith(".HK"):
        return False
    if t in NON_US_LISTED_ON_US:
        return False
    return True


def withholding_rate(ticker: str) -> tuple[float, str | None, str]:
    """(effective US withholding rate on total yield, yield_proxy ticker or None, explanation)."""
    t = str(ticker or "").strip().upper()
    if t in UCITS_SGX:
        meta = UCITS_SGX[t]
        eff = meta["us_withholding"] * meta["region"]["us"]
        return eff, meta["yield_proxy"], f"Ireland UCITS ({meta['us_withholding']:.0%} internal US tax on {meta['region']['us']:.0%} US share)"
    if t in US_DOMICILED_SGX:
        return 0.30, None, "US-domiciled ETF cross-listed on SGX (30% US withholding)"
    if t.endswith(".SI"):
        return 0.0, None, "Singapore-listed equity/ETF (0% dividend withholding)"
    if t in NON_US_LISTED_ON_US:
        return 0.0, None, "Foreign issuer listed on US exchange (non-US dividend withholding varies by home country)"
    return 0.30, None, "US-listed security (30% US dividend withholding for Singapore residents)"
