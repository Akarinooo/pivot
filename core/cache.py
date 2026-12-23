"""Memory + disk cache with stale-while-revalidate, thread-safe invalidation, and cold-miss deduplication.
An expired value within max_stale is returned immediately while a background refresh fetches a new one.
Ephemereal keys (persist=False) stay in memory only and never bloat pivot.db.
"""
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from core import store

_mem: dict[str, tuple[float, object]] = {}
_inflight: dict[str, Future] = {}
_lock = threading.Lock()
_gen = 0
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="refresh")


def _run_refresh(key: str, fn, persist: bool, gen: int, fut: Future):
    try:
        val = fn()
        now = time.time()
        with _lock:
            # Discard results from a job launched before clear() (e.g., pre-OpenD sample data).
            if gen == _gen:
                _mem[key] = (now, val)
        if persist and gen == _gen:
            store.put(f"cache:{key}", val)
        if not fut.done():
            fut.set_result((now, val))
    except Exception as e:
        if not fut.done():
            fut.set_exception(e)
    finally:
        with _lock:
            if _inflight.get(key) is fut:
                _inflight.pop(key, None)


def cached_with_ts(key, ttl, fn, persist=True, max_stale=None):
    """Like cached(), but returns (value, saved_at_epoch) so callers report the true data timestamp."""
    with _lock:
        hit = _mem.get(key)
        gen = _gen
    if hit is None and persist:
        t, v = store.get(f"cache:{key}")
        if t is not None:
            with _lock:
                if gen == _gen:
                    hit = _mem.setdefault(key, (t, v))
    age = time.time() - hit[0] if hit else None
    if hit and age < ttl:
        return hit[1], hit[0]
    if hit and (max_stale is None or age < max_stale):  # stale: serve now, refresh in background
        with _lock:
            if key not in _inflight:
                fut: Future = Future()
                _inflight[key] = fut
                _pool.submit(_run_refresh, key, fn, persist, _gen, fut)
        return hit[1], hit[0]
    # Cold miss or older than max_stale: deduplicate concurrent callers onto one shared Future
    owner = False
    with _lock:
        fut = _inflight.get(key)
        if fut is None:
            fut = Future()
            _inflight[key] = fut
            gen = _gen
            owner = True
    if owner:
        _run_refresh(key, fn, persist, gen, fut)
    saved_at, val = fut.result()
    return val, saved_at


def cached(key, ttl, fn, persist=True, max_stale=None):
    """max_stale: oldest age (seconds) allowed to be served while refreshing; older data is refetched first."""
    val, _ = cached_with_ts(key, ttl, fn, persist=persist, max_stale=max_stale)
    return val


def clear_prefixes(prefixes):
    """Invalidate only keys matching the given prefixes (used on sample -> moomoo upgrade so persisted
    Yahoo market data, sectors, and look-through caches survive startup)."""
    global _gen
    prefixes = tuple(prefixes)
    with _lock:
        _gen += 1
        for k in [k for k in _mem if k.startswith(prefixes)]:
            _mem.pop(k, None)
        for k in [k for k in _inflight if k.startswith(prefixes)]:
            _inflight.pop(k, None)
    for p in prefixes:
        store.delete_prefix(f"cache:{p}")


def clear():
    global _gen
    with _lock:
        _gen += 1
        _mem.clear()
        _inflight.clear()
    store.delete_prefix("cache:")
