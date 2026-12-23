"""moomoo Singapore fees for US stock and ETF orders, in US$ including 9% GST.

Checked against all 67 real US stock/ETF orders in the account (Sep 2025 to Nov 2026):
- under one share: platform fee is 1% of the order value, cut down to the cent (at least US$0.01),
  capped at US$0.99. Matched 44 of 47 orders exactly; the rest were off by one cent;
- one share or more: flat US$0.99 platform fee (matched all 20);
- GST is 9% of the platform fee, rounded to the cent.
Not modelled, because they are a few cents: the US$0.003/share settlement fee on orders of one share
or more (US$0.03 on 10 shares), and the SEC/TAF fees on sells of one share or more (up to US$0.02 each).
"""
import math

DEFAULTS = {"fee_usd": 0.99, "fee_pct": 0.01, "gst": 0.09}


def order_fee_usd(usd: float, price: float | None, cfg: dict | None = None) -> float:
    """Fee for one order of `usd` at `price`. Unknown price is treated as a fractional order,
    which never costs more than a whole-share order of the same value."""
    c = {**DEFAULTS, **(cfg or {})}
    if usd <= 0:
        return 0.0
    whole = price is not None and price > 0 and usd / price >= 1
    pct = max(0.01, math.floor(round(c["fee_pct"] * usd * 100, 6)) / 100)
    platform = c["fee_usd"] if whole else min(c["fee_usd"], pct)
    return round(platform + round(platform * c["gst"], 2), 2)
