#!/usr/bin/env bash
# Safely stop Legacy ICM AND its parent restart/watchdog shell script (e.g. /usr/local/ICC-Run/RunICM)
# so it does not immediately respawn.
set -u

echo "Stopping legacy ICM watchdog & processes..."

# 1. Kill /usr/local/ICC-Run/RunICM and any other shell wrapper / watchdog scripts FIRST
for pat in "RunICM" "ICC-Run" "ICM.*\\.sh" "icm.*\\.sh" "restart.*ICM" "start.*icm" "watchdog.*icm" "ICC.*\\.sh"; do
  pkill -f -i "$pat" 2>/dev/null || true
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
