[← README](../README.md)

# Install the Mac app (no coding needed)

1. Open **Stock-Seasonality-<version>-arm64.dmg** and drag **Stock Seasonality** into **Applications**.
2. Open it from Applications. The first time, macOS says it can't check the app for malware, because it isn't from
   the App Store. Click **Done**, then go to **System Settings → Privacy & Security**, scroll down, and click
   **Open Anyway** next to "Stock Seasonality". (On macOS 14 and earlier you can instead right-click the app → **Open**.)
3. A chart icon appears in the menu bar and the widget appears on your desktop. That's it. The full dashboard is
   under **Open Dashboard** in the menu.

The menu-bar icon has everything else:

| Menu item | What it does |
|---|---|
| Open Dashboard | the full dashboard in your browser (http://127.0.0.1:8060) |
| Open Compact Panel | the widget's panel in a browser tab |
| Settings (API keys)… | paste optional keys: Claude (Ask Claude, written [Ideas](ideas.md)), FRED (CPI dates), Trading 212 Practice (paper trading) |
| Open Reports Folder | PDFs you downloaded, in Documents → Stock Seasonality Reports |
| Show Desktop Widget | the widget on your desktop, behind your windows (on by default; ⌘W in the menu toggles it) |
| Keep Widget Above Windows | float it over your windows instead |
| Reload Desktop Widget | reload its page |
| Use the Übersicht Widget Instead… | the older widget, run by the free Übersicht app |
| Start at Login | start the app when you log in |
| Show Log | the app's log, for troubleshooting |

The app only listens on this Mac, not your network. Its data (price cache, your saved picks, paper-trade journal, API
keys) is in `~/Library/Application Support/Stock Seasonality/`. To uninstall, quit it from the menu bar, turn off
**Start at Login** first if you turned it on, drag the app to the Trash, and delete that folder.

The app needs an Apple Silicon Mac (M1 or later) with macOS 14 Sonoma or newer. For an Intel Mac, build it on an Intel Mac (see below).

## Building the app

```bash
macos/build_app.sh     # → dist/Stock Seasonality.app and dist/Stock-Seasonality-<version>-<arch>.dmg
```

It installs the `app` dependency group (PyInstaller, rumps), draws the icons, bundles Python and every dependency into
the app, signs it and makes the disk image. Share the `.dmg`. The menu-bar code is `seasonality/desktop.py`; to run it
from source: `uv run --group app python -m seasonality.desktop`.

By default the app is ad-hoc signed, so everyone who installs it has to click **Open Anyway** once (step 2). To skip that,
sign and notarize it with an Apple Developer ID ($99/year Apple Developer Program):

```bash
xcrun notarytool store-credentials notary --apple-id you@example.com --team-id TEAMID   # once
SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" NOTARY_PROFILE=notary macos/build_app.sh
```

If you use `macos/install.sh` ([desktop widget](desktop-widget.md)), its login server already uses port 8060, and the app uses that server instead
of starting its own. Run `macos/uninstall.sh` first if you want the app to run its own copy.
