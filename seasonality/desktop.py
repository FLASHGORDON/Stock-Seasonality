"""macOS menu-bar app: runs the dashboard server in the background and puts its controls in the menu bar.

This is the entry point of the packaged "Stock Seasonality.app" (see macos/build_app.sh). From the source tree:
    uv run --group app python -m seasonality.desktop
    .venv/bin/python -m seasonality.desktop --login on|off    # start at login and keep running (macos/install.sh)
"""
from __future__ import annotations

import fcntl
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
LOCK = HOME / ".desktop.lock"
UEBERSICHT = Path("/Applications/Übersicht.app")
UEBERSICHT_WIDGETS = Path.home() / "Library" / "Application Support" / "Übersicht" / "widgets"
UEBERSICHT_URL = "https://tracesof.net/uebersicht/"
WIDGET_STATE = HOME / "desktop_widget.json"   # position, size, shown, on top
log = logging.getLogger(__name__)


def resource(rel: str) -> Path:
    """A file shipped with the app: inside the bundle when packaged, else in the source tree."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def _ours_running() -> bool:
    """Is a Stock Seasonality server already answering on the port (e.g. the older macos/install.sh LaunchAgent)?"""
    try:
        with urllib.request.urlopen(f"{URL}/widget", timeout=2) as r:
            return r.status == 200 and b"Stock Seasonality" in r.read(4096)
    except Exception:
        return False


def _port_free() -> bool:
    with socket.socket() as s:
        # Same option waitress binds with: connections a crashed copy left closing (TIME_WAIT) don't block the port.
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, PORT))
            return True
        except OSError:
            return False


def _serve() -> None:
    from waitress import serve

    from seasonality.web.app import app, start_background
    start_background()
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
        self.widget = None   # DesktopWidget, made once the server is up
        self.widget_item = rumps.MenuItem("Show Desktop Widget", callback=self.toggle_widget, key="w")
        self.on_top_item = rumps.MenuItem("Keep Widget Above Windows", callback=self.toggle_on_top)
        self.menu = [
            self.status_item,
            None,
            rumps.MenuItem("Open Dashboard", callback=lambda _: self.open("/"), key="d"),
            rumps.MenuItem("Open Compact Panel", callback=lambda _: self.open("/widget")),
            rumps.MenuItem("Settings (API keys)…", callback=lambda _: self.open("/settings"), key=","),
            rumps.MenuItem("Open Reports Folder", callback=self.open_reports),
            None,
            self.widget_item,
            self.on_top_item,
            rumps.MenuItem("Reload Desktop Widget", callback=lambda _: self.widget and self.widget.reload()),
            rumps.MenuItem("Use the Übersicht Widget Instead…", callback=self.install_widget),
            self.login_item,
            rumps.MenuItem("Show Log", callback=lambda _: subprocess.run(["/usr/bin/open", "-a", "Console", str(LOG)])),
            None,
            rumps.MenuItem(f"Quit {APP_NAME}", callback=lambda _: rumps.quit_application(), key="q"),
        ]
        self.server_state: tuple[str, str, bool] | None = None  # (status line, alert or "", up), set by the server thread
        self.ui_timer = rumps.Timer(self.apply_server_state, 0.5)
        self.ui_timer.start()
        threading.Thread(target=self.start_server, daemon=True).start()

    # --- server -------------------------------------------------------------------------------------------------
    def start_server(self) -> None:
        """Runs off the main thread; reports back through server_state, which the main thread shows."""
        for _ in range(10):   # after a crash the old copy may still be letting go of the port: wait up to ~20 s
            if _ours_running() or _port_free():
                break
            time.sleep(2)
        if _ours_running():
            log.info("Server already running on %s; using it", URL)
        elif not _port_free():
            self.server_state = (f"Port {PORT} is in use by another app",
                                 f"Another program is using port {PORT}, so the dashboard can't start. "
                                 "Quit that program and open Stock Seasonality again.", False)
            return
        else:
            threading.Thread(target=self._serve_logged, daemon=True).start()
            if not _wait_until_up():
                self.server_state = ("Couldn't start; see Show Log", "", False)
                return
        self.server_state = (f"Running at {URL}", "", True)   # no browser: the dashboard is in the menu

    def apply_server_state(self, _) -> None:
        if self.server_state is None:
            return
        status, alert, up = self.server_state
        self.server_state = None
        self.status_item.title = status
        if alert:
            rumps.alert(APP_NAME, alert)
        if up:
            self.start_widget()

    def _serve_logged(self) -> None:
        try:
            _serve()
        except Exception:
            log.exception("Dashboard server stopped")
            self.server_state = ("Stopped; see Show Log", "", False)

    def open(self, path: str) -> None:
        webbrowser.open(f"{URL}{path}")

    # --- native desktop widget ------------------------------------------------------------------------------------
    def start_widget(self) -> None:
        """Main thread. Shows the widget unless it was hidden last time."""
        if self.widget is None:
            try:
                from seasonality.desktop_widget import DesktopWidget
                self.widget = DesktopWidget(f"{URL}/widget", WIDGET_STATE)
            except Exception:
                log.exception("Native desktop widget unavailable")
                self.widget_item.title = "Desktop Widget unavailable (see Show Log)"
                return
        if self.widget.visible:
            self.widget.show()
            self.offer_to_remove_uebersicht()
        self.widget_item.state = self.widget.visible
        self.on_top_item.state = self.widget.on_top

    def toggle_widget(self, item) -> None:
        if self.widget is None:
            return
        if item.state:
            self.widget.hide()
        else:
            self.widget.show()
        item.state = self.widget.visible

    def toggle_on_top(self, item) -> None:
        if self.widget is not None:
            self.widget.set_on_top(not item.state)
            item.state = self.widget.on_top

    def offer_to_remove_uebersicht(self) -> None:
        """Once: with the native widget up, the Übersicht copy would show the same panel twice."""
        widget = UEBERSICHT_WIDGETS / "stock-seasonality.jsx"
        if not widget.exists() or self.widget.state.get("asked_uebersicht"):
            return
        self.widget.state["asked_uebersicht"] = True
        self.widget.save()
        if rumps.alert(APP_NAME, "The desktop widget is now built into Stock Seasonality: buttons work on the first click, "
                                 "even while another app is active.\n\nYou also have the older Übersicht version, so it "
                                 "would show twice. Remove the Übersicht version? (Übersicht itself stays installed.)",
                       ok="Remove It", cancel="Keep Both") == 1:
            widget.unlink(missing_ok=True)

    # --- menu actions -------------------------------------------------------------------------------------------
    def open_reports(self, _) -> None:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["/usr/bin/open", str(REPORT_DIR)])

    def toggle_login(self, item) -> None:
        # Writing or removing the file is enough: launchd reads it at the next login. Loading it now would start
        # a second copy of this app (the single-instance lock would stop it, but there's no need).
        set_login(not item.state)
        item.state = LOGIN_PLIST.exists()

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
        if self.widget is not None and self.widget.visible:
            self.widget.hide()
            self.widget_item.state = False
        rumps.alert(APP_NAME, "The widget will appear at the top right of your desktop in a few seconds. "
                              "Drag it by its header to move it.\n\nTo keep it after a restart, turn on "
                              "Start at Login here and “Launch Übersicht when I login” in Übersicht's menu.")


# ---------------------------------------------------------------- start at login
def login_plist() -> dict:
    """LaunchAgent that starts the app at login and starts it again if it crashes. Quit from the menu exits
    cleanly (status 0), and then it stays quit until the next login."""
    if FROZEN:
        args, cwd = [sys.executable], None     # …/Stock Seasonality.app/Contents/MacOS/<name>
    else:
        args, cwd = [sys.executable, "-m", "seasonality.desktop"], str(Path(__file__).resolve().parents[1])
    plist = {"Label": LOGIN_LABEL, "ProgramArguments": args, "RunAtLoad": True,
             "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 30, "ProcessType": "Interactive",
             "LimitLoadToSessionType": "Aqua", "StandardOutPath": str(LOG), "StandardErrorPath": str(LOG)}
    if cwd:
        plist["WorkingDirectory"] = cwd
    if "STOCK_SEASONALITY_PORT" in os.environ:
        plist["EnvironmentVariables"] = {"STOCK_SEASONALITY_PORT": str(PORT)}
    return plist


def set_login(on: bool) -> None:
    if not on:
        LOGIN_PLIST.unlink(missing_ok=True)
        return
    LOGIN_PLIST.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOGIN_PLIST.open("wb") as f:
        plistlib.dump(login_plist(), f)


def _single_instance():
    """Hold a lock for the app's lifetime; None if another copy already has it (one menu icon, one widget)."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    f = open(LOCK, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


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
    if sys.argv[1:2] == ["--login"]:
        on = sys.argv[2:3] != ["off"]
        set_login(on)
        print(f"Start at login {'on' if on else 'off'}: {LOGIN_PLIST}")
        return
    lock = _single_instance()   # held until the process exits
    _setup_logging()
    if lock is None:
        log.info("%s is already running; this copy exits", APP_NAME)
        return   # status 0, so launchd doesn't keep starting it
    load_dotenv()
    log.info("Starting %s; data in %s", APP_NAME, HOME)
    StockSeasonalityApp().run()


if __name__ == "__main__":
    main()
