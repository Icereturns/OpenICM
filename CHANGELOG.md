# OpenICM Changelog

## v1.6.8 (2026-12-29)
### New Features & Fixes
- **Fixed Watchdog 60-Second Restart Loop When Login Is Enabled (`scripts/watchdog.sh`, `/api/health`):** Added a public unauthenticated `/api/health` endpoint and pointed `openicm-watchdog.service` to it (with a 20-second startup grace period) so enabling User Accounts never triggers `401 Unauthorized` watchdog restarts.
- **First-Boot Linux USB Autosuspend Check (`openicm/main.py`):** Automatically ensures `ATTR{power/control}="on"` is in `/etc/udev/rules.d/99-openicm-usb.rules` and wakes all USB ports on Linux startup so existing installations receive the USB sleep fix automatically after updating.
- **Solar PV KPI Breathing Status:** Gently cycles the Solar PV subtitle through **`Max XX.X kW`** → **`Peak today: X.XX kW`** → **`Today: XX.X kWh`**.
- **Tappable Dashboard KPI Deep-Stats Tiles:** Tap any of the 4 Dashboard KPI cards (**Solar PV**, **Battery**, **Grid**, **Home Load**) to open a dismissible Deep-Stats modal displaying live per-inverter MPPT/load breakdowns, BMS bank health, today's totals/peaks, 30-day totals, all-time totals, and all-time records (also available in read-only Viewer tablet mode).

---

## v1.6.7 (2026-12-29)
### Cross-Family Resilience & Update Improvements
- **PI18, PI17 & PI16 Driver Parity (`voltronic_pi18.py`, `voltronic_pi16_pi17.py`):**
  - Added non-disruptive USB watchdog recovery (recovers dropped ports without closing healthy inverters).
  - Added duplicate port and duplicate serial number guards to prevent double-counting Load/PV.
  - Added `PGS0`..`PGSn` parallel-bus fallback for PI18 and PI17 parallel setups when a unit's USB drops offline.
  - Added `PIRI`-based auto-model detection during `Scan & Auto-Bind`.
- **1-Retry USB Wake-Up During Discovery (All Families):** Added a 0.25s wake-up retry on `QID` / `ID` so groggy USB-to-RS232 adapters are found on the first scan.
- **Automatic USB Autosuspend Rule on In-App Updates (`openicm/updater.py`):** Existing Linux/Raspberry Pi installations automatically receive the `ATTR{power/control}="on"` udev rule and live USB wake-up when updating via GitHub OTA or `.zip` upload.

---

## v1.6.6 (2026-12-29)
### Improvements & Fixes
- **Parallel-Bus Fallback (`QPGSn`) for Offline USB Inverters:** When a parallel inverter's USB/RS232 connection drops offline, OpenICM now queries `QPGS0`..`QPGSn` through an online parallel inverter, matches the offline unit by hardware serial number, and populates its live Load W, PV1/PV2 W, Battery V/A, Grid V, Work Mode, and Fault Code instead of dropping to `0`.
- **Non-Disruptive USB Watchdog (`voltronic_pi30.py`):** Recovering a dropped inverter no longer closes or probes ports belonging to healthy inverters.
- **Per-Inverter USB Status Dot on Dashboard Cards:** Added the colorblind-friendly status dot (solid green = direct USB online, hollow blue ring = USB offline / parallel-bus fallback) in the top-right corner of every Dashboard inverter card.
- **Disabled Linux USB Autosuspend (`99-openicm-usb.rules`):** Added `ATTR{power/control}="on"` in `scripts/install_pi.sh` and `scripts/customize_pi_image.sh` so Linux does not suspend idle USB-to-RS232 / USB-HID inverter adapters.

---

## v1.6.5 (2026-12-29)
### Fixes & Improvements
- **Multi-Pack Bluetooth BLE Pacing & BlueZ Recovery:**
  - Added a 1.5-second cooldown between consecutive BLE connections (and 3-second backoff after timeouts or `org.bluez.Error.InProgress`) inside the shared BLE loop.
  - Auto-scales the BLE poll interval and staggers startup across packs when monitoring 3–6+ Bluetooth batteries so BlueZ is not polled continuously back-to-back.
  - Added automatic best-effort `bluetooth.service` / `hci0` recovery if consecutive `InProgress` / timeout errors persist across rounds.
- **Solar PV KPI Card Expanded Up to 9 Inverters:** Dynamically expands the per-inverter PV breakdown from 1 column (1–3 inverters) to 2 columns of 3 (4–6 inverters) and 3 columns of 3 (7–9 inverters).
- **Fixed Legacy ICM Migration Stall at `[1/5]` (`scripts/stop_legacy_icm.sh`):** Excluded OpenICM's own migration scripts from `pkill` so stopping legacy ICM no longer terminates `migrate_from_icm.sh`.
- **Cleaner Web-Triggered Emergency Revert (`scripts/revert_to_icm.sh`):** Detached the delayed `openicm.service` stop so the browser receives the revert confirmation before the service shuts down.
- **No-`sudo` OTA Service Restart (`openicm/updater.py`):** Exits cleanly after 1.5s following an in-app update so `systemd` (`Restart=always`) restarts OpenICM automatically even when passwordless `sudo` is unavailable.

