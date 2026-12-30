#!/usr/bin/env bash
# ==============================================================================
# OpenICM Raspberry Pi OS Image Customizer (Desktop GUI & Headless Lite)
# Runs inside GitHub Actions (Ubuntu x86_64 + qemu-user-static) or Linux host.
#
# Usage:
#   sudo bash scripts/customize_pi_image.sh <variant: lite|desktop> <source_dir> <output_img_path>
#
# Installs OpenICM cleanly into /opt/openicm (works with ANY username configured
# in Raspberry Pi Imager!), pre-builds the ARM Python virtualenv, enables
# openicm.service + openicm-watchdog.service, sets hostname openicm.local, and
# places the OpenICM Desktop icon in /etc/skel/Desktop/ on Desktop images.
# ==============================================================================
set -euo pipefail

VARIANT="${1:-lite}"
SRC_DIR="${2:-$(pwd)}"
OUT_IMG="${3:-/tmp/OpenICM-Pi-${VARIANT}.img}"

if [[ "$VARIANT" != "lite" && "$VARIANT" != "desktop" ]]; then
  echo "ERROR: variant must be 'lite' or 'desktop'"
  exit 1
fi

if [[ "$VARIANT" == "desktop" ]]; then
  IMG_URL="https://downloads.raspberrypi.com/raspios_armhf_latest"
  EXTRA_MB=1200
else
  IMG_URL="https://downloads.raspberrypi.com/raspios_lite_armhf_latest"
  EXTRA_MB=900
fi

WORK_DIR="/tmp/openicm-img-work-${VARIANT}"
MNT_DIR="${WORK_DIR}/mnt"
rm -rf "$WORK_DIR"
mkdir -p "$WORK_DIR" "$MNT_DIR"

echo "==> [1/7] Downloading official Raspberry Pi OS (${VARIANT})..."
curl -fL --retry 3 -o "${WORK_DIR}/base.img.xz" "$IMG_URL"
xz -d "${WORK_DIR}/base.img.xz"
mv "${WORK_DIR}/base.img" "$OUT_IMG"

echo "==> [2/7] Expanding root partition by +${EXTRA_MB} MB for OpenICM & Python venv..."
truncate -s "+${EXTRA_MB}M" "$OUT_IMG"
parted -s "$OUT_IMG" resizepart 2 100%

LOOP_DEV=$(losetup --show -fP "$OUT_IMG")
cleanup() {
  set +e
  umount -lf "${MNT_DIR}/dev/pts" 2>/dev/null || true
  umount -lf "${MNT_DIR}/dev" 2>/dev/null || true
  umount -lf "${MNT_DIR}/proc" 2>/dev/null || true
  umount -lf "${MNT_DIR}/sys" 2>/dev/null || true
  umount -lf "${MNT_DIR}/boot/firmware" 2>/dev/null || true
  umount -lf "${MNT_DIR}/boot" 2>/dev/null || true
  umount -lf "${MNT_DIR}" 2>/dev/null || true
  losetup -d "$LOOP_DEV" 2>/dev/null || true
}
trap cleanup EXIT

e2fsck -f -y "${LOOP_DEV}p2" || true
resize2fs "${LOOP_DEV}p2"

echo "==> [3/7] Mounting image & preparing ARM chroot..."
mount "${LOOP_DEV}p2" "$MNT_DIR"
if [[ -d "${MNT_DIR}/boot/firmware" ]]; then
  mount "${LOOP_DEV}p1" "${MNT_DIR}/boot/firmware"
else
  mount "${LOOP_DEV}p1" "${MNT_DIR}/boot"
fi

mount --bind /dev "${MNT_DIR}/dev"
mount --bind /dev/pts "${MNT_DIR}/dev/pts"
mount -t proc proc "${MNT_DIR}/proc"
mount -t sysfs sysfs "${MNT_DIR}/sys"

if [[ -f /usr/bin/qemu-arm-static ]]; then
  cp /usr/bin/qemu-arm-static "${MNT_DIR}/usr/bin/"
fi

# Temporarily provide DNS inside chroot
if [[ -f "${MNT_DIR}/etc/resolv.conf" ]]; then
  cp -a "${MNT_DIR}/etc/resolv.conf" "${WORK_DIR}/resolv.conf.orig"
fi
echo "nameserver 1.1.1.1" > "${MNT_DIR}/etc/resolv.conf"

echo "==> [4/7] Copying clean OpenICM files into /opt/openicm..."
mkdir -p "${MNT_DIR}/opt/openicm/data" "${MNT_DIR}/opt/openicm/updates"
cp -a "${SRC_DIR}/openicm" "${MNT_DIR}/opt/openicm/"
cp -a "${SRC_DIR}/scripts" "${MNT_DIR}/opt/openicm/"
cp -a "${SRC_DIR}/requirements.txt" "${MNT_DIR}/opt/openicm/"
cp -a "${SRC_DIR}/pyproject.toml" "${MNT_DIR}/opt/openicm/"
cp -a "${SRC_DIR}/README.md" "${MNT_DIR}/opt/openicm/"
cp -a "${SRC_DIR}/LICENSE" "${MNT_DIR}/opt/openicm/"
cp -a "${SRC_DIR}/CHANGELOG.md" "${MNT_DIR}/opt/openicm/" || true
chmod +x "${MNT_DIR}/opt/openicm/scripts/"*.sh

echo "==> [5/7] Installing Python dependencies & systemd services inside ARM chroot..."
chroot "$MNT_DIR" /bin/bash -euo pipefail <<'CHROOT_EOF'
export DEBIAN_FRONTEND=noninteractive

