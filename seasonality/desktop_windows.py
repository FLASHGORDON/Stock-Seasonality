"""Windows app: runs the dashboard server in the background, puts its controls in a tray icon (by the clock) and draws
the desktop widget. The Windows counterpart of desktop.py (macOS menu bar) and desktop_widget.py (the panel).

The widget is the same /widget page, in a frameless, see-through WebView2 window (pywebview): the page draws its own
rounded panel, so the window has no border or title bar. It stays off the taskbar and Alt+Tab, remembers its position
and size, drags by its header and resizes from its bottom-right corner. Links open in your browser.

Entry point of the packaged "Stock Seasonality.exe" (windows/build_app.ps1). From the source tree:
    uv run --group app python -m seasonality.desktop_windows
    uv run --group app python -m seasonality.desktop_windows --login on|off   # start at login
    uv run --group app python -m seasonality.desktop_windows --check          # start the server, check it, exit

pywebview and pystray are imported only when the app starts, so this module (and its tests) loads on any system.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from seasonality import desktop_server as DS
from seasonality.config.paths import APP_NAME, CACHE_DIR, FROZEN, HOME, REPORT_DIR
from seasonality.desktop_server import URL

LOG = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME / "Logs" / f"{APP_NAME}.log"
       if sys.platform == "win32" else CACHE_DIR / "logs" / f"{APP_NAME}.log")   # elsewhere only --check runs
LOCK = HOME / ".desktop.lock"
WIDGET_STATE = HOME / "desktop_widget.json"   # position, size, shown, on top
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
TITLE = f"{APP_NAME} widget"                  # unique, so the window can be found by its title
W, H, MARGIN, TOP = 340, 680, 22, 36          # default size and top-right placement, as on macOS
MIN_W, MIN_H = 280, 320
log = logging.getLogger(__name__)


# ---------------------------------------------------------------- start at login (HKCU\...\Run)
def login_command(frozen: bool = FROZEN, executable: str = sys.executable) -> str:
    """What Windows runs at login: the packaged .exe, or this module with the venv's windowless Python."""
    if frozen:
        return f'"{executable}"'
    exe = Path(executable)
    pythonw = exe.with_name("pythonw.exe")
    return f'"{pythonw if pythonw.exists() else exe}" -m seasonality.desktop_windows'


