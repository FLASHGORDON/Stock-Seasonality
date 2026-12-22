"""The Windows app's pure parts: where the widget goes, what it remembers, what it runs at login, the page's API.
They run on any system; the registry test runs only on Windows (CI: .github/workflows/windows.yml)."""
import sys

import pytest

from seasonality import desktop_server as DS
from seasonality import desktop_windows as DW

MAIN = (0, 0, 1920, 1080)
SECOND = (1920, 0, 1280, 1024)


def test_default_frame_is_top_right_of_main_screen():
    assert DW.default_frame([MAIN, SECOND]) == (1920 - DW.W - DW.MARGIN, DW.TOP, DW.W, DW.H)
    assert DW.default_frame([]) == (100, 100, DW.W, DW.H)


def test_place_keeps_a_frame_on_any_screen():
    assert DW.place([2500, 200, 360, 700], [MAIN, SECOND]) == (2500, 200, 360, 700)
    assert DW.place([-30, 5, 360, 700], [MAIN]) == (-30, 5, 360, 700)     # header still reachable


def test_place_moves_a_lost_frame_back_but_keeps_its_size():
    # the second display was unplugged
    assert DW.place([2500, 200, 360, 700], [MAIN]) == (1920 - 360 - DW.MARGIN, DW.TOP, 360, 700)


def test_place_handles_missing_bad_and_tiny_frames():
    assert DW.place(None, [MAIN]) == DW.default_frame([MAIN])
    assert DW.place([1, 2], [MAIN]) == DW.default_frame([MAIN])
    assert DW.place([10, 10, 50, 50], [MAIN]) == (10, 10, DW.MIN_W, DW.MIN_H)


def test_widget_state_round_trip_and_corrupt_file(tmp_path):
    f = tmp_path / "w.json"
    s = DW.WidgetState(f)
    assert s.visible and not s.on_top
    s.set(visible=False, on_top=True, frame=[1, 2, 300, 400])
    again = DW.WidgetState(f)
    assert not again.visible and again.on_top and again.data["frame"] == [1, 2, 300, 400]
    f.write_text("{not json")
    assert DW.WidgetState(f).data == {}


def test_moves_and_resizes_update_the_frame(tmp_path):
    w = DW.Widget("http://x/widget", tmp_path / "w.json")
    w._moved(40, 50)
    w._resized(300, 500)
    w._moved(60, 70)
    assert w.state.data["frame"] == [60, 70, 300, 500]
    w.state._timer.cancel()
    assert w.url == "http://x/widget?host=win"


class FakeWindow:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a: self.calls.append((name, *a))


def test_closing_hides_unless_quitting(tmp_path):
    w = DW.Widget("http://x/widget", tmp_path / "w.json")
    w.window = FakeWindow()
    assert w._closing() is False                 # Alt+F4: cancelled, hidden
    assert ("hide",) in w.window.calls and not w.state.visible
    w.quitting = True
    assert w._closing() is True


def test_page_api(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(DW.webbrowser, "open", opened.append)
    w = DW.Widget("http://x/widget", tmp_path / "w.json")
    w.window = FakeWindow()
    api = DW._Api(w)
    api.open("http://127.0.0.1:8060/ideas")
    api.open("file:///C:/Windows/System32/calc.exe")
    api.open("javascript:alert(1)")
    assert opened == ["http://127.0.0.1:8060/ideas"]
    api.resize(100.6, 2000.2)
    assert w.window.calls[-1] == ("resize", DW.MIN_W, 2000)
    monkeypatch.setattr(DW, "_screens", lambda: [MAIN])
    api.reset_size()
    assert w.window.calls[-1] == ("resize", DW.W, DW.H)
    api.reset_position()
    assert w.window.calls[-1] == ("move", 1920 - DW.W - DW.MARGIN, DW.TOP)
    # only the page's four calls are public: pywebview exposes every name without a leading _
    assert sorted(n for n in dir(api) if not n.startswith("_")) == ["open", "reset_position", "reset_size", "resize"]


def test_login_command(tmp_path):
    assert DW.login_command(frozen=True, executable=r"C:\Apps\Stock Seasonality\Stock Seasonality.exe") \
        == r'"C:\Apps\Stock Seasonality\Stock Seasonality.exe"'
    py = tmp_path / "python.exe"
    assert DW.login_command(frozen=False, executable=str(py)) == f'"{py}" -m seasonality.desktop_windows'
    (tmp_path / "pythonw.exe").touch()           # the windowless one, when the venv has it
    assert DW.login_command(frozen=False, executable=str(py)) == f'"{tmp_path / "pythonw.exe"}" -m seasonality.desktop_windows'


def test_icon_image():
    img = DW.icon_image(32)
    assert img.size == (32, 32) and img.mode == "RGBA"
    assert img.getpixel((16, 16))[3] == 255 and img.getpixel((0, 0))[3] == 0   # rounded corners


def test_single_instance(tmp_path):
    lock = tmp_path / "sub" / ".lock"
    first = DS.single_instance(lock)
    assert first is not None
    assert DS.single_instance(lock) is None
    first.close()
    again = DS.single_instance(lock)
    assert again is not None
    again.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_login_registry_round_trip(monkeypatch):
    import winreg
    key = r"Software\StockSeasonalityTest\Run"   # not the real Run key: a developer's own setting stays as it is
    winreg.CreateKey(winreg.HKEY_CURRENT_USER, key).Close()
    monkeypatch.setattr(DW, "RUN_KEY", key)
    try:
        assert not DW.login_enabled()
        DW.set_login(True)
        assert DW.login_enabled()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            assert winreg.QueryValueEx(k, DW.APP_NAME)[0] == DW.login_command()
        DW.set_login(False)
        DW.set_login(False)                      # already off: fine
        assert not DW.login_enabled()
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\StockSeasonalityTest")
