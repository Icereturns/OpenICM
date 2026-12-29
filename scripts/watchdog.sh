#!/usr/bin/env bash
# OpenICM Health-Check Watchdog
# Verifies OpenICM responds on HTTP every 30s; restarts openicm.service if hung or crashed.
set -u

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_FILE="$APP_DIR/data/watchdog.log"
URL="${1:-http://127.0.0.1:8080/api/health}"
FAILS=0
MAX_FAILS=3

mkdir -p "$APP_DIR/data"
echo "$(date '+%Y-%m-%d %H:%M:%S') OpenICM Watchdog started (monitoring $URL)" >> "$LOG_FILE"

# Startup grace period so multi-inverter USB discovery finishes before first health check
sleep 20

while true; do
  if curl -fsS --max-time 8 "$URL" >/dev/null 2>&1; then
    FAILS=0
  else
    FAILS=$((FAILS + 1))
    echo "$(date '+%Y-%m-%d %H:%M:%S') Health check failed ($FAILS/$MAX_FAILS)" >> "$LOG_FILE"
    if [ "$FAILS" -ge "$MAX_FAILS" ]; then
      echo "$(date '+%Y-%m-%d %H:%M:%S') Restarting openicm.service via watchdog..." >> "$LOG_FILE"
      systemctl restart openicm.service || true
      FAILS=0
      sleep 15
    fi
  fi
  sleep 30
done
