#!/bin/bash
# Set up Stock Seasonality on this Mac from the source tree:
#   1. the app's packages (menu bar + native desktop widget)
#   2. a LaunchAgent that starts the menu-bar app at login and restarts it if it crashes. The app runs the dashboard
#      server (127.0.0.1:8060, this Mac only) and draws the desktop widget. Quit from its menu to stop it.
#   3. removes the older setup: the server-only LaunchAgent and the Übersicht widget and login item
# Re-running is safe. Undo with macos/uninstall.sh.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8060}"
LABEL="com.stockseasonality.app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
OLD_LABEL="com.stockseasonality.dashboard"
OLD_PLIST="$HOME/Library/LaunchAgents/$OLD_LABEL.plist"
OLD_WIDGET="$HOME/Library/Application Support/Übersicht/widgets/stock-seasonality.jsx"
LOG="$HOME/Library/Logs/Stock Seasonality.log"
PY="$APP_DIR/.venv/bin/python"
DOMAIN="gui/$(id -u)"

stop() {  # bootout returns before the job is gone; bootstrapping too early fails with "5: Input/output error"
  launchctl bootout "$DOMAIN/$1" 2>/dev/null || true
  for _ in $(seq 1 20); do
    launchctl print "$DOMAIN/$1" >/dev/null 2>&1 || break
    sleep 0.5
  done
}

echo "1/3  Packages (menu bar + desktop widget)"
if ! "$PY" -c "import rumps, WebKit" 2>/dev/null; then
  if ! command -v uv >/dev/null; then
    echo "Install uv first (see README → Setup), then run this again." >&2
    exit 1
  fi
  (cd "$APP_DIR" && uv sync --group app)
fi

echo "2/3  Remove the older setup (server-only login job, Übersicht widget)"
stop "$OLD_LABEL"
rm -f "$OLD_PLIST"
[ -f "$OLD_WIDGET" ] && mv "$OLD_WIDGET" "$HOME/.Trash/stock-seasonality.jsx" && echo "     Moved the Übersicht widget to the Trash."
osascript -e 'tell application "System Events" to if exists login item "Übersicht" then delete login item "Übersicht"' >/dev/null 2>&1 \
  && echo "     Übersicht no longer starts at login." \
  || echo "     Couldn't check Übersicht's login item; untick 'Launch Übersicht when I login' in its menu if it's on."
pkill -x "Übersicht" 2>/dev/null && echo "     Quit Übersicht (still installed; brew uninstall --cask ubersicht removes it)." || true

echo "3/3  Start Stock Seasonality at login and keep it running"
stop "$LABEL"
pkill -f "python -m seasonality.desktop" 2>/dev/null || true   # a copy started by hand
STOCK_SEASONALITY_PORT="$PORT" "$PY" -m seasonality.desktop --login on >/dev/null
launchctl bootstrap "$DOMAIN" "$PLIST"

echo
echo "Done. The menu-bar icon and the desktop widget appear in a few seconds."
echo "  Full dashboard: http://127.0.0.1:$PORT   (or Open Dashboard in the menu)"
echo "  Log:            $LOG"
echo "  After code changes: launchctl kickstart -k $DOMAIN/$LABEL"
