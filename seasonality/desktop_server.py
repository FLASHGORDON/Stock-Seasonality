"""What the desktop apps share, on macOS (desktop.py) and Windows (desktop_windows.py): start the dashboard server in
the background (or use one already running), hold the one-copy-at-a-time lock, and set up logging."""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import warnings
from pathlib import Path

HOST = "127.0.0.1"
PORT = int(os.environ.get("STOCK_SEASONALITY_PORT", 8060))  # the desktop widget expects 8060
URL = f"http://{HOST}:{PORT}"
log = logging.getLogger(__name__)


def ours_running() -> bool:
    """Is a Stock Seasonality server already answering on the port (e.g. the macOS login server)?"""
    try:
        with urllib.request.urlopen(f"{URL}/widget", timeout=2) as r:
            return r.status == 200 and b"Stock Seasonality" in r.read(4096)
    except Exception:
        return False


def port_free() -> bool:
    with socket.socket() as s:
        if sys.platform != "win32":
            # Same option waitress binds with: connections a crashed copy left closing (TIME_WAIT) don't block the
            # port. On Windows SO_REUSEADDR would let us bind over a live server, so the check would always pass.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, PORT))
            return True
        except OSError:
            return False


def serve() -> None:
    from waitress import serve as waitress_serve

    from seasonality.web.app import app, start_background
    start_background()
    waitress_serve(app, host=HOST, port=PORT, threads=8)


def wait_until_up(timeout: float = 60) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection((HOST, PORT), timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def start_server(on_stop=None) -> tuple[bool, str, str]:
    """Start the dashboard server on a background thread, or use ours if it's already running.

    Returns (up, status line for the menu, alert text or ""). on_stop(status) is called if the server later dies.
    """
    for _ in range(10):   # after a crash the old copy may still be letting go of the port: wait up to ~20 s
        if ours_running() or port_free():
            break
        time.sleep(2)
    if ours_running():
        log.info("Server already running on %s; using it", URL)
        return True, f"Running at {URL}", ""
    if not port_free():
        return (False, f"Port {PORT} is in use by another app",
                f"Another program is using port {PORT}, so the dashboard can't start. "
                "Quit that program and open Stock Seasonality again.")

    def run():
        try:
            serve()
        except Exception:
            log.exception("Dashboard server stopped")
            if on_stop:
                on_stop("Stopped; see Show Log")

    threading.Thread(target=run, name="dashboard", daemon=True).start()
    if not wait_until_up():
        return False, "Couldn't start; see Show Log", ""
    return True, f"Running at {URL}", ""


def single_instance(lock: Path):
    """Hold a lock for the app's lifetime; None if another copy already has it (one tray/menu icon, one widget)."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def setup_logging(log_file: Path, frozen: bool) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    if frozen:  # no terminal: send print() and tracebacks to the log too
        sys.stdout = sys.stderr = open(log_file, "a", buffering=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(log_file, encoding="utf-8")] if frozen else None)
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    warnings.filterwarnings("ignore", category=UserWarning, module="matplotlib")
    warnings.filterwarnings("ignore", category=FutureWarning)


def use_bundled_certificates(frozen: bool) -> None:
    """The packaged app's Python has no system CA list for urllib (SEC requests): use certifi's."""
    if frozen and not os.environ.get("SSL_CERT_FILE"):
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()