---

## v1.6.4 (2026-12-29)
### Critical Stability Fixes
- **Fixed BLE `TimeoutError` Poll-Loop Crash (`IndexError`):** Empty-message `TimeoutError` exceptions during BLE polling previously crashed the poll loop (`str(exc).splitlines()[0]`), preventing `latest_bms_bank` from populating on multi-pack JK BLE banks. Now handled safely with guaranteed `asyncio.wait_for` lock release inside the shared BLE loop.
- **Serialized BLE Scanning + Stop Scan Button:** Routed `POST /api/bms/ble-scan` through the same serialized shared BLE event loop with a hard timeout so scanning never deadlocks with active BMS polling, and added a **⏹ Stop Scan** button + automatic 22-second client abort timeout so the elapsed timer can never count to infinity.
- **Accurate BMS Status Wording:** Updated the High-Accuracy SOC status text from *"RS485 BMS pack(s)"* to **"BMS pack(s)"** so it reads accurately for both Bluetooth BLE and RS485 battery banks.

---

## v1.6.3 (2026-12-29)
### Fixes & New Features
- **JK BMS Bluetooth BLE Wake-Up Fix:** Sends the JK Device Info wake-up frame (`0x97`) before requesting Cell Info (`0x96`) — verified live on real `JK_B2A24S20P` hardware so multi-pack JK BLE banks stream live cells, SOC, MOSFETs, and temps cleanly.
- **Daly BMS `137°C` Temperature Fix:** Filters out unused Daly `0x96` sensor padding bytes (like `177` → `137°C`) to realistic battery temperatures (`-20°C..85°C`) with `0x92` fallback.
- **Global Celsius / Fahrenheit (`°C` / `°F`) Picker:** Added a Temperature Unit selector in Settings that converts every temperature across the Dashboard, Inverters, Battery & BMS, and History Temperature chart.
- **Clear Battery Alarm Labels:** Fixed BMS alarms displaying as `[Inverter -3] BMS_SOC_L` — they now display cleanly as **`[Battery 3] BMS_SOC_L`**.
- **Read-Only MAC Addresses for Discovered / Connected BLE BMSs:** Locks Bluetooth MAC addresses once discovered via Scan or connected (while keeping manual entry editable when adding an unlisted BMS via *+ Add Battery*).
- **Unique Sequential Inverter Auto-Naming:** Fixed `Scan & Auto-Bind` occasionally naming two inverters `Inverter 1`.
- **1-Line Pi Installer Permissions & Desktop Icons (`scripts/install_pi.sh`):** Automatically creates `~/OpenICM/data`, sets `chown -R` ownership (preventing SQLite read-only/permission errors on fresh installs), and installs both clickable Raspberry Pi Desktop shortcuts (**OpenICM Dashboard** and **OpenICM Migrate & Revert**).

---

## v1.6.2 (2026-12-28)
### New Features & Stability Fixes
- **True 1-Line Raspberry Pi Installer (`scripts/install_pi.sh`):** Updated `README.md` with a single copy-and-paste command (`curl -sSL https://raw.githubusercontent.com/Icereturns/OpenICM/main/scripts/install_pi.sh | bash`) that automatically downloads the latest OpenICM release from GitHub into `~/OpenICM`, creates `.venv`, configures USB & Pi Bluetooth (`dtparam=krnbt=on`), and starts OpenICM — no manual downloading or version-number editing required.
- **Rock-Solid Multi-Pack Bluetooth BLE Polling:**
  - Switched all BLE BMS packs to share one persistent serialized BLE asyncio event loop, eliminating the BlueZ/D-Bus `AccessDenied: Client tried to send a message other than Hello` error when cycling across 2–6+ packs.
  - Holds the full last valid `BMSTelemetry` snapshot (SOC, Volts, Amps, mV cell spread, temps, MOSFETs) across brief transient BLE hiccups (up to 3 missed polls / 120s) so dashboard and BMS tiles never flash to `0`.
  - Shortened `#bmsSubtitle` disconnect status (with full error in hover tooltip) so the **Charge MOS / Discharge MOS / Balance** pills never wrap onto a second line.
- **Dashboard Sponsor Placeholder Tile:** Added a matching tile alongside the Dashboard inverter cards displaying *"Reserved for future sponsor"*.

---

