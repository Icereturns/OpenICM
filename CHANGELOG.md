# OpenICM Changelog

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
