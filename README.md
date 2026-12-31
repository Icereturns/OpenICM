# OpenICM — Open-Source Inverter & Battery Controller

**OpenICM** is a 100% free, open-source (**GNU GPL v3.0**) clean-room replacement for legacy Centurion Solar ICM, built for **Raspberry Pi** and **Linux** with a modern touch-friendly web interface. No license keys, no expiration dates, and no cloud dependency.

*Directed by **Russ Edusei** · Authored by **Gemini** · GNU General Public License v3.0*

---

## 1. Upgrading / Migrating from Legacy ICM (Raspberry Pi)

If you already have a Raspberry Pi running legacy **Centurion Solar ICM**, follow these steps. Your original `~/ICM` folder and `ICMSolar.db` are **never modified or deleted**, and you can switch back at any time using **Emergency Revert**.

### Step 1: Run the One-Line Automatic Installer on Your Raspberry Pi
Open a terminal on your Raspberry Pi (or SSH into it) and paste this **single command** — it automatically downloads the latest OpenICM release from GitHub into `~/OpenICM`, installs dependencies, sets up USB & Bluetooth permissions, and starts OpenICM:
```bash
curl -sSL https://raw.githubusercontent.com/Icereturns/OpenICM/main/scripts/install_pi.sh | bash
```
This automatically:
- Downloads & extracts the latest release into `~/OpenICM` (no manual zip downloading!)
- Creates a self-contained Python virtual environment (`~/OpenICM/.venv`)
- Grants USB serial/HID & built-in Raspberry Pi Bluetooth permissions (`dialout`, `plugdev`, `bluetooth`, `dtparam=krnbt=on`)
- Installs & starts `openicm.service` and `openicm-watchdog.service` on port **8080**

### Step 2: Migrate from Legacy ICM in the Web Interface
1. Open a browser on your PC, phone, tablet, or Pi and go to:
   ```
   http://<your-pi-ip>:8080
   ```