## v1.6.1 (2026-12-28)
### Improvements & Fixes
- **Bluetooth BLE Scanner Polish:**
  - Now displays unnamed BLE BMS dongles (such as older Daly `40:16:*` / `40:17:*` adapters) and automatically recognizes them as **Daly BMS (BLE)**.
  - Results are now sorted strictly by **strongest signal (RSSI) first** so the battery closest to your Raspberry Pi is always at the top.
  - Fixed BlueZ repeat-scan caching so previously seen devices continue to appear on subsequent scans, fixed the green BMS protocol badge display, and replaced the fixed "6 seconds" message with a live elapsed scan timer.
- **Colorblind-Friendly Online Status Indicator:** Changed the top-left connection dot to a **solid green dot (online)** vs. **hollow blue ring (offline)** for unmistakable red-green colorblind contrast.
- **Automatic Pi Bluetooth Setup for Legacy ICM Upgraders:** `scripts/migrate_from_icm.sh` now automatically enables `dtparam=krnbt=on`, `bluetooth.service`, and `bluetooth` group permissions so Raspberry Pi built-in Bluetooth works out of the box on older ICM SD cards without needing an OS upgrade.

---

## v1.6.0 (2026-12-28)
### New Features
- **Bluetooth Low Energy (BLE) BMS Support (Built-in Raspberry Pi Bluetooth):**
  - Connect wirelessly to **JK BMS (BLE)**, **Daly BMS (BLE)**, and **JBD / Overkill Solar / Xiaoxiang / LiTime / Redodo (BLE)** battery packs using the Raspberry Pi 4B / 3 / 5 / Zero 2 W's built-in Bluetooth — no USB-RS485 adapters required!
  - **One-Click Bluetooth BMS Scanner** in *Settings & Import → BMS Bank*: discovers nearby BLE BMS units by name, MAC address, and signal strength, automatically suggests the right protocol, and lets you add packs with one tap.
  - **Phone-App Friendly Round-Robin Polling:** Uses short *connect → read → disconnect* polling bursts so each battery stays free most of the time and scales cleanly to 6+ packs on a single Raspberry Pi.
  - **One-Tap "Pause Bluetooth (5m)" / "Resume" Bar** on the *Battery & BMS* tab so you can open your phone BMS app uninterrupted whenever you want to tweak BMS parameters.
- **One-Click Over-The-Air (OTA) Updates Directly from GitHub:**
  - OpenICM now checks `Icereturns/OpenICM` Releases in the background (100% silent when offline) and shows a clickable **`⬆ Update vX.Y.Z`** pill in the top bar whenever a newer release is available.
  - New **Option 3: One-Click Update Directly from GitHub** panel in *Settings & Import → Software Update* with release-notes preview, editable repository setting, **Check GitHub Now**, and **Download & Install Latest** — feeding directly into the safe self-updater (preserves `data/` & `.venv/`, installs new dependencies like `bleak`, and restarts automatically).
- **Bluetooth-Ready Raspberry Pi SD Card Images:** Updated `scripts/customize_pi_image.sh` so pre-built Desktop & Lite `.img.xz` images include `bluetooth` / `bluez` and `bluetooth` group permissions out of the box.
- **Smarter Auto / Hybrid Battery Capacity Learning:**
  - Uses your inverter's real **Back-to-Battery** (top end) and **Back-to-Grid** (bottom end) voltages from `QPIRI` instead of hardcoded voltages.
  - Treats any user-entered Battery Bank Capacity (Ah) as a **Day-1 guide** and locks onto the real measured usable capacity once learned (accounting for real battery degradation and manufacturer over-rating), persisting in-progress cycle Ah across restarts.
  - Dashboard battery status now gently breathes through **3 states while learning** (`Discharging` → `XXX Ah remaining` → `Learning` / `Charging` → `XXX Ah to go` → `Learning`) and automatically returns to the normal **2 states** once capacity is learned.

## v1.5.2 (2026-12-27)
### Bug Fixes & Polish
- Fixed Chart.js 4 `this._fn is not a function` crash when graphing sparse/null points by using explicit per-type animation configs in `createChartSafe()`.
- Fixed dashboard blank screen (`Cannot set properties of null`) where `i18n.js` replaced child `<span>` elements inside KPI headers.
- Aligned **Upload & Apply .zip Update** and **Apply Update from Folder** buttons horizontally in *Settings & Import → Software Update*.

---

