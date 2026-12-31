#!/usr/bin/env bash
# Safe Migration from Legacy ICM -> OpenICM on Raspberry Pi
# NEVER modifies or deletes your original ICM folder or ICMSolar.db.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
USER_HOME="$(eval echo "~$USER_NAME")"
BACKUP_DIR="$APP_DIR/data/icm_autostart_backup"
ICM_DIR="${1:-}"

if [ -z "$ICM_DIR" ]; then
  for candidate in "$USER_HOME/ICM" "/home/pi/ICM" "/opt/ICM" "$USER_HOME/ICC" "/home/pi/ICC" "/opt/ICC"; do
    if [ -d "$candidate" ]; then
      ICM_DIR="$candidate"
      break
    fi
  done
fi

mkdir -p "$BACKUP_DIR"

echo "=== OpenICM Safe Migration from Legacy ICM ==="
echo "User:       $USER_NAME ($USER_HOME)"
echo "OpenICM:    $APP_DIR"
echo "Legacy ICM: ${ICM_DIR:-Not found (skipping DB import)}"
echo "Backup Dir: $BACKUP_DIR"
echo ""

# 1. Stop any running legacy ICM watchdog & process (best effort)
echo "[1/5] Stopping legacy ICM watchdog and processes..."
bash "$APP_DIR/scripts/stop_legacy_icm.sh" || true

# 2. Backup and disable legacy ICM autostart entries
echo "[2/5] Backing up & disabling legacy ICM autostart entries..."

