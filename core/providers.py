"""Data providers: moomoo (via local OpenD) first, yfinance as fallback.
Read-only by design: no order-placing functions are exposed."""
import collections
import threading
import time

import pandas as pd
import yfinance as yf

from core.config import DATA_DIR

try:  # keep yfinance's timezone cache inside Pivot's data folder (deferred from core.config for fast startup)
    _yf_cache = DATA_DIR / "yf-cache"
    _yf_cache.mkdir(parents=True, exist_ok=True)
    yf.set_tz_cache_location(str(_yf_cache))
except Exception:
    pass

SAMPLE_PORTFOLIO = pd.DataFrame([
    {"code": "NVDA", "qty": 20, "cost_price": 110.0},
    {"code": "MSFT", "qty": 10, "cost_price": 400.0},
    {"code": "CRM", "qty": 15, "cost_price": 270.0},
    {"code": "PLTR", "qty": 40, "cost_price": 60.0},
])


def to_yahoo(code):
    """moomoo code -> Yahoo ticker: US.NVDA -> NVDA, US.BRK.B -> BRK-B, SG.D05 -> D05.SI"""
    market, sym = code.split(".", 1)
    if market == "SG":
        return f"{sym}.SI"
    if market == "US" and "." in sym:
        return sym.replace(".", "-")
    return sym


def to_moomoo(ticker):
    t = ticker.upper()
    if t.endswith(".SI"):
        return f"SG.{t[:-3]}"
    if "-" in t:
        return f"US.{t.replace('-', '.')}"
    return f"US.{t}"


_yf_lock = threading.Lock()


def _extract_field(df, field, tickers):
    f = df[field] if field in df else pd.DataFrame()
    return f.to_frame(tickers[0]) if isinstance(f, pd.Series) else f


