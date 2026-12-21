# PyInstaller spec for "Stock Seasonality.app". Build with macos/build_app.sh, not directly.
# SPECPATH is this folder; ICONS is where make_icons.py wrote AppIcon.icns and menubar*.png.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
ICONS = Path(os.environ["SS_ICONS"])
VERSION = os.environ.get("SS_VERSION", "0.1.0")

datas = [
    (str(ROOT / "seasonality" / "web" / "static"), "seasonality/web/static"),
    (str(ROOT / "seasonality" / "sec" / "filers.json"), "seasonality/sec"),        # trader-copycat's data files
    (str(ROOT / "seasonality" / "sec" / "share_classes.json"), "seasonality/sec"),
    (str(ROOT / "seasonality" / "sec" / "LICENSE"), "seasonality/sec"),
    (str(ROOT / "macos" / "stock-seasonality.jsx"), "macos"),
    (str(ICONS / "menubar.png"), "macos"),
]
datas += collect_data_files("reportlab")      # fonts used by the PDF reports
datas += collect_data_files("yfinance")
datas += collect_data_files("curl_cffi")
datas += collect_data_files("certifi")         # CA bundle for the SEC requests (urllib)

a = Analysis(
    [str(ROOT / "macos" / "app" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=collect_submodules("seasonality") + collect_submodules("waitress"),
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide6", "IPython", "pytest", "matplotlib.backends.backend_qt"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Stock Seasonality", console=False,
          argv_emulation=False, target_arch=None, codesign_identity=None, entitlements_file=None)
coll = COLLECT(exe, a.binaries, a.datas, name="Stock Seasonality")
app = BUNDLE(
    coll,
    name="Stock Seasonality.app",
    icon=str(ICONS / "AppIcon.icns"),
    bundle_identifier="com.stockseasonality.app",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": "Stock Seasonality",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSUIElement": True,                 # menu-bar app: no Dock icon
        "LSMinimumSystemVersion": "14.0",  # numpy's Apple Silicon wheels need macOS 14
        "NSHumanReadableCopyright": "Educational tool, not investment advice.",
        "NSAppleEventsUsageDescription": "Opens Übersicht when you add the desktop widget.",
    },
)
