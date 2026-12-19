#!/bin/bash
# Build "Stock Seasonality.app" and a drag-to-Applications disk image, dist/Stock-Seasonality-<version>.dmg.
#
#   macos/build_app.sh
#
# The app runs on Macs with the same chip as the one that built it (Apple Silicon or Intel). Build on each kind
# to ship both.
#
# Signing: by default the app is ad-hoc signed, so on another Mac Gatekeeper asks the user to approve it once
# (see README → Install the Mac app). To sign and notarize with an Apple Developer ID instead, set:
#   SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)"
#   NOTARY_PROFILE=<name>   # once: xcrun notarytool store-credentials <name> --apple-id ... --team-id ...
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)"
# A Rosetta (Intel) shell or uv on Apple Silicon would otherwise make the build tools pick their Intel halves.
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then ARCH=arm64; else ARCH=x86_64; fi
BUILD="$ROOT/build/macos"
# Build in a separate environment on uv's standalone Python, which runs on old macOS versions. A Homebrew Python
# is compiled for the Mac it's on (e.g. macOS 26 only), and the app would inherit that.
VENV="$BUILD/venv"
PY=(/usr/bin/arch "-$ARCH" "$VENV/bin/python")
[ "$ARCH" = arm64 ] && UVARCH=aarch64 || UVARCH=x86_64
APP="$ROOT/dist/Stock Seasonality.app"
DMG="$ROOT/dist/Stock-Seasonality-$VERSION-$ARCH.dmg"

echo "1/5  Dependencies (standalone Python 3.13 in build/macos/venv)"
export UV_PROJECT_ENVIRONMENT="$VENV"
uv sync --group app --no-dev --frozen --python-preference only-managed --python "cpython-3.13-macos-$UVARCH-none"

echo "2/5  Icons"
"${PY[@]}" macos/app/make_icons.py "$BUILD/icons"

echo "3/5  App bundle (PyInstaller)"
rm -rf "$APP" "$ROOT/dist/Stock Seasonality"
SS_ICONS="$BUILD/icons" SS_VERSION="$VERSION" "${PY[@]}" -m PyInstaller --noconfirm --clean \
  --workpath "$BUILD/pyinstaller" --distpath "$ROOT/dist" macos/app/StockSeasonality.spec
rm -rf "$ROOT/dist/Stock Seasonality"   # the unbundled copy PyInstaller leaves next to the .app

echo "4/5  Signing"
if [ -n "${SIGN_IDENTITY:-}" ]; then
  codesign --force --deep --options runtime --timestamp --sign "$SIGN_IDENTITY" "$APP"
else
  codesign --force --deep --sign - "$APP"
fi
codesign --verify --deep --strict "$APP"

echo "5/5  Disk image"
STAGE="$BUILD/dmg"
rm -rf "$STAGE" "$DMG"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Stock Seasonality" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null

if [ -n "${SIGN_IDENTITY:-}" ] && [ -n "${NOTARY_PROFILE:-}" ]; then
  echo "     Notarizing (takes a few minutes)"
  codesign --force --sign "$SIGN_IDENTITY" "$DMG"
  xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG"
fi

echo
MINOS="$(find "$APP" \( -name '*.so' -o -name '*.dylib' \) -exec otool -l {} \; | awk '/minos/{print $2}' | sort -V | tail -1)"
echo "Built (runs on macOS $MINOS or later):"
echo "  $APP"
echo "  $DMG  ($(du -h "$DMG" | cut -f1))"
