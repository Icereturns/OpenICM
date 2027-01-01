#!/usr/bin/env bash
# OpenICM One-Line Installer for Raspberry Pi & Debian/Ubuntu Linux
# Usage (direct from GitHub — always downloads latest release):
#   curl -sSL https://raw.githubusercontent.com/Icereturns/OpenICM/main/scripts/install_pi.sh | bash
# Or run locally from an already-unzipped ~/OpenICM directory:
#   bash scripts/install_pi.sh
set -euo pipefail

REPO="${OPENICM_REPO:-Icereturns/OpenICM}"
USER_NAME="${SUDO_USER:-$USER}"
USER_HOME="$(eval echo "~$USER_NAME")"
APP_DIR="${OPENICM_DIR:-$USER_HOME/OpenICM}"

echo "=============================================="
echo "  OpenICM One-Click Raspberry Pi Installer"
echo "=============================================="
echo "User:        $USER_NAME"
echo "Install Dir: $APP_DIR"
echo ""

# 1. Ensure core packages (python3-venv, pip, curl, unzip) are installed
echo "[1/5] Checking required system packages..."
NEED_APT=()
command -v python3 >/dev/null 2>&1 || NEED_APT+=(python3)
command -v curl >/dev/null 2>&1 || NEED_APT+=(curl)
command -v unzip >/dev/null 2>&1 || NEED_APT+=(unzip)
python3 -m venv --help >/dev/null 2>&1 || NEED_APT+=(python3-venv)
python3 -m pip --version >/dev/null 2>&1 || NEED_APT+=(python3-pip)

if [ "${#NEED_APT[@]}" -gt 0 ]; then
  echo "  Installing: ${NEED_APT[*]}"
  sudo apt-get update -qq
  sudo apt-get install -y -qq "${NEED_APT[@]}"
fi

# 2. Download & extract latest GitHub Release if openicm/main.py is not already present
mkdir -p "$APP_DIR"
if [ ! -f "$APP_DIR/openicm/main.py" ]; then
  echo "[2/5] Downloading latest OpenICM release from GitHub ($REPO)..."
  API_JSON="$(curl -fsSL -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO/releases/latest")"
  ZIP_URL="$(echo "$API_JSON" | grep -oE 'https://[^"]+Release\.zip' | head -n 1 || true)"
  if [ -z "$ZIP_URL" ]; then
    ZIP_URL="$(echo "$API_JSON" | grep -oE 'https://[^"]+\.zip' | grep -v 'Pi-' | head -n 1 || true)"
  fi
  if [ -z "$ZIP_URL" ]; then
    echo "ERROR: Could not find a downloadable Release .zip on https://github.com/$REPO/releases"
    exit 1
  fi
  TMP_ZIP="$(mktemp /tmp/openicm-release-XXXXXX.zip)"
  echo "  Fetching: $ZIP_URL"
  curl -fL --progress-bar "$ZIP_URL" -o "$TMP_ZIP"
  unzip -qo "$TMP_ZIP" -d "$APP_DIR"
  rm -f "$TMP_ZIP"
else
  echo "[2/5] Using existing OpenICM files in $APP_DIR"
fi

chmod +x "$APP_DIR/scripts/"*.sh 2>/dev/null || true

# 3. Create self-contained Python virtual environment & install dependencies
echo "[3/5] Setting up Python virtual environment & dependencies..."
if [ ! -d "$APP_DIR/.venv" ]; then
  python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/pip" install --upgrade pip -q
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt" -q

# 4. Configure USB serial/HID & Raspberry Pi built-in Bluetooth permissions
echo "[4/5] Configuring USB inverter & Bluetooth BMS permissions..."
sudo usermod -aG dialout,plugdev "$USER_NAME" 2>/dev/null || true
sudo usermod -aG bluetooth "$USER_NAME" 2>/dev/null || true

cat <<'UDEV_EOF' | sudo tee /etc/udev/rules.d/99-openicm-usb.rules >/dev/null
SUBSYSTEM=="hidraw", MODE="0666"
SUBSYSTEM=="tty", KERNEL=="ttyUSB*", MODE="0666"
SUBSYSTEM=="tty", KERNEL=="ttyACM*", MODE="0666"
ACTION=="add", SUBSYSTEM=="usb", ATTR{power/control}="on"
UDEV_EOF
sudo udevadm control --reload-rules 2>/dev/null || true
sudo udevadm trigger 2>/dev/null || true

# Enable kernel-managed Pi Bluetooth (works on legacy ICM Pi OS without OS upgrade)
for boot_cfg in /boot/firmware/config.txt /boot/config.txt; do
  if [ -f "$boot_cfg" ]; then
    grep -qxF "dtparam=krnbt=on" "$boot_cfg" || echo "dtparam=krnbt=on" | sudo tee -a "$boot_cfg" >/dev/null
    break
  fi
