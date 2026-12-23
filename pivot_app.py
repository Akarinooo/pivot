"""Pivot desktop launcher: shows the window immediately with a dark branded loading screen while
moomoo OpenD and the local FastAPI server start in parallel. Closing the window shuts everything down."""
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path


def already_running():
    """Only one Pivot at a time: a second launch brings the existing window to the front and exits."""
    if os.name != "nt":
        return False
    import ctypes
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    global _mutex  # keep the handle alive for the life of the process
    _mutex = k32.CreateMutexW(None, False, "Global\\PivotPortfolioApp")
    if k32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = u32.FindWindowW(None, "Pivot")
    if hwnd:
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
    return True


if already_running():
    sys.exit(0)

import logging  # noqa: E402
from core.config import DATA_DIR, OPEND_EXE, REDIRECTED  # noqa: E402

# windowed exe has no console: send output to a log file instead (capped at 5 MB, one old copy kept)
LOG = DATA_DIR / "pivot.log"
if LOG.exists() and LOG.stat().st_size > 5 * 1024 * 1024:
    LOG.replace(LOG.with_suffix(".log.old"))
if sys.stdout is None or getattr(sys, "frozen", False):
    sys.stdout = sys.stderr = open(LOG, "a", buffering=1, encoding="utf-8")
logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("pivot.app")
if REDIRECTED:
    log.warning("started from inside another packaged app: using %s, not the real database", DATA_DIR)

SPLASH_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  :root { color-scheme: dark; }
  html, body {
    margin: 0; height: 100%; background: #0b0d0c; color: #e8ecea;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    display: grid; place-items: center; overflow: hidden; user-select: none;
  }
  .wrap { display: flex; flex-direction: column; align-items: center; gap: 18px; animation: fade .28s ease-out; }
  .mark {
    width: 48px; height: 48px; border-radius: 14px; background: #3ecf8e; color: #062a1a;
    display: grid; place-items: center; font-size: 22px; font-weight: 700;
    box-shadow: 0 0 40px rgb(62 207 142 / 0.22);
  }
  .title { font-size: 15px; font-weight: 600; letter-spacing: -0.01em; }
  .sub { font-size: 12px; color: #6b7470; margin-top: -10px; }
  .bar { width: 160px; height: 2px; border-radius: 999px; background: rgb(255 255 255 / 0.08); overflow: hidden; }
  .bar > i {
    display: block; width: 45%; height: 100%; border-radius: 999px; background: #3ecf8e;
    animation: slide 1.15s cubic-bezier(0.4, 0, 0.2, 1) infinite;
  }
  @keyframes slide { 0% { transform: translateX(-110%); } 100% { transform: translateX(260%); } }
  @keyframes fade { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }
</style>
</head>
<body>
  <div class="wrap">
    <div class="mark">P</div>
    <div class="title">Pivot</div>
    <div class="sub" id="status">Starting portfolio engine…</div>
    <div class="bar"><i></i></div>
  </div>
</body>
</html>"""


def port_open(port, host="127.0.0.1", timeout=0.15):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def start_opend():
    """Launch moomoo OpenD in the background unless it is already running."""
    if port_open(11111, timeout=0.15):
        return
    exe = Path(OPEND_EXE)
    if not exe.exists():
        log.warning("OpenD not found at %s; using sample data", exe)
        return
    try:
        subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        log.info("started OpenD")
    except Exception as e:
        log.warning("could not start OpenD: %s", e)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_server(port):
    t0 = time.perf_counter()
    import uvicorn
    from server import app
    log.info("server imported in %.2fs", time.perf_counter() - t0)
    uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False)).run()


def _wait_and_load(window, port):
    """Switch the instant splash window to the live local server as soon as it binds."""
    url = f"http://127.0.0.1:{port}"
    for _ in range(600):  # up to 30s on cold boot
        if port_open(port, timeout=0.05):
            window.load_url(url)
            return
        time.sleep(0.05)
    log.error("local server did not bind on port %s in time", port)


def main():
    port = free_port()
    # Launch OpenD and the FastAPI server immediately in parallel while the window opens
    threading.Thread(target=start_opend, daemon=True, name="opend").start()
    threading.Thread(target=run_server, args=(port,), daemon=True, name="server").start()

    import webview
    window = webview.create_window(
        "Pivot (test data)" if REDIRECTED else "Pivot", html=SPLASH_HTML, width=1440, height=900, min_size=(900, 600),
        background_color="#0b0d0c",
    )
    webview.start(_wait_and_load, (window, port))
    from core import store
    store.checkpoint()
    os._exit(0)  # stop the server thread and background jobs with the window


if __name__ == "__main__":
    main()
