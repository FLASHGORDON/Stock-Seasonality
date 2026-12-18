#!/bin/bash
# Undo macos/install.sh: stop the login server and remove the widget. Leaves the Übersicht app installed
# (remove it with: brew uninstall --cask ubersicht).
set -uo pipefail

LABEL="com.stockseasonality.dashboard"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
WIDGET="$HOME/Library/Application Support/Übersicht/widgets/stock-seasonality.jsx"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "Stopped the dashboard server."
[ -f "$PLIST" ] && mv "$PLIST" "$HOME/.Trash/" && echo "Moved $PLIST to the Trash."
[ -f "$WIDGET" ] && mv "$WIDGET" "$HOME/.Trash/" && echo "Moved the widget to the Trash."
osascript -e 'tell application "System Events" to if exists login item "Übersicht" then delete login item "Übersicht"' 2>/dev/null \
  && echo "Removed Übersicht from login items."
echo "Done."