def login_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_login(on: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, login_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


# ---------------------------------------------------------------- widget state and placement
class WidgetState:
    """Position, size and the menu choices, kept in desktop_widget.json between runs."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.data = json.loads(path.read_text())
        except (FileNotFoundError, ValueError):
            self.data = {}
        self._timer: threading.Timer | None = None

    @property
    def visible(self) -> bool:
        return self.data.get("visible", True)

    @property
    def on_top(self) -> bool:
        return self.data.get("on_top", False)

    def set(self, **kw) -> None:
        self.data.update(kw)
        self.save()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data))
        except OSError as e:
            log.warning("Couldn't save the widget position: %s", e)

    def save_soon(self) -> None:
        """Moves and resizes arrive many times a second while dragging: write once things settle."""
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(0.5, self.save)
        self._timer.daemon = True
        self._timer.start()


def default_frame(screens: list[tuple[int, int, int, int]], w: int = W, h: int = H) -> tuple[int, int, int, int]:
    """Top right of the main screen. screens: (x, y, width, height) each, in logical pixels; the first is the main one."""
    if not screens:
        return 100, 100, w, h
    x, y, sw, _ = screens[0]
    return x + sw - w - MARGIN, y + TOP, w, h


def place(frame, screens: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    """The saved frame if its header is still on a screen (a display may have been unplugged), else the default."""
    if not frame or len(frame) != 4:
        return default_frame(screens)
    x, y, w, h = (int(v) for v in frame)
    w, h = max(w, MIN_W), max(h, MIN_H)
    for sx, sy, sw, sh in screens:
        if sx <= x + 40 <= sx + sw and sy <= y + 10 <= sy + sh:
            return x, y, w, h
    return default_frame(screens, w, h)


def _screens() -> list[tuple[int, int, int, int]]:
    try:
        import webview
        return [(s.x, s.y, s.width, s.height) for s in webview.screens]
    except Exception:
        return []


def _open_external(url: str) -> None:
    if urlsplit(url).scheme in ("http", "https"):
        webbrowser.open(url)


class _Api:
    """Called by widget.html as window.pywebview.api.<name>(...). Names starting with _ aren't exposed to the page."""

    def __init__(self, widget: Widget):
        self._widget = widget

    def open(self, url: str) -> None:
        _open_external(str(url))

    def resize(self, width: float, height: float) -> None:
        if self._widget.window is not None:
            self._widget.window.resize(max(MIN_W, int(width)), max(MIN_H, int(height)))

    def reset_position(self) -> None:
        self._widget.reset(size_only=False)

    def reset_size(self) -> None:
        self._widget.reset(size_only=True)


class Widget:
    def __init__(self, url: str, state_file: Path):
        self.url = f"{url}?host=win"     # widget.html switches to its Windows look and controls
        self.state = WidgetState(state_file)
        self.window = None
        self.quitting = False

    def create(self) -> None:
        """Before webview.start(). It shows a short message until the server is up (load())."""
        import webview
        x, y, w, h = place(self.state.data.get("frame"), _screens())
        self.window = webview.create_window(
            TITLE, html=_message("Starting Stock Seasonality…"), js_api=_Api(self), x=x, y=y, width=w, height=h,
            min_size=(MIN_W, MIN_H), frameless=True, easy_drag=False, transparent=True, on_top=self.state.on_top,
            hidden=not self.state.visible, background_color="#161618", text_select=True, zoomable=False)
        ev = self.window.events
        ev.moved += self._moved
        ev.resized += self._resized
        ev.shown += self._off_taskbar
        ev.closing += self._closing

    def load(self) -> None:
        if self.window is not None:
            self.window.load_url(self.url)

    def message(self, text: str) -> None:
        if self.window is not None:
            self.window.load_html(_message(text))

    # --- events (pywebview passes logical pixels) ---------------------------------------------------------------
    def _moved(self, x, y) -> None:
        f = self.state.data.get("frame") or [x, y, W, H]
        self.state.data["frame"] = [int(x), int(y), f[2], f[3]]
        self.state.save_soon()

    def _resized(self, width, height) -> None:
        f = self.state.data.get("frame") or [0, 0, width, height]
        self.state.data["frame"] = [f[0], f[1], int(width), int(height)]
        self.state.save_soon()

    def _closing(self):
        """Alt+F4 hides the widget (Show Desktop Widget in the tray brings it back); only Quit ends the app."""
        if self.quitting:
            return True
        self.hide()
        return False

    def _off_taskbar(self) -> None:
        """A tool window: no taskbar button, not in Alt+Tab. Re-shown once so the taskbar notices."""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = self._hwnd()
            if not hwnd:
                return
            GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x80, 0x40000
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if style & WS_EX_TOOLWINDOW:
                return
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
            if self.state.visible:
                user32.ShowWindow(hwnd, 0)   # SW_HIDE
                user32.ShowWindow(hwnd, 4)   # SW_SHOWNOACTIVATE
        except Exception:
            log.exception("Couldn't take the widget off the taskbar")

    def _hwnd(self) -> int:
        try:
            return int(self.window.native.Handle.ToInt64())
        except Exception:
            import ctypes
            return ctypes.windll.user32.FindWindowW(None, TITLE) or 0

    # --- tray actions ---------------------------------------------------------------------------------------------
    def show(self) -> None:
        if self.window is not None:
            self.window.show()
            self.window.restore()       # also brings it back after Win+D (Show desktop) minimized it
        self.state.set(visible=True)

    def hide(self) -> None:
        if self.window is not None:
            self.window.hide()
        self.state.set(visible=False)

    def set_on_top(self, on: bool) -> None:
        if self.window is not None:
            self.window.on_top = on
        self.state.set(on_top=on)

    def reset(self, size_only: bool) -> None:
        if self.window is None:
            return
        f = self.state.data.get("frame") or list(default_frame(_screens()))
        if size_only:
            self.window.resize(W, H)
            self.state.data["frame"] = [f[0], f[1], W, H]
        else:
            x, y, w, h = default_frame(_screens(), f[2], f[3])
            self.window.move(x, y)
            self.state.data["frame"] = [x, y, w, h]
        self.state.save()


def _message(text: str) -> str:
    import html
    return (f'<body style="margin:0;background:rgba(22,22,24,.94);color:#bdbbb4;font:13px system-ui;display:grid;'
            f'place-items:center;height:100vh;border-radius:14px">{html.escape(text)}</body>')


def _alert(text: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, APP_NAME, 0x40)   # MB_ICONINFORMATION
    except Exception:
        log.warning("%s", text)


def icon_image(size: int = 64):
    """The app icon, drawn here so the tray and the .exe (windows/build_app.ps1) share it: a rising line with a dip."""
    from PIL import Image, ImageDraw
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=round(s * 0.22), fill=(42, 120, 214, 255))
    for i, b in enumerate((0.10, 0.16, 0.07, 0.13, 0.19, 0.11, 0.15)):   # month bars
        x = s * (0.16 + i * 0.1)
        d.rectangle([x, s * (0.86 - b), x + s * 0.06, s * 0.86], fill=(255, 255, 255, 110))
    pts = [(s * x, s * (1 - y)) for x, y in ((0.16, 0.40), (0.30, 0.55), (0.42, 0.47), (0.55, 0.62), (0.68, 0.58), (0.84, 0.78))]
    d.line(pts, fill=(255, 255, 255, 255), width=max(2, round(s * 0.08)), joint="curve")
    return img