# Ensure dedicated system user 'openicm' with USB serial, HID & Bluetooth BLE access
id -u openicm >/dev/null 2>&1 || useradd -r -m -s /usr/sbin/nologin -G dialout,plugdev,bluetooth openicm

apt-get update -qq
apt-get install -y -qq --no-install-recommends python3-venv python3-pip avahi-daemon curl bluetooth bluez ca-certificates gnupg
usermod -aG bluetooth openicm || true

# Pre-install Tailscale (idle & unconnected until user opts in via Settings -> Remote Access)
curl -fsSL https://tailscale.com/install.sh | sh || true

# Create virtual environment and install OpenICM requirements
python3 -m venv /opt/openicm/.venv
/opt/openicm/.venv/bin/pip install --no-cache-dir --upgrade pip
/opt/openicm/.venv/bin/pip install --no-cache-dir -r /opt/openicm/requirements.txt

# Set clean hostname openicm (reachable at http://openicm.local:8080)
echo "openicm" > /etc/hostname
sed -i 's/127\.0\.1\.1.*/127.0.1.1\topenicm/' /etc/hosts || true

# USB HID/Serial udev rules for Voltronic inverters & BMS adapters
cat > /etc/udev/rules.d/99-openicm-usb.rules <<'UDEV_EOF'
SUBSYSTEM=="hidraw", MODE="0666"
SUBSYSTEM=="tty", KERNEL=="ttyUSB*", MODE="0666"
SUBSYSTEM=="tty", KERNEL=="ttyACM*", MODE="0666"
ACTION=="add", SUBSYSTEM=="usb", ATTR{power/control}="on"
UDEV_EOF

# Systemd main service
cat > /etc/systemd/system/openicm.service <<'SVC_EOF'
[Unit]
Description=OpenICM Solar Inverter & Battery Controller
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=openicm
Group=dialout
WorkingDirectory=/opt/openicm
Environment=OPENICM_DEV_MODE=0
ExecStart=/opt/openicm/.venv/bin/uvicorn openicm.main:app --host 0.0.0.0 --port 8080
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
SVC_EOF

# Systemd health-check watchdog service
cat > /etc/systemd/system/openicm-watchdog.service <<'WD_EOF'
[Unit]
Description=OpenICM HTTP Health-Check Watchdog
After=openicm.service

[Service]
Type=simple
WorkingDirectory=/opt/openicm
ExecStart=/bin/bash /opt/openicm/scripts/watchdog.sh
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
WD_EOF

chown -R openicm:dialout /opt/openicm
chmod -R a+rX /opt/openicm/openicm/static

systemctl enable openicm.service
systemctl enable openicm-watchdog.service
systemctl enable avahi-daemon.service || true
systemctl enable bluetooth.service || true

# Clean apt cache to keep image small
apt-get clean
rm -rf /var/lib/apt/lists/*
CHROOT_EOF

# On Desktop GUI images, add clickable OpenICM Desktop Icon for all new users (/etc/skel/Desktop)
if [[ "$VARIANT" == "desktop" ]]; then
  echo "==> [6/7] Installing clickable Desktop icon for OpenICM GUI..."
  mkdir -p "${MNT_DIR}/etc/skel/Desktop" "${MNT_DIR}/usr/share/applications"
  cat > "${MNT_DIR}/etc/skel/Desktop/OpenICM.desktop" <<'DESK_EOF'
[Desktop Entry]
Type=Application
Name=OpenICM Dashboard
Comment=Open OpenICM Solar Inverter & Battery Controller
Exec=chromium-browser --app=http://localhost:8080
Icon=/opt/openicm/openicm/static/icons/icon-192.png
Terminal=false
Categories=Utility;
DESK_EOF
  chmod +x "${MNT_DIR}/etc/skel/Desktop/OpenICM.desktop"
  cp "${MNT_DIR}/etc/skel/Desktop/OpenICM.desktop" "${MNT_DIR}/usr/share/applications/openicm.desktop"

  # Also place on default /home/pi/Desktop if /home/pi exists
  if [[ -d "${MNT_DIR}/home/pi" ]]; then
    mkdir -p "${MNT_DIR}/home/pi/Desktop"
    cp "${MNT_DIR}/etc/skel/Desktop/OpenICM.desktop" "${MNT_DIR}/home/pi/Desktop/OpenICM.desktop"
    chmod +x "${MNT_DIR}/home/pi/Desktop/OpenICM.desktop"
    chown -R 1000:1000 "${MNT_DIR}/home/pi/Desktop" || true
  fi
fi

# Restore resolv.conf & remove qemu binary
if [[ -f "${WORK_DIR}/resolv.conf.orig" ]]; then
  mv "${WORK_DIR}/resolv.conf.orig" "${MNT_DIR}/etc/resolv.conf"
fi
rm -f "${MNT_DIR}/usr/bin/qemu-arm-static"

# Unmount cleanly before shrinking
cleanup
trap - EXIT

echo "==> [7/7] Shrinking image with PiShrink & compressing to .img.xz..."
curl -fL -sS -o "${WORK_DIR}/pishrink.sh" https://raw.githubusercontent.com/Drewsif/PiShrink/master/pishrink.sh
chmod +x "${WORK_DIR}/pishrink.sh"
bash "${WORK_DIR}/pishrink.sh" -s "$OUT_IMG" || true
xz -T0 -6 -f "$OUT_IMG"

echo "✓ Finished building: ${OUT_IMG}.xz"
ls -lh "${OUT_IMG}.xz"
