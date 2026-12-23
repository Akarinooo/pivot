"""Small SQLite store for cached data and settings, so reopening the app is instant
and free API limits last longer."""
import atexit
import datetime as dt
import logging
import pickle
import shutil
import sqlite3
import threading
import time

from core.config import DATA_DIR

log = logging.getLogger("pivot.store")
DB_PATH = DATA_DIR / "pivot.db"
BACKUP_DIR = DATA_DIR / "backups"
KEEP_BACKUPS = 7


def _healthy(path):
    try:
        c = sqlite3.connect(path)
        try:
            return c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            c.close()
    except sqlite3.DatabaseError:
        return False


def _recover_if_damaged():
    """A damaged pivot.db made every endpoint fail (Dec 2026). Move it aside, untouched, and start from the newest
    healthy daily backup, losing at most a day of saved settings instead of all of them."""
    if not DB_PATH.exists() or _healthy(DB_PATH):
        return
    aside = DATA_DIR / f"corrupt_{dt.datetime.now():%Y%m%d_%H%M%S}"
    aside.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        p = DB_PATH.with_name(DB_PATH.name + suffix)
        if p.exists():
            shutil.move(str(p), aside / p.name)
    good = next((b for b in sorted(BACKUP_DIR.glob("pivot-*.db"), reverse=True) if _healthy(b)), None)
    if good:
        shutil.copy2(good, DB_PATH)
    log.error("pivot.db was damaged; moved to %s and %s", aside, f"restored {good.name}" if good else "started empty")


def backup_daily():
    """One consistent snapshot per day (SQLite backup API, safe while the app runs), keeping the newest KEEP_BACKUPS."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"pivot-{dt.date.today():%Y-%m-%d}.db"
    if target.exists():
        return
    with _lock:
        if _db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            log.error("pivot.db failed its integrity check; daily backup skipped so a good backup is not replaced")
            return
        dst = sqlite3.connect(target)
        try:
            _db.backup(dst)
        finally:
            dst.close()
    for old in sorted(BACKUP_DIR.glob("pivot-*.db"), reverse=True)[KEEP_BACKUPS:]:
        old.unlink(missing_ok=True)


_recover_if_damaged()
_db = sqlite3.connect(DB_PATH, check_same_thread=False)
_db.execute("PRAGMA journal_mode=WAL")
_db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, t REAL, v BLOB)")
_db.commit()
_lock = threading.Lock()


@atexit.register  # Pivot.exe ends with os._exit, which skips atexit, so pivot_app calls this itself
def checkpoint():
    """Fold the WAL back into pivot.db on exit, so the main file never lags weeks behind (it had, before the damage)."""
    try:
        with _lock:
            _db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass


try:
    backup_daily()
except Exception as e:  # a failed backup must never stop the app
    log.warning("daily backup failed: %s", e)


def get(key):
    """Returns (saved_at, value) or (None, None)."""
    with _lock:
        row = _db.execute("SELECT t, v FROM kv WHERE k = ?", (key,)).fetchone()
    if not row:
        return None, None
    try:
        return row[0], pickle.loads(row[1])
    except Exception:
        return None, None


def put(key, value):
    blob = pickle.dumps(value)
    with _lock:
        _db.execute("INSERT OR REPLACE INTO kv VALUES (?, ?, ?)", (key, time.time(), blob))
        _db.commit()


def delete_prefix(prefix: str):
    """Thread-safe deletion of all keys starting with `prefix`."""
    with _lock:
        _db.execute("DELETE FROM kv WHERE k LIKE ?", (prefix + "%",))
        _db.commit()


def setting(key, default=None):
    _, v = get(f"setting:{key}")
    return default if v is None else v


def set_setting(key, value):
    put(f"setting:{key}", value)
