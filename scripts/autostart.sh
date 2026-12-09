#!/bin/sh
# Start the BetArb app whenever you log in, and restart it if it stops.
#   sh scripts/autostart.sh install     turn it on
#   sh scripts/autostart.sh uninstall   turn it off
set -e
LABEL=local.betarb.app
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DIR="$(cd "$(dirname "$0")/.." && pwd)"
UV="$(command -v uv)"
case "$1" in
  install)
    mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
    cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string><string>cd "$DIR" &amp;&amp; exec "$UV" run betarb app --port 8780</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/betarb.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/betarb.log</string>
</dict></plist>
PL
    launchctl bootstrap "gui/$(id -u)" "$PLIST" && echo "On. Dashboard: http://localhost:8780" ;;
  uninstall)
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
    rm -f "$PLIST" && echo "Off." ;;
  *) echo "usage: sh scripts/autostart.sh install|uninstall" ; exit 1 ;;
esac
