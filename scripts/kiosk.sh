#!/usr/bin/env bash
# Launch OpenICM in full-screen touchscreen kiosk mode on Raspberry Pi with auto-restart watchdog
URL="${1:-http://127.0.0.1:8080}"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STOP_FLAG="$APP_DIR/data/kiosk.stop"

rm -f "$STOP_FLAG"
xset s off || true
xset -dpms || true
xset s noblank || true

BROWSER="$(command -v chromium-browser || command -v chromium || true)"
if [ -z "$BROWSER" ]; then
  echo "Chromium not found. Install with: sudo apt-get install -y chromium-browser"
  exit 1
fi

# Wait briefly for OpenICM backend to be ready on boot
for _ in $(seq 1 20); do
  if curl -fsS --max-time 2 "$URL/api/status" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

while [ ! -f "$STOP_FLAG" ]; do
  "$BROWSER" \
    --kiosk \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --touch-events=enabled \
    "$URL" || true
  [ -f "$STOP_FLAG" ] && break
  sleep 5
done
