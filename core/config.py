"""Paths and API keys. Keys come from .env (never commit it).
In the packaged app, .env sits next to Pivot.exe; data lives in %APPDATA%\\Pivot."""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent.parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))  # where bundled files (web/dist) live
DATA_DIR = Path(os.getenv("PIVOT_DATA") or Path(os.getenv("APPDATA", APP_DIR)) / "Pivot")
# Microsoft Store Python redirects writes under %APPDATA% into its own package folder, so it pairs the real pivot.db
# with a different -wal/-shm and corrupts it (this damaged the user's database on 2026-12-16). Dev runs on Store
# Python therefore get a separate project-local store unless PIVOT_DATA is set explicitly. The exe is unaffected.
STORE_PYTHON = not FROZEN and "WindowsApps" in sys.base_prefix
if STORE_PYTHON and not os.getenv("PIVOT_DATA"):
    DATA_DIR = APP_DIR / ".devdata"
    print(f"[pivot] Microsoft Store Python: using {DATA_DIR}, not the app's real database", file=sys.stderr)
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _redirected(folder):
    """True when Windows silently stores this process's %APPDATA% writes in some app package's private folder. Any
    program started from a packaged app (Claude desktop, Store Python) inherits that: it reads the real pivot.db but
    writes the -wal/-shm elsewhere, and a healthy database then looks damaged."""
    if os.name != "nt" or not os.getenv("LOCALAPPDATA"):
        return False
    probe = folder / f".probe_{os.getpid()}"
    try:
        probe.write_text("x")
        return any((Path(os.environ["LOCALAPPDATA"]) / "Packages").glob(f"*/LocalCache/Roaming/{folder.name}/{probe.name}"))
    except OSError:
        return False
    finally:
        probe.unlink(missing_ok=True)


REDIRECTED = not os.getenv("PIVOT_DATA") and not STORE_PYTHON and _redirected(DATA_DIR)
if REDIRECTED:
    DATA_DIR = APP_DIR / ".devdata"
    DATA_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(APP_DIR / ".env")

FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "").strip()
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5").strip()            # writing: monthly memo, AI summary
CLAUDE_FAST_MODEL = os.getenv("CLAUDE_FAST_MODEL", "claude-haiku-5-5").strip()  # labelling: headline tone, catalysts
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
OPEND_EXE = os.getenv("OPEND_EXE", os.path.join(os.getenv("APPDATA", ""), "moomoo_OpenD", "moomoo_OpenD.exe")).strip()
