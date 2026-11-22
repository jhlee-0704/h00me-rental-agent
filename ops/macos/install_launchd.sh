#!/usr/bin/env bash
# 매일 HH:MM 실행되는 launchd 작업 등록:  bash ops/macos/install_launchd.sh 18 40
# conda/venv 환경을 켠 상태에서 실행하면 그 파이썬 경로가 기록됨. 직접 지정: PYTHON=/path/to/python bash ...
set -euo pipefail
HOUR="${1:-18}"; MIN="${2:-40}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"
  elif [ -n "${CONDA_PREFIX:-}" ] && [ -x "$CONDA_PREFIX/bin/python" ]; then PY="$CONDA_PREFIX/bin/python"
  else PY="$(command -v python3)"; fi
fi
"$PY" -c "import pdfplumber, pydantic, yaml" 2>/dev/null || { echo "$PY 에 패키지가 없습니다. 그 환경에서 'python -m pip install -r requirements.txt' 후 다시 실행하세요."; exit 1; }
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
echo "등록 완료: 매일 $HOUR:$MIN (잠자기 중 놓친 실행은 깨어난 뒤 1회 실행)"
echo "python: $PY"
echo "즉시 실행 테스트: launchctl start com.public-rental-agent  (로그: logs/agent.log)"