done
# Apply BlueZ <= 5.66 stability tuning (ControllerMode=le + GATT Cache=no) to prevent multi-pack BLE lockups
BLUEZ_VER=$(bluetoothd --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+' | head -n 1 || true)
if [ -n "$BLUEZ_VER" ] && [ -f /etc/bluetooth/main.conf ]; then
  BLUEZ_MAJ=$(echo "$BLUEZ_VER" | cut -d. -f1)
  BLUEZ_MIN=$(echo "$BLUEZ_VER" | cut -d. -f2)
  if [ "$BLUEZ_MAJ" -lt 5 ] || { [ "$BLUEZ_MAJ" -eq 5 ] && [ "$BLUEZ_MIN" -le 66 ]; }; then
    sudo sed -i 's/^#ControllerMode = dual/ControllerMode = le/' /etc/bluetooth/main.conf 2>/dev/null || true
    grep -q '^ControllerMode = le' /etc/bluetooth/main.conf || sudo sed -i '/^\[General\]/a ControllerMode = le' /etc/bluetooth/main.conf 2>/dev/null || true
    if grep -q '^\[GATT\]' /etc/bluetooth/main.conf; then
      grep -q '^Cache = no' /etc/bluetooth/main.conf || sudo sed -i '/^\[GATT\]/a Cache = no' /etc/bluetooth/main.conf 2>/dev/null || true
    else
      printf '\n[GATT]\nCache = no\n' | sudo tee -a /etc/bluetooth/main.conf >/dev/null
    fi
  fi
fi
# Allow OpenICM to restart bluetooth.service passwordlessly if built-in radio wedges
printf '%s ALL=(root) NOPASSWD: /bin/systemctl restart bluetooth, /usr/bin/systemctl restart bluetooth, /usr/bin/hciconfig *\n' "$USER_NAME" | sudo tee /etc/sudoers.d/openicm-bluetooth >/dev/null
sudo chmod 440 /etc/sudoers.d/openicm-bluetooth 2>/dev/null || true
sudo systemctl enable --now bluetooth 2>/dev/null || true

# 5. Ensure data directory ownership, create Desktop shortcuts, and start OpenICM services
echo "[5/5] Finalizing permissions, Desktop icons & starting OpenICM service..."
mkdir -p "$APP_DIR/data"
sudo chown -R "$USER_NAME:$USER_NAME" "$APP_DIR"

if [ -d "$USER_HOME/Desktop" ]; then
  command -v zenity >/dev/null 2>&1 || sudo apt-get install -y -qq zenity 2>/dev/null || true
  cat <<DESK_EOF > "$USER_HOME/Desktop/OpenICM Dashboard.desktop"
[Desktop Entry]
Type=Application
Name=OpenICM Dashboard
Comment=Open OpenICM Solar Inverter & Battery Controller
Exec=xdg-open http://127.0.0.1:8080
Icon=$APP_DIR/openicm/static/icons/icon-192.png
Terminal=false
Categories=Utility;
DESK_EOF
  cat <<DESK_EOF > "$USER_HOME/Desktop/OpenICM Migrate & Revert.desktop"
[Desktop Entry]
Type=Application
Name=OpenICM Migrate & Revert
Comment=Migrate from Legacy ICM or Emergency Revert
Exec=$APP_DIR/scripts/control_panel.sh
Icon=$APP_DIR/openicm/static/icons/icon-192.png
Terminal=false
Categories=Utility;
DESK_EOF
  chmod +x "$USER_HOME/Desktop/OpenICM Dashboard.desktop" "$USER_HOME/Desktop/OpenICM Migrate & Revert.desktop"
  sudo chown "$USER_NAME:$USER_NAME" "$USER_HOME/Desktop/OpenICM Dashboard.desktop" "$USER_HOME/Desktop/OpenICM Migrate & Revert.desktop" 2>/dev/null || true
  echo "  Installed Desktop icons: 'OpenICM Dashboard' and 'OpenICM Migrate & Revert'"
fi

sed -e "s|__APP_DIR__|$APP_DIR|g" -e "s|__USER__|$USER_NAME|g" \
    "$APP_DIR/scripts/openicm.service" | sudo tee /etc/systemd/system/openicm.service >/dev/null
sed -e "s|__APP_DIR__|$APP_DIR|g" \
    "$APP_DIR/scripts/openicm-watchdog.service" | sudo tee /etc/systemd/system/openicm-watchdog.service >/dev/null

sudo systemctl daemon-reload
sudo systemctl enable --now openicm.service openicm-watchdog.service
sudo systemctl restart openicm.service

IP_ADDR="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo ""
echo "=============================================="
echo "  OpenICM Installed & Running!"
echo "=============================================="
echo "Open in any browser:"
echo "  http://${IP_ADDR:-localhost}:8080"
echo ""
echo "If migrating from legacy ICM, open Settings & Import"
echo "and click 'Migrate Pi Startup: ICM -> OpenICM'."
echo "=============================================="
