[← README](../README.md)

# Run Stock Seasonality on Windows

There are two ways to run it. Both give you the desktop widget, the dashboard in your browser and an icon by the clock.

| | Who it's for | You need |
|---|---|---|
| [A. The app](#a-the-app-no-coding) | anyone | Windows 10 or 11 (64-bit) and a free GitHub account to download it |
| [B. From source](#b-from-source) | developers, or to get the newest code and the terminal commands | the same, plus Git and uv (installed in step B1) |

The widget draws with Microsoft Edge WebView2, which comes with Windows 11 and up-to-date Windows 10.

## A. The app (no coding)

### A1. Download it

Every update to the project builds the app on GitHub. Until it's published on a Releases page, download it from
the latest build:

1. Sign in to [GitHub](https://github.com/login) (free account). GitHub only gives build downloads to signed-in users.
2. Open the [Windows app builds](https://github.com/FLASHGORDON/Stock-Seasonality/actions/workflows/windows.yml?query=branch%3Amain+is%3Asuccess)
   and click the top run (the newest one with a green tick).
3. Scroll down to **Artifacts** and click **stock-seasonality-windows-x64** (about 70 MB). Each build stays
   downloadable for 90 days.

### A2. Unzip it (twice)

GitHub wraps the download in a zip of its own, so there is a zip inside the zip.

1. In **Downloads**, right-click **stock-seasonality-windows-x64.zip** → **Extract All…** → **Extract**.
2. In the folder that opens, right-click **Stock-Seasonality-<version>-windows-x64.zip** → **Extract All…** →
   **Browse…**, pick where to keep the app (for example your user folder, or a folder you make for apps), and
   click **Extract**.

You now have a **Stock Seasonality** folder with **Stock Seasonality.exe** and an `_internal` folder. Keep them
together: the `.exe` doesn't run on its own or from inside the zip.

### A3. Open it

Double-click **Stock Seasonality.exe**. The first time, Windows SmartScreen says "Windows protected your PC", because
the app isn't code-signed. Click **More info** → **Run anyway**. It only asks once.

After a few seconds:

- **The widget** appears at the top right of your screen.
- **A chart icon** appears by the clock. If you don't see it, click the **^** arrow next to the clock. You can drag
  the icon out of there to keep it in view.

To start it with Windows, right-click the icon and tick **Start at Login**. To pin it to Start, right-click the `.exe` →
**Pin to Start**.

### A4. Add your keys (optional)

Everything works without keys. They add extras: right-click the tray icon → **Settings (API keys)…**.

- Claude: Ask Claude, and written [Ideas](ideas.md)
- FRED: CPI release dates
- Trading 212 Practice: paper trading
- your SEC contact: filings and 13F holdings

### Using it

Right-click the tray icon for its menu. A plain click opens the dashboard.

| Menu item | What it does |
|---|---|
| Open Dashboard | the full dashboard in your browser (http://127.0.0.1:8060) |
| Open Compact Panel | the widget's panel in a browser tab |
| Settings (API keys)… | paste the optional keys above |
| Open Reports Folder | PDFs you downloaded, in Documents → Stock Seasonality Reports |
| Show Desktop Widget | the widget on your desktop (on by default) |
| Keep Widget Above Windows | float it over your windows instead of sitting among them |
| Reload Desktop Widget | reload its page |
| Start at Login | start the app when you sign in to Windows |
| Show Log | the app's log, for troubleshooting |
| Quit Stock Seasonality | stop the app and the widget |

**The widget:**

- **Move it** by dragging its header (the "Stock Seasonality" title). Double-click the header to put it back at the top right.
- **Resize it** by dragging the grip in its bottom-right corner. Double-click the grip for the default size.
- It remembers where you left it and stays off the taskbar and Alt+Tab.
- Alt+F4 only hides it; **Show Desktop Widget** brings it back.
- Links in it open in your default browser.

The app only listens on this PC, not your network.

### Update or uninstall

- **Update:** quit it from the tray icon, delete the old **Stock Seasonality** folder, and download and unzip the new
  one in the same place (A1–A2). Your data and keys are kept.
- **Uninstall:** untick **Start at Login**, quit it, and delete its folder. To remove your data too, delete
  `%APPDATA%\Stock Seasonality` (price cache, saved picks, paper-trade journal, API keys) and
  `%LOCALAPPDATA%\Stock Seasonality` (the log). Paste each into the File Explorer address bar to open it. Your PDFs
  stay in Documents → Stock Seasonality Reports.

## B. From source

Run these in **PowerShell** (Start → type "PowerShell" → open **Windows PowerShell** or **Terminal**).

### B1. Install Git and uv

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
```

Then close PowerShell and open a new one, so it finds the new commands. (No `winget`? Install Git from
[git-scm.com](https://git-scm.com/download/win), and uv with
`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`.)

uv installs Python for you, so you don't need to install Python separately.

### B2. Get the code

```powershell
cd $HOME
git clone https://github.com/FLASHGORDON/Stock-Seasonality.git
cd Stock-Seasonality
```

### B3. Run the app (widget and tray icon)

```powershell
uv sync --group app
uv run --group app python -m seasonality.desktop_windows
```

The first `uv sync` downloads Python and every package, which takes a minute or two. The widget and the tray icon
then appear as in A3. The app runs until you quit it from the tray icon (closing PowerShell also stops it).

To keep it running without a PowerShell window, and start it whenever you sign in:

```powershell
powershell -ExecutionPolicy Bypass -File windows\install.ps1     # starts it now and at every sign-in
powershell -ExecutionPolicy Bypass -File windows\uninstall.ps1   # stops it and undoes that
```

From source, your data stays in the project folder (`cache\`, `reports\` and `.env` for your keys).

### B4. The dashboard and terminal commands

These work the same as on a Mac; see [Terminal](terminal.md) for all of them.

```powershell
uv run main.py serve           # the dashboard at http://localhost:8050
uv run main.py analyze NVDA    # a PDF report, written to reports\
```

`serve` makes the dashboard reachable from other devices on your network, so the first time Windows Defender
Firewall asks whether to allow Python. Choose **Private networks** only. Or click **Cancel** and run
`uv run main.py serve --host 127.0.0.1` to keep it on this PC only.

### B5. Get updates

Quit the app from the tray icon, then:

```powershell
git pull
uv sync --group app
```

Then start it again (B3).

### Other switches

```powershell
uv run --group app python -m seasonality.desktop_windows --login on   # or off: start at sign-in
uv run --group app python -m seasonality.desktop_windows --check      # start, check the widget page and its data, exit
```

`--check` prints `ok` if the server starts and the widget's page and data answer. It also works on the app:
`& ".\Stock Seasonality.exe" --check` from its folder writes its result to the log.

## Troubleshooting

| What you see | What to do |
|---|---|
| "Windows protected your PC" | **More info → Run anyway** (A3). The app isn't code-signed. |
| No icon by the clock | Click the **^** arrow next to the clock. It may take a few seconds to appear after you open the app. |
| No widget | Right-click the tray icon → tick **Show Desktop Widget**. If it's ticked, untick and tick it again. |
| The widget is off screen (e.g. after unplugging a monitor) | Quit and reopen the app: it moves a widget it can't see back to the main screen. |
| The widget stays blank | Install the **Evergreen** WebView2 Runtime from Microsoft's [WebView2 page](https://developer.microsoft.com/microsoft-edge/webview2/), then reopen the app. |
| "Port 8060 is in use by another app" | Another program uses that port. Quit it, or run from source with a different port: `$env:STOCK_SEASONALITY_PORT=8061` before B3. |
| Opening the app does nothing | It's probably already running: look for its tray icon. Only one copy runs at a time. |
| The antivirus quarantines the `.exe` | Unsigned apps built with PyInstaller are sometimes flagged by mistake. Restore it, or run from source (B). |
| Anything else | Right-click the tray icon → **Show Log**, or open `%LOCALAPPDATA%\Stock Seasonality\Logs` (the app) |

## Building the app

```powershell
powershell -ExecutionPolicy Bypass -File windows\build_app.ps1
# → dist\Stock Seasonality\Stock Seasonality.exe and dist\Stock-Seasonality-<version>-windows-x64.zip
```

It installs the `app` dependency group into `build\windows\venv`, draws the icon, and bundles Python and every
dependency next to the `.exe` (PyInstaller, `windows\StockSeasonality.spec`). Share the zip.

The [Windows workflow](../.github/workflows/windows.yml) runs on every push to `main` and on every pull request. It:
- runs the tests on Windows;
- builds the zip and checks that the packaged app starts (`--check`);
- keeps the zip as that run's download (A1).

The app isn't code-signed, so SmartScreen asks once on each PC (A3). Signing needs a code-signing certificate;
`signtool sign` the `.exe` before zipping.

## How it's built

`seasonality/desktop_windows.py` is the Windows counterpart of `desktop.py` (menu bar) and `desktop_widget.py` (the
panel). Both apps share `desktop_server.py`: it starts the server or uses one already running, holds the one-copy
lock, and sets up logging.

- **The widget** is the `/widget` page in a frameless, transparent [pywebview](https://pywebview.flowrl.com/) window
  (WebView2). It loads `/widget?host=win`, and the page then:
  - makes its header the drag region and adds the resize grip and the Open ↗ button;
  - uses a near-opaque background, because nothing blurs behind a window on Windows;
  - opens links through `window.pywebview.api.open`.

  The page can call only `open`, `resize`, `reset_position` and `reset_size`.
- **The tray icon** is [pystray](https://github.com/moses-palmer/pystray), on its own thread.
- **What it remembers:** position, size, shown and on-top are kept in `desktop_widget.json`. The widget's own
  settings (last tab, open stock) are in WebView2's profile under `cache\webview\`. A saved position on a display
  that's gone is moved back to the main screen.