# ---------------------------------------------------------------- the app
class App:
    def __init__(self) -> None:
        self.status = "Starting…"
        self.widget = Widget(f"{URL}/widget", WIDGET_STATE)
        self.tray = None

    def run(self) -> None:
        import webview
        self.widget.create()
        self.tray = self._tray()
        threading.Thread(target=self.tray.run, name="tray", daemon=True).start()
        storage = CACHE_DIR / "webview"   # WebView2's profile: keeps the widget's own settings (last tab, open stock)
        storage.mkdir(parents=True, exist_ok=True)
        webview.start(self._start_server, gui="edgechromium", private_mode=False, storage_path=str(storage))
        self.widget.state.save()      # the widget window was destroyed (Quit): keep a move made just before it
        self.tray.stop()

    def _start_server(self) -> None:
        """Runs once the window loop is up, on pywebview's thread."""
        up, status, alert = DS.start_server(on_stop=self._set_status)
        self._set_status(status)
        if up:
            self.widget.load()
        else:
            self.widget.message(status)
        if alert:
            _alert(alert)

    def _set_status(self, status: str) -> None:
        self.status = status
        try:
            if self.tray is not None:
                self.tray.update_menu()
        except Exception:   # the tray's own thread may not have drawn the icon yet; the menu reads status when opened
            log.debug("Tray not ready for a menu update", exc_info=True)

    def _tray(self):
        import pystray
        from pystray import Menu, MenuItem as Item
        return pystray.Icon("stock-seasonality", icon_image(64), APP_NAME, Menu(
            Item(lambda _: self.status, None, enabled=False),
            Menu.SEPARATOR,
            Item("Open Dashboard", lambda: self.open("/"), default=True),   # also a click on the icon (right-click: menu)
            Item("Open Compact Panel", lambda: self.open("/widget")),
            Item("Settings (API keys)…", lambda: self.open("/settings")),
            Item("Open Reports Folder", self.open_reports),
            Menu.SEPARATOR,
            Item("Show Desktop Widget", self.toggle_widget, checked=lambda _: self.widget.state.visible),
            Item("Keep Widget Above Windows", self.toggle_on_top, checked=lambda _: self.widget.state.on_top),
            Item("Reload Desktop Widget", self.widget.load),
            Item("Start at Login", self.toggle_login, checked=lambda _: login_enabled()),
            Item("Show Log", lambda: os.startfile(LOG) if LOG.exists() else None),
            Menu.SEPARATOR,
            Item(f"Quit {APP_NAME}", self.quit),
        ))

    def open(self, path: str) -> None:
        webbrowser.open(f"{URL}{path}")

    def open_reports(self) -> None:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(REPORT_DIR)

    def toggle_widget(self) -> None:
        if self.widget.state.visible:
            self.widget.hide()
        else:
            self.widget.show()

    def toggle_on_top(self) -> None:
        self.widget.set_on_top(not self.widget.state.on_top)

    def toggle_login(self) -> None:
        set_login(not login_enabled())

    def quit(self) -> None:
        self.widget.quitting = True
        if self.widget.window is not None:
            self.widget.window.destroy()
        else:
            self.tray.stop()


def check() -> int:
    """--check: start the server (without the background jobs), make sure the widget page and its APIs answer, exit.
    For CI and for troubleshooting a new install."""
    os.environ.setdefault("ANALYST", "off")
    os.environ.setdefault("PREDICTOR", "off")
    up, status, alert = DS.start_server()
    print(status, alert)
    if not up:
        return 1
    try:
        for path, needle in (("/widget?host=win", b"pred-add"), ("/api/predict", b"tracked"), ("/api/ideas", b"cases")):
            with urllib.request.urlopen(f"{URL}{path}", timeout=30) as r:
                body = r.read()
                print(path, r.status, needle in body)
                if r.status != 200 or needle not in body:
                    return 1
    except Exception as e:
        print("check failed:", e)
        return 1
    print("ok")
    return 0


def main() -> None:
    from seasonality.config.settings import load_dotenv

    DS.use_bundled_certificates(FROZEN)
    HOME.mkdir(parents=True, exist_ok=True)
    DS.setup_logging(LOG, FROZEN)     # the packaged app has no console: print() goes to the log
    args = sys.argv[1:]
    if args[:1] == ["--login"]:
        on = args[1:2] != ["off"]
        set_login(on)
        print(f"Start at login {'on' if on else 'off'}: HKCU\\{RUN_KEY}\\{APP_NAME}")
        return
    if args[:1] == ["--check"]:
        load_dotenv()
        sys.exit(check())
    lock = DS.single_instance(LOCK)   # held until the process exits
    if lock is None:
        log.info("%s is already running; this copy exits", APP_NAME)
        return
    load_dotenv()
    log.info("Starting %s; data in %s", APP_NAME, HOME)
    App().run()


if __name__ == "__main__":
    main()
