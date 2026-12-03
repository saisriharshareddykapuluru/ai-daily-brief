#!/bin/zsh
# Installs a macOS launchd job that runs the channel every day at HOUR:MINUTE.
# If the Mac is asleep at that time, launchd runs it as soon as it wakes.
#   ./install_schedule.sh            # 7:00 every day
#   ./install_schedule.sh 18 30      # 18:30 every day
#   ./install_schedule.sh --remove
set -e
HOUR=${1:-7}; MINUTE=${2:-0}
DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="com.aidailybrief.daily"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
if [[ "$1" == "--remove" ]]; then rm -f "$PLIST"; echo "Schedule removed."; exit 0; fi

mkdir -p "$HOME/Library/LaunchAgents" "$DIR/output"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$DIR/.venv/bin/python</string><string>$DIR/run_daily.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>StartCalendarInterval</key><dict>
    <key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>$MINUTE</integer>
  </dict>
  <key>StandardOutPath</key><string>$DIR/output/daily.log</string>
  <key>StandardErrorPath</key><string>$DIR/output/daily.log</string>
</dict></plist>
EOF
launchctl bootstrap "gui/$(id -u)" "$PLIST"
printf "Scheduled daily at %02d:%02d. Log: %s/output/daily.log\n" "$HOUR" "$MINUTE" "$DIR"
