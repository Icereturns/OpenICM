#!/usr/bin/env bash
# EMERGENCY REVERT: Stop OpenICM, remove OpenICM from startup, and restore Legacy ICM autostart.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
USER_HOME="$(eval echo "~$USER_NAME")"
BACKUP_DIR="$APP_DIR/data/icm_autostart_backup"
AUTOSTART_DIR="$USER_HOME/.config/autostart"

echo "=== EMERGENCY REVERT: Restoring Legacy ICM ==="

# 1. Disable & remove OpenICM from startup (service, watchdog, and kiosk)
echo "[1/4] Disabling OpenICM startup service, watchdog & kiosk..."
touch "$APP_DIR/data/kiosk.stop" 2>/dev/null || true
rm -f "$AUTOSTART_DIR/OpenICM-Kiosk.desktop"
sudo systemctl stop openicm-watchdog.service 2>/dev/null || true
sudo systemctl disable openicm-watchdog.service 2>/dev/null || true
sudo systemctl disable openicm.service 2>/dev/null || true

# 2. Restore backed-up ICM autostart entries (both user ~/.config/autostart and system /etc/xdg/autostart)
echo "[2/4] Restoring legacy ICM autostart entries..."
if [ -d "$BACKUP_DIR/autostart" ]; then
  mkdir -p "$AUTOSTART_DIR"
  shopt -s nullglob
  for f in "$BACKUP_DIR/autostart"/*.desktop; do
    base="$(basename "$f")"
    echo "  Restoring $base -> $AUTOSTART_DIR/$base"
    cp -f "$f" "$AUTOSTART_DIR/$base"
    chown "$USER_NAME:$USER_NAME" "$AUTOSTART_DIR/$base" 2>/dev/null || true
  done
  shopt -u nullglob
fi

if [ -d "$BACKUP_DIR/xdg_autostart" ]; then
  shopt -s nullglob
  for f in "$BACKUP_DIR/xdg_autostart"/*.desktop; do
    base="$(basename "$f")"
    echo "  Restoring system autostart $base -> /etc/xdg/autostart/$base"
    sudo cp -f "$f" "/etc/xdg/autostart/$base"
    sudo chown root:root "/etc/xdg/autostart/$base" 2>/dev/null || true
    sudo chmod 644 "/etc/xdg/autostart/$base" 2>/dev/null || true
  done
  shopt -u nullglob
fi

LXDE_AUTO="$USER_HOME/.config/lxsession/LXDE-pi/autostart"
if [ -f "$BACKUP_DIR/lxde_autostart.orig" ]; then
  cp -f "$BACKUP_DIR/lxde_autostart.orig" "$LXDE_AUTO"
  chown "$USER_NAME:$USER_NAME" "$LXDE_AUTO" 2>/dev/null || true
  echo "  Restored $LXDE_AUTO"
elif [ -f "$LXDE_AUTO" ]; then
  sed -i -E 's|^# OPENICM_BACKUP: ||' "$LXDE_AUTO"
fi

if [ -f "$BACKUP_DIR/crontab.orig" ]; then
  crontab -u "$USER_NAME" "$BACKUP_DIR/crontab.orig" || true
  echo "  Restored crontab for $USER_NAME"
fi

if [ -f "$BACKUP_DIR/icm_service.state" ]; then
  sudo systemctl enable icm.service 2>/dev/null || true
  sudo systemctl start icm.service 2>/dev/null || true
  echo "  Re-enabled & started legacy icm.service"
fi

if [ -f "$BACKUP_DIR/rc.local.orig" ]; then
  sudo cp -f "$BACKUP_DIR/rc.local.orig" /etc/rc.local
  echo "  Restored /etc/rc.local"
fi

# 3. Stop OpenICM service (detached with closed stdio so web-triggered revert returns a clean response first)
echo "[3/4] Stopping OpenICM service..."
nohup bash -c 'sleep 2 && sudo systemctl stop openicm.service 2>/dev/null || true' >/dev/null 2>&1 </dev/null &

echo "[4/4] Revert complete! Legacy ICM has been restored to startup."
echo "      Reboot your Raspberry Pi (or launch ICM manually) to resume running ICM."