## v1.5.0 (2026-12-27)
### New Features
- **Interactive History Metric Switcher (Long-Term & 24-Hour):** Tap metric buttons across **Daily (30d/90d)**, **Weekly**, **Monthly**, and **Yearly** views to plot **Energy (kWh)**, **Battery Volts (Min/Avg/Max)**, **Grid Volts (Min/Avg/Max)**, **Battery SOC (Min/Avg/Max %)**, and **Peak Power (Load / PV W)** — plus **Battery Volts / Amps / SOC** on the zoomable **24-Hour Breakdown**.
- **3rd History Chart — System Temperatures (°C):** Dedicated temperature chart with independent ON/OFF toggle buttons for **Inverter Temp**, **Raspberry Pi CPU Temp** (auto-read from `/sys/class/thermal/thermal_zone0/temp`), and **Battery Temp**, plus a selector for **All Inverters (Averaged)**, **Each Inverter Separately**, or a specific unit (**Inverter 1–9+**). Automatically includes historic inverter temperatures imported from `ICMSolar.db`.
- **4-Way Automation Mode Selector:** Replaced overlapping checkboxes with a single clear 4-way selector:
  1. **OFF** *(OpenICM is monitoring the system only)* — greys out both the 48-slot schedule and Dynamic Tariff rules.
  2. **Scheduled** *(use the above schedule)* — greys out Dynamic Tariff rules.
  3. **Dynamic Tariff** *(API Driven)* — greys out the 48-slot schedule.
  4. **Dynamic Tariff** *(API Driven — 48 Slot Schedule Fallback if API Offline)* — both active.
- **Battery & BMS Polish:**
  - **Breathing Battery Status Indicator on Dashboard:** Gently fades between **`Discharging` ↔ `XXX Ah remaining`** and **`Charging` ↔ `XXX Ah to go`** whenever real capacity is active (Amber Calculated/Learned Capacity or Green RS485 BMS).
  - Added a prominent **Learned Capacity** box (`Learning...` → learned Ah) below Battery Bank Capacity, tightened the Auto/Hybrid wording to *"Auto / Hybrid Learning — learns Ah capacity across full cycles"*, and split live stats onto clean separate lines (**Tracked:**, **Seen V:**, **Seen A:**).
- **30-Language Selector:** Added a live **Language** selector in Settings supporting the top 30 world languages (with automatic RTL layout for Arabic, Hebrew, and Urdu).

### Bug Fixes & UI Improvements
- **Bulletproof Chart Persistence:** Eliminated disappearing charts when switching Light ↔ Dark themes or navigating to the History tab using a safe Chart.js registry helper, in-place theme re-renders, and async fetch race guards.
- **Mobile Portrait ↔ Landscape Rotation Fix:** Added strict CSS canvas containment (`min-width: 0; max-width: 100%; overflow: hidden`) and settled `screen.orientation` / `resize` chart re-fitting so rotating a phone never squashes text or drops charts.
- **Acknowledge / Clear Alarms in App:** Clicking **Acknowledge in App** now genuinely suppresses those acknowledged alarms from the Dashboard red banner and nav badge until they clear on the inverter and re-trigger (or until you click **Re-Poll Inverter Faults**).
- **Integrations Card Alignment:** Aligned the **MQTT** and **EmonCMS** **Save Integrations** buttons cleanly at the same bottom edge.
- **Updated Built-in Help Guide** to cover all new v1.5.0 features.

---

## v1.4.0 (2026-12-26)
- Added **User Accounts & Role-Based Access Control** (**Administrator**, **Regular User**, **Viewer** for wall-mounted house tablets).
- Added **Progressive Web App (PWA)** manifest, icons, and service worker for full-screen mobile/tablet installation.
- Added comprehensive `README.md` (Legacy ICM upgrade first, then fresh Raspberry Pi & Linux install), MIT `LICENSE`, and `.gitignore`.

## v1.3.0 (2026-12-26)
- Added **Protocol Family → Inverter Model Popup Picker** (**PI30MAX**, **PI30**, **PI18**, **PI17**, **PI16**) with 20+ models and 60+ OEM aliases, including 5th-gen **Axpert Ultra 11kW** and **MAX Duplex 11kW**.
- Added **Auto-Model Detection** during **Scan & Auto-Bind Serial #** (`QID`/`QPI`/`QMN`/`QPIRI`/`QPIGS2`).
- Added capability-gated **Model-Specific Hardware Features** (Dual AC Output L2, Dual AC Input Grid/Generator, Battery Equalization, Low DC Cut-Off, AC Input Range, QFLAG & RGB LED Ring, Hybrid Grid Feed-In).
- Spacious 2-row cards for configured inverters in Settings.

## v1.2.0 (2026-12-26)
- Added **Voltronic PI18**, **PI17**, and **PI16** protocol drivers alongside **PI30 / PI30MAX**.
- Added **3-Tier Battery SOC Calculation** (Red Voltage / Amber Capacity Used with **LiFePO4 / NMC / Lead-Acid** chemistry & Auto-Hybrid / Green RS485 BMS).
- Added **Symmetrical 1h–24h Scale & ◀ / ▶ Scan Window** sliders on Dashboard and History.
- Fixed `Parallel HS` / `Parallel SL` master/slave detection via `QPGS1` and strict `QID` serial validation.
