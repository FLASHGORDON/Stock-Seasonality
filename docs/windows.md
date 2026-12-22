[← README](../README.md)

# The Windows app

The same desktop widget and dashboard as the [Mac app](mac-app.md), on Windows 10 or 11 (64-bit). The widget is a
borderless, see-through panel on your desktop; the rest is in an icon by the clock.

## Install (no coding needed)

1. Unzip **Stock-Seasonality-<version>-windows-x64.zip** somewhere you keep apps, for example
   `C:\Users\<you>\Apps\`. Keep the folder together: the `.exe` needs the files next to it.
2. Open **Stock Seasonality.exe** in that folder. The first time, Windows SmartScreen says it protected your PC,
   because the app isn't code-signed. Click **More info → Run anyway**.
3. The widget appears at the top right of your screen, and a chart icon appears by the clock (if you don't see it,
   it's under the **^** arrow; drag it out to keep it in view). Turn on **Start at Login** in its menu to have it
   start with Windows.

Right-click the icon (or click it) for the menu. A double-click opens the dashboard.

| Menu item | What it does |
|---|---|
| Open Dashboard | the full dashboard in your browser (http://127.0.0.1:8060) |
| Open Compact Panel | the widget's panel in a browser tab |
| Settings (API keys)… | paste optional keys: Claude (Ask Claude, written [Ideas](ideas.md)), FRED (CPI dates), Trading 212 Practice (paper trading) |
| Open Reports Folder | PDFs you downloaded, in Documents → Stock Seasonality Reports |
| Show Desktop Widget | the widget on your desktop (on by default) |
| Keep Widget Above Windows | float it over your windows instead of sitting among them |
| Reload Desktop Widget | reload its page |
| Start at Login | start the app when you sign in to Windows |
| Show Log | the app's log, for troubleshooting |
| Quit Stock Seasonality | stop the app and the widget |

**The widget.** Drag it by its header (the "Stock Seasonality" title) to move it; double-click the header to put it
back at the top right. Drag the grip in its bottom-right corner to resize it; double-click the grip for the default
size. It remembers where you left it, stays off the taskbar and Alt+Tab, and Alt+F4 only hides it (**Show Desktop
Widget** brings it back). Links in it open in your default browser.

The app only listens on this PC, not your network. Its data (price cache, your saved picks, paper-trade journal, API
keys) is in `%APPDATA%\Stock Seasonality\` and its log in `%LOCALAPPDATA%\Stock Seasonality\Logs\`. To uninstall,
turn off **Start at Login**, quit it from its menu, delete its folder, and delete those two folders.

The widget draws with Microsoft Edge WebView2, which comes with Windows 11 and up-to-date Windows 10. If the widget
stays blank, install the "Evergreen" WebView2 Runtime from Microsoft.

## Run it from source

```powershell
uv sync --group app                                    # adds pywebview and pystray on Windows
uv run --group app python -m seasonality.desktop_windows
```

Or `windows\install.ps1`, which does the same, starts it at every sign-in and starts it now
(`powershell -ExecutionPolicy Bypass -File windows\install.ps1`); `windows\uninstall.ps1` undoes it. From source the
data stays in the project folder (`cache\`, `reports\`, `.env`), as for `main.py`.

Other switches:

```powershell
python -m seasonality.desktop_windows --login on      # or off: start at sign-in (HKCU\...\CurrentVersion\Run)
python -m seasonality.desktop_windows --check         # start the server, check the widget page and its APIs, exit 0 or 1
```

## Building the app

```powershell
powershell -ExecutionPolicy Bypass -File windows\build_app.ps1
# → dist\Stock Seasonality\Stock Seasonality.exe and dist\Stock-Seasonality-<version>-windows-x64.zip
```

It installs the `app` dependency group into `build\windows\venv`, draws the icon, and bundles Python and every
dependency next to the `.exe` (PyInstaller, `windows\StockSeasonality.spec`). Share the zip. The
[Windows workflow](../.github/workflows/windows.yml) runs the tests on Windows, builds the zip, checks that the
packaged app starts (`--check`), and keeps the zip as a download on each run.

The app isn't code-signed, so SmartScreen asks once on each PC (step 2). Signing needs a code-signing certificate;
`signtool sign` the `.exe` before zipping.

## How it's built

`seasonality/desktop_windows.py` is the Windows counterpart of `desktop.py` (menu bar) and `desktop_widget.py` (the
panel); both apps share `desktop_server.py` (start the server or use one already running, the one-copy lock, logging).

- The widget is the `/widget` page in a frameless, transparent [pywebview](https://pywebview.flowrl.com/) window
  (WebView2). It loads `/widget?host=win`, and the page then makes its header the drag region, adds the resize grip
  and the Open ↗ button, uses a near-opaque background (nothing blurs behind it on Windows), and opens links through
  `window.pywebview.api.open`. The page can call only `open`, `resize`, `reset_position` and `reset_size`.
- The tray icon is [pystray](https://github.com/moses-palmer/pystray), on its own thread.
- Position, size, shown and on-top are kept in `desktop_widget.json`; the widget's own settings (last tab, open
  stock) are in WebView2's profile under `cache\webview\`. A saved position on a display that's gone is moved back
  to the main screen.
