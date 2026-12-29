#!/usr/bin/env bash
# Safely stop Legacy ICM AND its parent restart/watchdog shell script (e.g. /usr/local/ICC-Run/RunICM)
# so it does not immediately respawn.
set -u

echo "Stopping legacy ICM watchdog & processes..."

# 1. Kill /usr/local/ICC-Run/RunICM and legacy wrapper scripts (explicitly excluding OpenICM scripts!)
for pat in "RunICM" "ICC-Run" "restart.*ICM" "start.*icm" "watchdog.*icm" "ICC.*\\.sh"; do
  for pid in $(pgrep -f -i "$pat" 2>/dev/null || true); do
    [ "$pid" -eq "$$" ] && continue
    [ "$pid" -eq "$PPID" ] && continue
    cmd="$(ps -o args= -p "$pid" 2>/dev/null || true)"
    if echo "$cmd" | grep -qiE "openicm|migrate_from_icm|stop_legacy_icm|revert_to_icm"; then
      continue
    fi
    echo "  Stopping legacy ICM wrapper (PID $pid)"
    kill "$pid" 2>/dev/null || true
  done
done

# Also kill the parent PID of any running ICM binary if it's a shell (sh/bash)
for pid in $(pgrep -f "/ICM$" 2>/dev/null || true); do
  ppid="$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')"
  if [ -n "$ppid" ] && [ "$ppid" -gt 1 ]; then
    pcomm="$(ps -o comm= -p "$ppid" 2>/dev/null | tr -d ' ')"
    if [[ "$pcomm" == "sh" || "$pcomm" == "bash" || "$pcomm" == "dash" ]]; then
      echo "  Stopping legacy ICM watchdog wrapper (PID $ppid: $pcomm)"
      kill "$ppid" 2>/dev/null || true
    fi
  fi
done

sleep 1

# 2. Stop legacy ICM systemd service if present
sudo systemctl stop icm.service 2>/dev/null || true

# 3. Now stop the ICM and ICM_GPIO binaries themselves
pkill -f "/ICM$" 2>/dev/null || true
pkill -f "ICM_GPIO" 2>/dev/null || true
sleep 1
pkill -9 -f "/ICM$" 2>/dev/null || true

echo "Legacy ICM and its watchdog (RunICM) have been stopped."
