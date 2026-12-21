#!/bin/bash
# Undo macos/install.sh: stop Stock Seasonality and don't start it at login. Also cleans up the older setup
# (server-only login job, Übersicht widget). Leaves the Übersicht app installed (brew uninstall --cask ubersicht).
set -uo pipefail

DOMAIN="gui/$(id -u)"
for LABEL in com.stockseasonality.app com.stockseasonality.dashboard; do
  PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null && echo "Stopped $LABEL."
  [ -f "$PLIST" ] && mv "$PLIST" "$HOME/.Trash/" && echo "Moved $PLIST to the Trash."
done
WIDGET="$HOME/Library/Application Support/Übersicht/widgets/stock-seasonality.jsx"
[ -f "$WIDGET" ] && mv "$WIDGET" "$HOME/.Trash/" && echo "Moved the Übersicht widget to the Trash."
osascript -e 'tell application "System Events" to if exists login item "Übersicht" then delete login item "Übersicht"' 2>/dev/null \
  && echo "Removed Übersicht from login items."
echo "Done."