def download(tickers, period):
    """yf.download shares global state and corrupts results when called from several threads at once,
    so downloads run one at a time. Retries any SQLite-locked dropped tickers sequentially (threads=False)."""
    tickers = list(dict.fromkeys(tickers))
    with _yf_lock:
        df = yf.download(tickers, period=period, auto_adjust=True, progress=False, threads=True)
        close = _extract_field(df, "Close", tickers)
        vol = _extract_field(df, "Volume", tickers)
        missing = [t for t in tickers if t not in close or not close[t].notna().any()]
        if missing and len(missing) < len(tickers):
            # Retry only dropped tickers with threads=False to avoid yfinance tkr-tz.db SQLite lock contention
            df2 = yf.download(missing, period=period, auto_adjust=True, progress=False, threads=False)
            c2, v2 = _extract_field(df2, "Close", missing), _extract_field(df2, "Volume", missing)
            for t in missing:
                if t in c2 and c2[t].notna().any():
                    close = close.reindex(close.index.union(c2.index))
                    close[t] = c2[t]
                if t in v2 and v2[t].notna().any():
                    vol = vol.reindex(vol.index.union(v2.index))
                    vol[t] = v2[t]
    got = [t for t in tickers if t in close and close[t].notna().any()]
    if len(got) < max(1, len(tickers) // 2):
        raise RuntimeError(f"Yahoo returned data for only {len(got)}/{len(tickers)} tickers")
    return close, vol


def history_net(tickers, period, withholding=0.30, with_price=False, rates=None):
    """Total-return index after dividend tax: each cash dividend is reinvested at (1 - withholding) on its ex-date,
    because a Singapore holder keeps only 70% of US dividends. SGX listings have no withholding.
    Yahoo's unadjusted Close is already split-adjusted, and so are its dividends. Starts at the first Close.
    rates: {ticker: withholding} overrides, for a fund standing in for another with a different tax treatment.
    with_price: also return the traded (split-adjusted) Close, which fee rules need."""
    tickers = list(dict.fromkeys(tickers))
    with _yf_lock:
        df = yf.download(tickers, period=period, auto_adjust=False, actions=True, progress=False, threads=True)
        close, divs, vol = _extract_field(df, "Close", tickers), _extract_field(df, "Dividends", tickers), _extract_field(df, "Volume", tickers)
        missing = [t for t in tickers if t not in close or not close[t].notna().any()]
        if missing and len(missing) < len(tickers):
            df2 = yf.download(missing, period=period, auto_adjust=False, actions=True, progress=False, threads=False)
            c2, d2, v2 = _extract_field(df2, "Close", missing), _extract_field(df2, "Dividends", missing), _extract_field(df2, "Volume", missing)
            for t in missing:
                if t in c2 and c2[t].notna().any():
                    close = close.reindex(close.index.union(c2.index))
                    close[t] = c2[t]
                if t in d2 and d2[t].notna().any():
                    divs = divs.reindex(divs.index.union(d2.index))
                    divs[t] = d2[t]
                if t in v2 and v2[t].notna().any():
                    vol = vol.reindex(vol.index.union(v2.index))
                    vol[t] = v2[t]
    got = [t for t in tickers if t in close and close[t].notna().any()]
    if len(got) < max(1, len(tickers) // 2):
        raise RuntimeError(f"Yahoo returned data for only {len(got)}/{len(tickers)} tickers")
    from core.funds import withholding_rate
    out = {}
    for t in got:
        c = close[t].dropna()
        d = pd.Series(0.0, index=c.index)
        if t in divs:
            raw_d = divs[t].dropna()
            raw_d = raw_d[raw_d > 0]
            if not raw_d.empty:
                # Align dividend ex-dates to the same or next available trading bar so misaligned timestamps aren't dropped
                pos = c.index.searchsorted(raw_d.index)
                for idx_i, amt in zip(pos, raw_d.values):
                    if idx_i < len(c.index):
                        d.iloc[idx_i] += float(amt)
        w_rate, _, _ = withholding_rate(t)
        keep = 1.0 - ((rates or {}).get(t, withholding if w_rate == 0.30 else w_rate))
        growth = ((c + d * keep) / c.shift(1)).fillna(1.0)
        out[t] = c.iloc[0] * growth.cumprod()
    net = pd.DataFrame(out).reindex(close.index)
    return (net, vol, close[got]) if with_price else (net, vol)


class YFinanceProvider:
    name ="yfinance (delayed, sample portfolio)"

    def history(self, tickers, period="1y"):
        return download(tickers, period)

    def quotes(self, tickers):
        close, _ = self.history(tickers, period="5d")
        return close.ffill().iloc[-1]

    def positions(self):
        return SAMPLE_PORTFOLIO.copy()


class MoomooProvider(YFinanceProvider):
    """Live quotes + real positions from moomoo OpenD. History stays on yfinance
    to avoid spending moomoo's historical K-line quota."""
    name = "moomoo OpenD (live)"

    def __init__(self, host="127.0.0.1", port=11111):
        from moomoo import OpenQuoteContext, OpenSecTradeContext, SecurityFirm, TrdMarket
        self._q = OpenQuoteContext(host=host, port=port)
        self._t = OpenSecTradeContext(filter_trdmarket=TrdMarket.US, host=host, port=port,
                                      security_firm=SecurityFirm.FUTUSG)  # moomoo Singapore
        self._trd_lock = threading.Lock()
        self._trd_calls = collections.defaultdict(collections.deque)

    def _trd_call(self, bucket, limit, fn, window=31.0):
        """Serialize & pace rate-limited moomoo trade RPCs (e.g. 10/30s for orders/deals, 20/30s for cash_flow)
        and retry cleanly if OpenD still returns a high-frequency limit error."""
        from moomoo import RET_OK
        for attempt in range(4):
            wait = 0.0
            with self._trd_lock:
                now = time.monotonic()
                q = self._trd_calls[bucket]
                while q and now - q[0] >= window:
                    q.popleft()
                if len(q) >= limit:
                    wait = max(0.2, window - (now - q[0]) + 0.15)
                else:
                    q.append(now)
            if wait > 0:
                time.sleep(wait)
                continue
            ret, data = fn()
            if ret == RET_OK:
                return ret, data
            msg = str(data)
            if "high frequency" in msg.lower() or "frequent" in msg.lower():
                time.sleep(min(8.0, 2.5 * (attempt + 1)))
                continue
            return ret, data
        return fn()

    def quotes(self, tickers):
        from moomoo import RET_OK
        # query per market: missing quote permission for one market shouldn't block the others
        out, fallback = [], []
        for market in ("US", "SG"):
            codes = [to_moomoo(t) for t in tickers if to_moomoo(t).startswith(market + ".")]
            if not codes:
                continue
            ret, data = self._q.get_market_snapshot(codes)
            if ret == RET_OK:
                out.append(pd.Series(data["last_price"].values, index=[to_yahoo(c) for c in data["code"]]))
            else:
                fallback += [to_yahoo(c) for c in codes]
        if fallback:  # delayed yfinance prices for markets without moomoo quote permission
            out.append(super().quotes(fallback))
        return pd.concat(out)

    def highs(self, tickers):
        """Second price source for dip picks (read-only quote): {ticker: (last price, 52-week high)} from moomoo."""
        from moomoo import RET_OK
        codes = [to_moomoo(t) for t in tickers if to_moomoo(t).startswith("US.")]
        if not codes:
            return {}
        ret, d = self._q.get_market_snapshot(codes)
        if ret != RET_OK:
            raise RuntimeError(d)
        return {to_yahoo(c): (float(l), float(h)) for c, l, h in zip(d["code"], d["last_price"], d["highest52weeks_price"])}

    def positions(self):
        from moomoo import RET_OK
        ret, data = self._trd_call("pos", 9, self._t.position_list_query)
        if ret != RET_OK:
            raise RuntimeError(data)
        data = data[data["qty"] > 0].copy()
        data["code"] = data["code"].map(to_yahoo)
        cols = ["code", "qty", "cost_price"]
        for opt in ("market_val", "currency"):
            if opt in data:
                cols.append(opt)
        return data[cols].reset_index(drop=True)

    def deals(self, start, end):
        """Filled trades (read-only query) between two dates, newest first."""
        from moomoo import RET_OK
        ret, d = self._trd_call("deals", 9, lambda: self._t.history_deal_list_query(
            start=f"{start} 00:00:00", end=f"{end} 23:59:59"))
        if ret != RET_OK:
            raise RuntimeError(d)
        if d.empty:
            return pd.DataFrame(columns=["code", "side", "qty", "price", "time"])
        out = pd.DataFrame({"code": d["code"].map(to_yahoo), "side": d["trd_side"].astype(str), "qty": d["qty"].astype(float),
                            "price": d["price"].astype(float), "time": pd.to_datetime(d["create_time"], format="mixed")})
        return out.sort_values("time", ascending=False).reset_index(drop=True)

    def order_fees(self, start, end):
        """Actual fees charged per filled order (read-only)."""
        from moomoo import RET_OK
        chunks, s = [], pd.Timestamp(start)
        while s.date() <= end:  # moomoo allows at most 360 days per request
            e = min(s + pd.Timedelta(days=359), pd.Timestamp(end))
            s_str, e_str = f"{s.date()} 00:00:00", f"{e.date()} 23:59:59"
            ret, o = self._trd_call("orders", 9, lambda a=s_str, b=e_str: self._t.history_order_list_query(start=a, end=b))
            if ret != RET_OK:
                raise RuntimeError(o)
            chunks.append(o)
            s = e + pd.Timedelta(days=1)
        o = pd.concat(chunks, ignore_index=True).drop_duplicates("order_id")
        o = o[o["dealt_qty"] > 0]
        if o.empty:
            return pd.DataFrame(columns=["order_id", "code", "side", "time", "value", "fee", "details", "qty", "price"])
        rows = []
        ids = list(o["order_id"])
        for i in range(0, len(ids), 200):
            batch = ids[i:i + 200]
            ret, f = self._trd_call("fees", 9, lambda b=batch: self._t.order_fee_query(order_id_list=b))
            if ret != RET_OK:
                raise RuntimeError(f)
            rows.append(f)
        f = pd.concat(rows)
        m = o.merge(f, on="order_id", how="left")
        return pd.DataFrame({"order_id": m["order_id"], "code": m["code"].map(to_yahoo), "side": m["trd_side"].astype(str),
                             "time": pd.to_datetime(m["create_time"], format="mixed"), "value": m["dealt_qty"] * m["dealt_avg_price"],
                             "fee": m["fee_amount"].astype(float), "details": m["fee_details"],
                             "qty": m["dealt_qty"].astype(float), "price": m["dealt_avg_price"].astype(float)})

    def first_order_date(self, earliest_year=2015):
        """Walk back in 360-day steps until a full empty year past the last order: start of the trading history."""
        from moomoo import RET_OK
        end, first, empty = pd.Timestamp.today().normalize(), None, 0
        while end.year >= earliest_year and empty < 2:
            s = end - pd.Timedelta(days=359)
            s_str, e_str = f"{s.date()} 00:00:00", f"{end.date()} 23:59:59"
            ret, o = self._trd_call("orders", 9, lambda a=s_str, b=e_str: self._t.history_order_list_query(start=a, end=b))
            if ret == RET_OK and not o.empty:
                first, empty = pd.to_datetime(o["create_time"], format="mixed").min().date(), 0
            else:
                empty += 1
            end = s - pd.Timedelta(days=1)
        return first

    def cash_flow(self, day):
        """Cash movements on one clearing date: deposits, currency exchanges, trade settlements (read-only)."""
        from moomoo import RET_OK
        ret, cf = self._trd_call("cash_flow", 18, lambda: self._t.get_acc_cash_flow(clearing_date=str(day)))
        if ret != RET_OK:
            raise RuntimeError(cf)
        return cf

    def account(self):
        """Account totals in SGD, exactly as the moomoo app shows them (includes cash and pending receivables)."""
        from moomoo import RET_OK, Currency
        ret, a = self._trd_call("accinfo", 9, lambda: self._t.accinfo_query(currency=Currency.SGD))
        if ret != RET_OK or a.empty:
            return None
        r = a.iloc[0]
        return {
            "total_assets": float(r["total_assets"]),
            "cash": float(r.get("cash", 0) or 0),
            "market_val": float(r.get("market_val", 0) or 0),
            "sg_cash": float(r.get("sg_cash", 0) or 0),
            "us_cash": float(r.get("us_cash", 0) or 0),
            "pending_asset": float(r.get("pending_asset", 0) or 0),
        }


def _opend_running(host="127.0.0.1", port=11111):
    import socket
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def get_provider():
    # moomoo's contexts retry forever when OpenD is down, so probe the port first
    if not _opend_running():
        return YFinanceProvider()
    p = None
    try:
        p = MoomooProvider()
        p.positions()  # connectivity check
        return p
    except Exception:
        if p is not None:
            p._q.close(); p._t.close()
        return YFinanceProvider()
