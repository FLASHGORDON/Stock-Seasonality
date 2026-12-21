"""macOS menu-bar app: runs the dashboard server in the background and puts its controls in the menu bar.

This is the entry point of the packaged "Stock Seasonality.app" (see macos/build_app.sh). From the source tree:
    uv run --group app python -m seasonality.desktop
"""
from __future__ import annotations

import logging
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import warnings
import webbrowser
from pathlib import Path

import rumps

from seasonality.config.paths import APP_NAME, FROZEN, HOME, REPORT_DIR
from seasonality.config.settings import load_dotenv

HOST = "127.0.0.1"
PORT = int(os.environ.get("STOCK_SEASONALITY_PORT", 8060))  # the desktop widget expects 8060
URL = f"http://{HOST}:{PORT}"
LOG = Path.home() / "Library" / "Logs" / f"{APP_NAME}.log"
LOGIN_LABEL = "com.stockseasonality.app"
LOGIN_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LOGIN_LABEL}.plist"
UEBERSICHT = Path("/Applications/Übersicht.app")
UEBERSICHT_WIDGETS = Path.home() / "Library" / "Application Support" / "Übersicht" / "widgets"
UEBERSICHT_URL = "https://tracesof.net/uebersicht/"
log = logging.getLogger(__name__)


def resource(rel: str) -> Path:
    """A file shipped with the app: inside the bundle when packaged, else in the source tree."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def app_bundle() -> Path | None:
    """…/Stock Seasonality.app when packaged (sys.executable is …/Contents/MacOS/<name>)."""
    if not FROZEN:
        return None
    p = Path(sys.executable).resolve().parents[2]
    return p if p.suffix == ".app" else None


def _ours_running() -> bool:
    """Is a Stock Seasonality server already answering on the port (e.g. the older macos/install.sh LaunchAgent)?"""
    try:
        with urllib.request.urlopen(f"{URL}/widget", timeout=2) as r:
            return r.status == 200 and b"Stock Seasonality" in r.read(4096)
    except Exception:
        return False


def _port_free() -> bool:
    with socket.socket() as s:
        try:
            s.bind((HOST, PORT))
            return True
        except OSError:
            return False


def _serve() -> None:
    from waitress import serve

    from seasonality.web.app import app
    serve(app, host=HOST, port=PORT, threads=8)


def _wait_until_up(timeout: float = 60) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection((HOST, PORT), timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


class StockSeasonalityApp(rumps.App):
    def __init__(self) -> None:
        icon = resource("macos/menubar.png")
        super().__init__(APP_NAME, title=None if icon.exists() else "📈",
                         icon=str(icon) if icon.exists() else None, template=True, quit_button=None)
        self.login_item = rumps.MenuItem("Start at Login", callback=self.toggle_login)
        self.login_item.state = LOGIN_PLIST.exists()
        self.status_item = rumps.MenuItem("Starting…")
        self.menu = [
            self.status_item,
            None,
            rumps.MenuItem("Open Dashboard", callback=lambda _: self.open("/"), key="d"),
            rumps.MenuItem("Open Compact Panel", callback=lambda _: self.open("/widget")),
            rumps.MenuItem("Settings (API keys)…", callback=lambda _: self.open("/settings"), key=","),
            rumps.MenuItem("Open Reports Folder", callback=self.open_reports),
            None,
            rumps.MenuItem("Add Desktop Widget…", callback=self.install_widget),
            self.login_item,
            rumps.MenuItem("Show Log", callback=lambda _: subprocess.run(["/usr/bin/open", "-a", "Console", str(LOG)])),
            None,
            rumps.MenuItem(f"Quit {APP_NAME}", callback=lambda _: rumps.quit_application(), key="q"),
        ]
        self.server_state: tuple[str, str] | None = None  # (status line, alert or ""), set by the server thread
        self.ui_timer = rumps.Timer(self.apply_server_state, 0.5)
        self.ui_timer.start()
        threading.Thread(target=self.start_server, daemon=True).start()

    # --- server -------------------------------------------------------------------------------------------------
    def start_server(self) -> None:
        """Runs off the main thread; reports back through server_state, which the main thread shows."""
        if _ours_running():
            log.info("Server already running on %s; using it", URL)
        elif not _port_free():
            self.server_state = (f"Port {PORT} is in use by another app",
                                 f"Another program is using port {PORT}, so the dashboard can't start. "
                                 "Quit that program and open Stock Seasonality again.")
            return
        else:
            threading.Thread(target=self._serve_logged, daemon=True).start()
            if not _wait_until_up():
                self.server_state = ("Couldn't start; see Show Log", "")
                return
        self.server_state = (f"Running at {URL}", "")
        if not os.environ.get("STOCK_SEASONALITY_NO_BROWSER"):
            self.open("/")

    def apply_server_state(self, _) -> None:
        if self.server_state is None:
            return
        status, alert = self.server_state
        self.server_state = None
        self.status_item.title = status
        if alert:
            rumps.alert(APP_NAME, alert)

    def _serve_logged(self) -> None:
        try:
            _serve()
        except Exception:
            log.exception("Dashboard server stopped")
            self.server_state = ("Stopped; see Show Log", "")

    def open(self, path: str) -> None:
        webbrowser.open(f"{URL}{path}")

    # --- menu actions -------------------------------------------------------------------------------------------
    def open_reports(self, _) -> None:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["/usr/bin/open", str(REPORT_DIR)])

    def toggle_login(self, item) -> None:
        bundle = app_bundle()
        if item.state:
            LOGIN_PLIST.unlink(missing_ok=True)
            item.state = False
            return
        if bundle is None:
            rumps.alert(APP_NAME, "Start at Login only works from the installed app in Applications.")
            return
        LOGIN_PLIST.parent.mkdir(parents=True, exist_ok=True)
        with LOGIN_PLIST.open("wb") as f:
            plistlib.dump({"Label": LOGIN_LABEL, "ProgramArguments": ["/usr/bin/open", "-g", str(bundle)],
                           "RunAtLoad": True, "ProcessType": "Interactive"}, f)
        item.state = True

    def install_widget(self, _) -> None:
        if not UEBERSICHT.exists():
            if rumps.alert(APP_NAME, "The desktop widget runs in Übersicht, a free app for desktop widgets.\n\n"
                                     "Download and install Übersicht (drag it to Applications, open it once), "
                                     "then choose Add Desktop Widget… again.",
                           ok="Download Übersicht", cancel="Cancel") == 1:
                webbrowser.open(UEBERSICHT_URL)
            return
        UEBERSICHT_WIDGETS.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(resource("macos/stock-seasonality.jsx"), UEBERSICHT_WIDGETS / "stock-seasonality.jsx")
        subprocess.run(["/usr/bin/open", "-a", str(UEBERSICHT)])
        rumps.alert(APP_NAME, "The widget will appear at the top right of your desktop in a few seconds. "
                              "Drag it by its header to move it.\n\nTo keep it after a restart, turn on "
                              "Start at Login here and “Launch Übersicht when I login” in Übersicht's menu.")


def _setup_logging() -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    if FROZEN:  # no terminal: send print() and tracebacks to the log too
        sys.stdout = sys.stderr = open(LOG, "a", buffering=1)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(LOG)] if FROZEN else None)
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    warnings.filterwarnings("ignore", category=UserWarning, module="matplotlib")
    warnings.filterwarnings("ignore", category=FutureWarning)


def main() -> None:
    if FROZEN and not os.environ.get("SSL_CERT_FILE"):  # the bundled Python has no system CA list for urllib (SEC)
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()
    HOME.mkdir(parents=True, exist_ok=True)
    _setup_logging()
    load_dotenv()
    log.info("Starting %s; data in %s", APP_NAME, HOME)
    StockSeasonalityApp().run()


if __name__ == "__main__":
    main()
