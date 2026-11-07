#!/usr/bin/env bash
# 매일 HH:MM 실행되는 launchd 작업 등록:  bash ops/macos/install_launchd.sh 18 40
set -euo pipefail
HOUR="${1:-18}"; MIN="${2:-40}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY="$(command -v python3)"
PLIST="$HOME/Library/LaunchAgents/com.public-rental-agent.plist"
mkdir -p "$ROOT/logs" "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.public-rental-agent</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>rental_agent</string><string>run</string><string>--notify</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>$MIN</integer></dict>
  <key>StandardOutPath</key><string>$ROOT/logs/agent.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/agent.log</string>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "등록 완료: 매일 $HOUR:$MIN (잠자기 중 놓친 실행은 깨어난 뒤 1회 실행). 즉시 실행: launchctl start com.public-rental-agent"
