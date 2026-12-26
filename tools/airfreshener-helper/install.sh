#!/bin/bash
# Builds the helper app into ~/airfreshener-helper and starts it now and at login.
# macOS asks once to allow Bluetooth (again after each rebuild).
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"
DIR="$HOME/airfreshener-helper"
APP="$DIR/AirFreshenerHelper.app"
LABEL=local.airfreshener.helper
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
pkill -x AirFreshenerHelper || true
mkdir -p "$APP/Contents/MacOS"
cp "$SRC/Info.plist" "$APP/Contents/Info.plist"
cp "$SRC/clear-timer.py" "$DIR/clear-timer.py"
swiftc -O -swift-version 5 "$SRC/main.swift" -o "$APP/Contents/MacOS/AirFreshenerHelper"
codesign --force -s - "$APP"
cat > "$PLIST" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>ProgramArguments</key><array><string>$APP/Contents/MacOS/AirFreshenerHelper</string></array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>ThrottleInterval</key><integer>10</integer>
<key>StandardOutPath</key><string>$DIR/helper.log</string>
<key>StandardErrorPath</key><string>$DIR/helper.log</string>
</dict></plist>
P
sleep 1
launchctl bootstrap "gui/$(id -u)" "$PLIST"
