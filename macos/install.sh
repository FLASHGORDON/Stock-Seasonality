#!/bin/bash
# Set up the Stock Seasonality desktop widget on macOS:
#   1. a LaunchAgent that starts the dashboard server at login (127.0.0.1:8060, this Mac only)
#   2. Übersicht (free desktop-widget app, via Homebrew) + the widget, also started at login
# Re-running is safe. Undo with macos/uninstall.sh.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8060}"
LABEL="com.stockseasonality.dashboard"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/stock-seasonality.log"
WIDGETS="$HOME/Library/Application Support/Übersicht/widgets"
PY="$APP_DIR/.venv/bin/python"

if [ ! -x "$PY" ]; then
  echo "No virtualenv at $APP_DIR/.venv. Run uv sync first (see README → Setup)." >&2
  exit 1
fi

echo "1/3  Dashboard server at login → http://127.0.0.1:$PORT"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string><string>main.py</string><string>serve</string>
    <string>--host</string><string>127.0.0.1</string><string>--port</string><string>$PORT</string>
  </array>
  <key>WorkingDirectory</key><string>$APP_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
# bootout returns before the old job is gone; bootstrapping too early fails with "5: Input/output error".
for _ in $(seq 1 20); do
  launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break
  sleep 0.5
done
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo "2/3  Übersicht"
if [ ! -d "/Applications/Übersicht.app" ]; then
  brew install --cask ubersicht
fi
mkdir -p "$WIDGETS"
sed "s#http://127.0.0.1:8060#http://127.0.0.1:$PORT#" "$APP_DIR/macos/stock-seasonality.jsx" > "$WIDGETS/stock-seasonality.jsx"

echo "3/3  Start Übersicht at login"
osascript <<'OSA' || echo "     Couldn't add the login item automatically. In Übersicht's menu-bar icon, tick 'Launch Übersicht when I login'."
tell application "System Events"
  if not (exists login item "Übersicht") then
    make login item at end with properties {path:"/Applications/Übersicht.app", hidden:true}
  end if
end tell
OSA
open -a "Übersicht"

echo
echo "Done. The widget appears at the top right of your desktop within ~30 seconds."
echo "  Full dashboard: http://127.0.0.1:$PORT     Widget page: http://127.0.0.1:$PORT/widget"
echo "  Server log:     $LOG"
echo "  After code changes: launchctl kickstart -k gui/$(id -u)/$LABEL"
