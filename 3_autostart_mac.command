#!/bin/bash
# Make the app start automatically when this user logs in to the Mac (LaunchAgent).
cd "$(dirname "$0")" || exit 1
APPDIR="$(pwd)"
LABEL="com.cctv.persondetection"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
if [ ! -x venv/bin/python ]; then
  echo "Not installed yet. Run 1_install_mac.command first."
  read -r -p "Press Enter to close..."; exit 1
fi
if [ "$1" = "remove" ]; then
  launchctl unload "$PLIST" 2>/dev/null; rm -f "$PLIST"
  echo "Autostart removed."; exit 0
fi
mkdir -p "$HOME/Library/LaunchAgents" data
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>WorkingDirectory</key><string>$APPDIR</string>
  <key>ProgramArguments</key><array>
    <string>$APPDIR/venv/bin/python</string><string>-m</string><string>app.main</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$APPDIR/data/server.log</string>
  <key>StandardErrorPath</key><string>$APPDIR/data/server.log</string>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null
launchctl load "$PLIST"
echo
echo "DONE. The app now starts automatically when you log in, and restarts if it stops."
echo "Open: http://localhost:8000   (from other devices: http://THIS-MAC-IP:8000)"
echo "Log file: data/server.log"
echo "To remove autostart, run in Terminal:  ./3_autostart_mac.command remove"
read -r -p "Press Enter to close..."
