# PyInstaller spec for the Windows app, a folder with "Stock Seasonality.exe". Build with windows/build_app.ps1.
# SPECPATH is this folder; SS_ICON is the .ico make_icon.py wrote.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[0]
ICON = os.environ["SS_ICON"]
MAC_ONLY = ("seasonality.desktop", "seasonality.desktop_widget")   # the macOS menu bar app and its panel

datas = [
    (str(ROOT / "seasonality" / "web" / "static"), "seasonality/web/static"),
    (str(ROOT / "seasonality" / "sec" / "filers.json"), "seasonality/sec"),        # trader-copycat's data files
    (str(ROOT / "seasonality" / "sec" / "share_classes.json"), "seasonality/sec"),
    (str(ROOT / "seasonality" / "sec" / "LICENSE"), "seasonality/sec"),
]
datas += collect_data_files("reportlab")      # fonts used by the PDF reports
datas += collect_data_files("yfinance")
datas += collect_data_files("curl_cffi")
datas += collect_data_files("certifi")         # CA bundle for the SEC requests (urllib)
datas += collect_data_files("webview")         # pywebview's JavaScript and its WebView2 DLLs
datas += collect_data_files("pythonnet")       # Python.Runtime.dll, which pywebview's WinForms window runs on
datas += collect_data_files("clr_loader")
binaries = collect_dynamic_libs("webview") + collect_dynamic_libs("clr_loader")

a = Analysis(
    [str(ROOT / "windows" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=datas,
    binaries=binaries,
    hiddenimports=collect_submodules("seasonality", filter=lambda name: name not in MAC_ONLY)
    + collect_submodules("waitress")
    + ["webview.platforms.winforms", "webview.platforms.edgechromium", "clr", "pystray._win32"],
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide6", "IPython", "pytest", "matplotlib.backends.backend_qt",
              "rumps", "AppKit", "Foundation", "WebKit", "objc", *MAC_ONLY],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Stock Seasonality", console=False, icon=ICON)
coll = COLLECT(exe, a.binaries, a.datas, name="Stock Seasonality")
