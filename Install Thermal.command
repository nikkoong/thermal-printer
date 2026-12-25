#!/bin/bash
# Double-click to install or update Thermal.app. You only need Terminal for this one step.
set -euo pipefail
cd "$(dirname "$0")"

finish() {
  code=$?
  echo
  if [ "$code" -ne 0 ]; then
    echo "Thermal wasn’t installed. The message above says why."
  fi
  echo "You can close this window."
}
trap finish EXIT

echo "Installing Thermal…"

if ! xcrun --find swiftc >/dev/null 2>&1; then
  echo "Thermal needs Apple’s free command line tools. Click Install in the window that opens,"
  echo "then double-click “Install Thermal” again when it’s done."
  xcode-select --install || true
  exit 1
fi

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v uv >/dev/null; then
  read -r -p "Thermal needs uv, a free tool from astral.sh that installs Python. Install it? [y/N] " answer
  case "$answer" in
    [yY]*) curl -LsSf https://astral.sh/uv/install.sh | sh ;;
    *) exit 1 ;;
  esac
fi

# The service gets its own copy, so the app keeps working if this folder moves.
support="$HOME/Library/Application Support/Thermal"
osascript -e 'if application id "io.github.nikkoong.thermal" is running then tell application id "io.github.nikkoong.thermal" to quit' >/dev/null 2>&1 || true
echo "• Setting up the print service"
mkdir -p "$support"
UV_PROJECT_ENVIRONMENT="$support/venv" uv sync --quiet --frozen --no-dev --no-editable --reinstall-package thermal-printer

echo "• Building the app"
build="$(mktemp -d)"
app="$build/Thermal.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" "$build/Thermal.iconset"
cp mac/Info.plist "$app/Contents/Info.plist"
for size in 16 32 128 256; do
  sips -z $size $size mac/icon.png --out "$build/Thermal.iconset/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) mac/icon.png --out "$build/Thermal.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$build/Thermal.iconset" -o "$app/Contents/Resources/Thermal.icns"
xcrun swiftc -O -swift-version 5 -parse-as-library -target "$(uname -m)-apple-macos13.0" \
  mac/Thermal.swift -o "$app/Contents/MacOS/Thermal"
codesign --force --sign - "$app"

target="/Applications"
[ -w "$target" ] || target="$HOME/Applications"
mkdir -p "$target"
rm -rf "$target/Thermal.app"
mv "$app" "$target/"
rm -rf "$build"

echo "• Opening Thermal"
open "$target/Thermal.app"
echo
echo "Done. Thermal is in your Applications folder; from now on, open it from there or Spotlight."
echo "To start it with your Mac, click its menu bar icon and choose Open at Login."