2. Go to **Settings & Import** → **Raspberry Pi One-Click Switchover & Emergency Revert**.
3. Click **Migrate Pi Startup: ICM → OpenICM**. This safely:
   - Stops legacy ICM and its `RunICM` auto-restart watchdog
   - Backs up `/etc/xdg/autostart/ICM.desktop` (and any user autostart entries) into `~/OpenICM/data/icm_autostart_backup/`
   - Imports your `ICMSolar.db` (ICM) or `Solar.db` (Manie's original ICC) history and expands your 24-hour `GridTimes.ini` / `ACChargeSettings.ini` into 48 half-hour slots (read-only)
   - Enables OpenICM to start automatically on boot
4. Under **Configured Inverters**, click **Scan & Auto-Bind Serial #** to lock each inverter to its hardware serial number (so Raspberry Pi USB re-numbering never scrambles Inverter 1, 2, 3…) and auto-detect your inverter model.

> **Emergency Revert:** If you ever want to switch back to legacy ICM, click **Emergency Revert to Legacy ICM** in **Settings & Import** (or run `bash ~/OpenICM/scripts/revert_to_icm.sh`). It stops OpenICM, disables its services, and restores your backed-up legacy ICM startup files cleanly.

---

## 2. Fresh Installation on Raspberry Pi or Regular Linux

### Easiest Option: Flash-and-Go Raspberry Pi SD Card Images (Zero Linux Commands!)
On the **GitHub Releases** page, we provide **two ready-to-flash `.img.xz` SD card images** (compatible with Raspberry Pi 2, 3, Zero 2 W, 4, and 5):
1. **`OpenICM-vX.Y.Z-Pi-Desktop.img.xz`** *(Desktop GUI — Recommended for touchscreens & former ICM users)*: Boots into the Raspberry Pi Desktop with a clickable **OpenICM Dashboard** icon right on the desktop (and also accessible over your network at `http://openicm.local:8080`).
2. **`OpenICM-vX.Y.Z-Pi-Lite.img.xz`** *(Headless Lite — Lightweight, no GUI)*: Minimal RAM/CPU footprint for a Pi with no screen attached; access directly from your phone, tablet, or PC at `http://openicm.local:8080`.

**How to Flash:**
1. Download either `.img.xz` file from the **Releases** page.
2. Open **Raspberry Pi Imager** → **Choose OS → Use custom** → select the `.img.xz` file.
3. Click **Next → Edit Settings** to enter your Wi-Fi network, password, and username, then write to a microSD card (8 GB+ recommended).
4. Insert the SD card into your Raspberry Pi, power on, wait ~60 seconds, and open **`http://openicm.local:8080`** (or double-click **OpenICM Dashboard** on the Pi's desktop!).

---

### Manual / Existing Linux Installation (Raspberry Pi OS, Ubuntu, Debian, Mint, etc.)

### Prerequisites
- Python **3.8 or newer** (`python3`, `python3-venv`, `python3-pip`)
- `unzip`
- USB-to-Serial or USB-HID cables connected to your inverter(s) (and optional RS485/UART/VE.Direct adapters for BMS packs)

Install prerequisites on Debian / Ubuntu / Raspberry Pi OS:
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip unzip
```

### Option A: One-Line Automated Install (Raspberry Pi OS & Debian/Ubuntu with systemd)
```bash
curl -sSL https://raw.githubusercontent.com/Icereturns/OpenICM/main/scripts/install_pi.sh | bash
```
OpenICM automatically downloads the latest release into `~/OpenICM`, installs everything, and runs on every boot at `http://<device-ip>:8080`.

### Option B: Manual Offline Install (Any Linux Distribution)
Download the latest `OpenICM-vX.Y.Z-Release.zip` from the Releases page, then run:
```bash
mkdir -p ~/OpenICM
unzip ~/Downloads/OpenICM-*-Release.zip -d ~/OpenICM
cd ~/OpenICM

# 1. Create virtual environment & install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# 2. Grant USB serial port access (log out & back in once after this)
sudo usermod -aG dialout,plugdev "$USER"

# 3. Run OpenICM
uvicorn openicm.main:app --host 0.0.0.0 --port 8080
```

### First-Time Setup in the Web Browser
1. Open `http://<device-ip>:8080` in any browser.
2. Go to **Settings & Import**:
   - Click **Scan & Auto-Bind Serial #** (auto-detects your inverter protocol, probable model, and pins each unit by hardware serial number), **or** click any **Protocol Family** button (**PI30MAX**, **PI30**, **PI18**, **PI17**, **PI16**, **Deye (Beta)**, **Growatt (Beta)**) to pick your exact inverter from the searchable model catalog.
   - Set your **Timezone** (automatic DST / BST ↔ GMT switching).
   - *(Optional)* Add **1–16+ BMS packs** via **RS485/USB** (Daly, JK BMS, Pylontech, Seplos/Pace, Victron VE.Direct) or **Raspberry Pi Built-in Bluetooth BLE** (click **Scan Bluetooth BMSs** to discover nearby JK, Daly, or JBD/Overkill/LiTime packs), or use the built-in **Amber Capacity Used (Ah)** Coulomb counter on the **Battery & BMS** tab.
   - *(Optional)* Configure **Octopus Energy (UK)** or **Open Generic JSON API (Worldwide)** on the **Schedule & Tariffs** tab.
   - *(Optional)* Create **User Accounts** (**Administrator**, **Regular User**, **Viewer** — Dashboard, Power Flow & History) and enable **Remote Access (Tailscale)** in **Settings & Import** for encrypted remote access without opening router ports.

---

## 3. Updating OpenICM Later (One-Click GitHub OTA & .zip Self-Updater)

When a new OpenICM release comes out, you don't need to reinstall:
1. **One-Click GitHub OTA (Online):** OpenICM automatically checks `Icereturns/OpenICM` for newer releases (staying silent if offline) and displays an **`⬆ Update vX.Y.Z`** pill in the top bar. Click it — or open **Settings & Import → Software Update → Option 3** — and click **Download & Install Latest**.
2. **Direct `.zip` Upload (Offline / Manual):** Download any `OpenICM-vX.Y.Z-Release.zip` or `OpenICM-update.zip`, select it under **Option 2: Direct .zip Upload**, and click **Upload & Apply .zip Update**.
3. OpenICM automatically backs up the previous code, preserves your `data/` database and settings, installs any new Python packages, and restarts cleanly.

---

## 4. Supported Hardware

- **Inverter Protocol Families:**
  - **PI30MAX:** Voltronic Axpert Ultra 11kW, MAX II / MAX E Duplex & Twin (8kW–11kW), MKS2-11000, MAX 7.2kW–10.2kW, MKS IV, VM IV Twin, MPP Solar PIP-MAX / LV6548, EG4 6500EX, Kodak OG-MAX, EASun MAX
  - **PI30:** Voltronic Axpert King / King II, MKS / MKS II / MKS III, VM II / VM III, KS, MPP Solar PIP-MS / MK / GK, Kodak OG, Mecer SOL-I-AX, EASun ISolar, PowMr, Vevor, Must
  - **PI18:** InfiniSolar V / V II / V IV, MPP Solar MPI Hybrid / LVX6048, EASun iGrid SV, FSP PowerManager Hybrid
  - **PI17:** InfiniSolar 10kW / 15kW 3-Phase, InfiniSolar E / Super / Plus, MPP Solar MPI 10K/15K
  - **PI16:** InfiniSolar 3kW Plus / 10kW Classic, Voltronic Sunny Classic Hybrid
  - **Deye / SunSynk / Sol-Ark (Beta, Modbus RTU):** Deye SUN-5K / 8K / 12K–16K SG04LP1 / SG04LP3, SunSynk, Sol-Ark
  - **Growatt (Beta, Modbus RTU):** Growatt SPF 5000 ES, SPH 6000
- **BMS Protocols:** Daly BMS (RS485/UART & **Bluetooth BLE**), JK BMS (RS485/UART & **Bluetooth BLE**), JBD / Overkill Solar / Xiaoxiang / LiTime / Redodo (**Bluetooth BLE**), Pylontech (RS232), Seplos / Pace / Narada / Shoto (RS485), Victron BMV / SmartShunt (VE.Direct)
- **Integrations:** Octopus Energy API (UK), Generic JSON Tariff API (Worldwide), MQTT (with Home Assistant Auto-Discovery, Energy Dashboard daily kWh sensors, BMS pack telemetry & legacy ICM topic compatibility), EmonCMS, Tailscale Remote Access

---

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE). OpenICM is free software: you may use, modify, and share improvements under the same copyleft license so it remains free for the community.
