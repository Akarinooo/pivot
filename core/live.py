"""Live prices. With moomoo OpenD, prices are pushed to us as they change (quote subscription).
Without it, a background thread polls yfinance every 15 seconds.
Cleanly upgrades from Yahoo polling to moomoo live push when OpenD connects after startup."""
import threading
import time

from core.providers import to_moomoo, to_yahoo

PRICES = {}
_version = 0
_cond = threading.Condition()
_started = set()
_mode = None  # "moomoo" | "yf" | None
_gen = 0


def _publish(updates):
    global _version
    clean_u = {k: float(v) for k, v in updates.items() if v is not None and v == v}
    if not clean_u:
        return
    with _cond:
        PRICES.update(clean_u)
        _version += 1
        _cond.notify_all()


def wait(last_version, timeout=15):
    """Block until prices change (or timeout). Returns (version, prices)."""
    with _cond:
        _cond.wait_for(lambda: _version != last_version, timeout=timeout)
        return _version, dict(PRICES)


def start(provider, tickers):
    global _mode, _gen
    want_mode = "moomoo" if hasattr(provider, "_q") else "yf"
    with _cond:
        if _mode != want_mode:
            # Mode switched (e.g., sample/Yahoo -> live moomoo): retire old pollers and re-subscribe all tickers
            _gen += 1
            _started.clear()
            PRICES.clear()
            _mode = want_mode
        gen = _gen
        new_tickers = [t for t in dict.fromkeys(tickers) if t not in _started]
        if not new_tickers:
            return
        _started.update(new_tickers)
    if want_mode == "moomoo":
        _start_moomoo(provider, new_tickers, gen)
    else:
        threading.Thread(target=_poll, args=(provider, new_tickers, False, gen), daemon=True, name="poll").start()


def _start_moomoo(provider, tickers, gen):
    from moomoo import RET_OK, StockQuoteHandlerBase, SubType

    # Only publish live ticks when a quote actually changes after the initial subscribe dump.
    # During US overnight / closed hours, get_market_snapshot and the initial subscribe callback return
    # yesterday's 4pm regular-hours close, which would overwrite moomoo's live overnight market_val.
    seen = {}

    class Handler(StockQuoteHandlerBase):
        def on_recv_rsp(self, rsp_pb):
            ret, data = super().on_recv_rsp(rsp_pb)
            if ret == RET_OK:
                updates = {}
                for c, p in zip(data["code"], data["last_price"]):
                    t = to_yahoo(c)
                    val = float(p)
                    if t in seen and seen[t] != val:
                        updates[t] = val
                    seen[t] = val
                if updates:
                    _publish(updates)
            return ret, data

    provider._q.set_handler(Handler())
    for market in ("US", "SG"):  # subscribe per market: missing SG permission must not block US
        codes = [to_moomoo(t) for t in tickers if to_moomoo(t).startswith(market + ".")]
        if not codes:
            continue
        provider._q.subscribe(codes, [SubType.QUOTE], subscribe_push=True)


def _poll(provider, tickers, yahoo_only=False, gen=0):
    from core.providers import YFinanceProvider
    src = YFinanceProvider() if yahoo_only else provider
    while gen == _gen:
        try:
            _publish({k: float(v) for k, v in src.quotes(tickers).items() if v == v})
        except Exception:
            pass
        time.sleep(15)