# 2a. User desktop autostart files (~/.config/autostart/*icm*.desktop)
AUTOSTART_DIR="$USER_HOME/.config/autostart"
mkdir -p "$BACKUP_DIR/autostart" "$BACKUP_DIR/xdg_autostart"
if [ -d "$AUTOSTART_DIR" ]; then
  shopt -s nullglob nocaseglob
  for f in "$AUTOSTART_DIR"/*icm*.desktop "$AUTOSTART_DIR"/*icc*.desktop; do
    base="$(basename "$f")"
    if [[ "$base" != OpenICM* ]]; then
      echo "  Moving user autostart entry: $f -> $BACKUP_DIR/autostart/$base"
      mv "$f" "$BACKUP_DIR/autostart/$base"
    fi
  done
  shopt -u nullglob nocaseglob
fi

# 2a-ii. System-wide XDG autostart (/etc/xdg/autostart/ICM.desktop — used by Centurion Solar / RunICM!)
if [ -d /etc/xdg/autostart ]; then
  shopt -s nullglob nocaseglob
  for f in /etc/xdg/autostart/*icm*.desktop /etc/xdg/autostart/*icc*.desktop; do
    base="$(basename "$f")"
    if [[ "$base" != OpenICM* ]]; then
      echo "  Backing up & disabling system autostart: $f -> $BACKUP_DIR/xdg_autostart/$base"
      sudo cp -f "$f" "$BACKUP_DIR/xdg_autostart/$base"
      sudo chown "$USER_NAME:$USER_NAME" "$BACKUP_DIR/xdg_autostart/$base" 2>/dev/null || true
      sudo rm -f "$f"
    fi
  done
  shopt -u nullglob nocaseglob
fi

# 2b. LXDE-pi autostart file
LXDE_AUTO="$USER_HOME/.config/lxsession/LXDE-pi/autostart"
if [ -f "$LXDE_AUTO" ]; then
  cp -n "$LXDE_AUTO" "$BACKUP_DIR/lxde_autostart.orig" || true
  sed -i -E 's|^([^#].*[/ ]ICM(\s|$).*)|# OPENICM_BACKUP: \1|I' "$LXDE_AUTO"
  echo "  Checked & backed up $LXDE_AUTO"
fi

# 2c. User crontab
if crontab -u "$USER_NAME" -l >/dev/null 2>&1; then
  crontab -u "$USER_NAME" -l > "$BACKUP_DIR/crontab.orig"
  sed -E 's|^([^#].*[/ ]ICM(\s|$).*)|# OPENICM_BACKUP: \1|I' "$BACKUP_DIR/crontab.orig" | crontab -u "$USER_NAME" -
  echo "  Checked & backed up crontab for $USER_NAME"
fi

# 2d. systemd icm.service if present
if systemctl list-unit-files | grep -qi "^icm\.service"; then
  if systemctl is-enabled icm.service >/dev/null 2>&1; then
    echo "enabled" > "$BACKUP_DIR/icm_service.state"
    sudo systemctl disable icm.service || true
    echo "  Disabled legacy icm.service"
  fi
fi

# 2e. /etc/rc.local if present and referencing ICM
if [ -f /etc/rc.local ] && grep -qi "ICM" /etc/rc.local; then
  sudo cp -n /etc/rc.local "$BACKUP_DIR/rc.local.orig" || true
  sudo sed -i -E 's|^([^#].*ICM.*)|# OPENICM_BACKUP: \1|I' /etc/rc.local
  echo "  Checked & backed up /etc/rc.local"
fi

# 3. Import ICMSolar.db (ICM) or Solar.db (ICC) & .ini schedules (read-only on legacy files!)
echo "[3/5] Importing legacy ICM / ICC history & schedules..."
LEGACY_DB=""
if [ -n "$ICM_DIR" ] && [ -f "$ICM_DIR/ICMSolar.db" ]; then
  LEGACY_DB="$ICM_DIR/ICMSolar.db"
elif [ -n "$ICM_DIR" ] && [ -f "$ICM_DIR/Solar.db" ]; then
  LEGACY_DB="$ICM_DIR/Solar.db"
fi
if [ -n "$LEGACY_DB" ]; then
  IMPORT_ARGS=(--db "$LEGACY_DB" --wipe)
  [ -f "$ICM_DIR/GridTimes.ini" ] && IMPORT_ARGS+=(--grid-ini "$ICM_DIR/GridTimes.ini")
  [ -f "$ICM_DIR/ACChargeSettings.ini" ] && IMPORT_ARGS+=(--ac-ini "$ICM_DIR/ACChargeSettings.ini")
  "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/import_icm.py" "${IMPORT_ARGS[@]}"
else
  echo "  No ICMSolar.db or Solar.db found at '${ICM_DIR:-none}' — you can also upload it anytime in Settings & Import."
fi

# 4. Enable & start OpenICM systemd service + health-check watchdog
echo "[4/5] Enabling OpenICM background service & watchdog on startup..."
if [ ! -f /etc/systemd/system/openicm.service ]; then
  sed -e "s|__APP_DIR__|$APP_DIR|g" -e "s|__USER__|$USER_NAME|g" \
      "$APP_DIR/scripts/openicm.service" | sudo tee /etc/systemd/system/openicm.service >/dev/null
fi
if [ ! -f /etc/systemd/system/openicm-watchdog.service ]; then
  sed -e "s|__APP_DIR__|$APP_DIR|g" \
      "$APP_DIR/scripts/openicm-watchdog.service" | sudo tee /etc/systemd/system/openicm-watchdog.service >/dev/null
fi
sudo systemctl daemon-reload
sudo systemctl enable openicm.service openicm-watchdog.service

# Enable Raspberry Pi built-in Bluetooth cleanly (kernel-managed krnbt works on legacy ICM Pi OS without OS upgrade)
for boot_cfg in /boot/firmware/config.txt /boot/config.txt; do
  if [ -f "$boot_cfg" ]; then
    grep -qxF "dtparam=krnbt=on" "$boot_cfg" || echo "dtparam=krnbt=on" | sudo tee -a "$boot_cfg" >/dev/null
    break
  fi
done
sudo usermod -aG bluetooth "$USER_NAME" 2>/dev/null || true
sudo systemctl enable --now bluetooth 2>/dev/null || true
sudo systemctl restart openicm.service
sudo systemctl restart openicm-watchdog.service

# 5. Add OpenICM Kiosk autostart entry for touchscreen Pi
echo "[5/5] Adding OpenICM Touchscreen Kiosk to desktop autostart..."
mkdir -p "$AUTOSTART_DIR"
cat > "$AUTOSTART_DIR/OpenICM-Kiosk.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OpenICM Kiosk
Exec=$APP_DIR/scripts/kiosk.sh
X-GNOME-Autostart-enabled=true
EOF
chown "$USER_NAME:$USER_NAME" "$AUTOSTART_DIR/OpenICM-Kiosk.desktop" 2>/dev/null || true

date > "$BACKUP_DIR/migrated_at.txt"
echo ""
echo "✓ Migration complete! OpenICM is now running and set to auto-start on boot."
echo "  Your original ICM files were NOT modified."
echo "  To revert at any time, run: $APP_DIR/scripts/revert_to_icm.sh"
