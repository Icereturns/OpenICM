#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
USER_HOME="$(eval echo "~$USER_NAME")"

echo "=== Installing OpenICM in $APP_DIR ==="
chmod +x "$APP_DIR/install.sh" "$APP_DIR/scripts/"*.sh

sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip curl zenity || true

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

# Allow serial/HID/USB-reset access without root
sudo usermod -aG dialout,plugdev "$USER_NAME" || true
echo 'SUBSYSTEM=="usb", MODE="0664", GROUP="plugdev"' | sudo tee /etc/udev/rules.d/99-openicm-usb.rules >/dev/null
echo 'SUBSYSTEM=="hidraw", MODE="0664", GROUP="plugdev"' | sudo tee -a /etc/udev/rules.d/99-openicm-usb.rules >/dev/null
sudo udevadm control --reload-rules && sudo udevadm trigger || true

# Install systemd service & health-check watchdog
sed -e "s|__APP_DIR__|$APP_DIR|g" -e "s|__USER__|$USER_NAME|g" \
    "$APP_DIR/scripts/openicm.service" | sudo tee /etc/systemd/system/openicm.service >/dev/null
sed -e "s|__APP_DIR__|$APP_DIR|g" \
    "$APP_DIR/scripts/openicm-watchdog.service" | sudo tee /etc/systemd/system/openicm-watchdog.service >/dev/null

sudo systemctl daemon-reload
sudo systemctl enable openicm.service openicm-watchdog.service
sudo systemctl restart openicm.service
sudo systemctl restart openicm-watchdog.service

# Create double-clickable Desktop shortcuts on Raspberry Pi Desktop
if [ -d "$USER_HOME/Desktop" ]; then
  cat > "$USER_HOME/Desktop/OpenICM-Dashboard.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OpenICM Dashboard
Comment=Open OpenICM Solar Inverter Dashboard
Exec=xdg-open http://127.0.0.1:8080
Icon=utilities-system-monitor
Terminal=false
EOF

  cat > "$USER_HOME/Desktop/OpenICM-Control-Panel.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OpenICM Migrate / Revert
Comment=Migrate from ICM or Emergency Revert to ICM
Exec=$APP_DIR/scripts/control_panel.sh
Icon=system-software-install
Terminal=false
EOF
  chmod +x "$USER_HOME/Desktop/OpenICM-Dashboard.desktop" "$USER_HOME/Desktop/OpenICM-Control-Panel.desktop"
  chown "$USER_NAME:$USER_NAME" "$USER_HOME/Desktop/OpenICM-Dashboard.desktop" "$USER_HOME/Desktop/OpenICM-Control-Panel.desktop" 2>/dev/null || true
  echo "Created Desktop shortcuts: OpenICM Dashboard & OpenICM Migrate / Revert"
fi

echo ""
echo "================================================================"
echo "  OpenICM installed and running!"
echo "  Web UI:  http://$(hostname -I | awk '{print $1}'):8080"
echo "  Migrate: $APP_DIR/scripts/migrate_from_icm.sh"
echo "  Revert:  $APP_DIR/scripts/revert_to_icm.sh"
echo "================================================================"
