from __future__ import annotations

from typing import Any, Dict, List

# Protocol families supported by OpenICM.
# Clicking a family in the UI opens a dismissible catalog modal showing all known
# inverters & OEM rebrands in that family so users can pick their exact machine.
PROTOCOL_FAMILIES: Dict[str, Dict[str, Any]] = {
    "voltronic_pi30max": {
        "id": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "name": "PI30MAX Family",
        "short_desc": "High-capacity, Dual-MPPT & Twin Dual-AC-Output Off-Grid Inverters",
        "brands": "Voltronic Axpert MAX / MAX II / MKS2 / MKS IV / VM IV Twin, MPP Solar PIP-MAX / LV6548, Kodak OG-MAX, EG4 6500EX, EASun MAX",
    },
    "voltronic_pi30": {
        "id": "voltronic_pi30",
        "driver": "voltronic_pi30",
        "name": "PI30 Family",
        "short_desc": "Classic & Standard Voltronic Off-Grid Inverters (Single MPPT)",
        "brands": "Voltronic Axpert MKS / King / VM II / VM III / KS, MPP Solar PIP-MS / MK / GK, Kodak OG, Mecer SOL-I-AX, EASun ISolar, PowMr, Vevor, Must",
    },
    "voltronic_pi18": {
        "id": "voltronic_pi18",
        "driver": "voltronic_pi18",
        "name": "PI18 Family",
        "short_desc": "High-Frequency Grid-Tie Hybrids with Feed-In / Export Control",
        "brands": "Voltronic InfiniSolar V / V II / V IV, MPP Solar MPI Hybrid / LVX, EASun iGrid SV, FSP PowerManager Hybrid",
    },
    "voltronic_pi17": {
        "id": "voltronic_pi17",
        "driver": "voltronic_pi17",
        "name": "PI17 Family",
        "short_desc": "Commercial & 3-Phase InfiniSolar Hybrids (CRC Framed)",
        "brands": "Voltronic InfiniSolar 10kW / 15kW 3-Phase, InfiniSolar E / Plus / Super, MPP Solar MPI 10K/15K, FSP 3-Phase",
    },
    "voltronic_pi16": {
        "id": "voltronic_pi16",
        "driver": "voltronic_pi16",
        "name": "PI16 Family",
        "short_desc": "Classic InfiniSolar & Sunny Grid-Tie Hybrids",
        "brands": "Voltronic InfiniSolar 3kW Plus / 10kW Classic, Sunny Grid-Tie Hybrid, MPP Solar MPI 3K Classic",
    },
    "deye_modbus": {
        "id": "deye_modbus",
        "driver": "deye_modbus",
        "name": "Deye / SunSynk (Beta)",
        "short_desc": "Modbus RTU over RS485 (9600 baud) — Hybrid Single & 3-Phase",
        "brands": "Deye SUN-SG01/SG03/SG04/SG05, SunSynk 3.6kW–16kW, Sol-Ark 8K/12K/15K",
    },
    "growatt_modbus": {
        "id": "growatt_modbus",
        "driver": "growatt_modbus",
        "name": "Growatt (Beta)",
        "short_desc": "Modbus RTU over RS485 / USB-Serial (9600 baud) — SPF Off-Grid & SPH Hybrid",
        "brands": "Growatt SPF 3000–6000 ES / ES Plus / HVM, Growatt SPH 3000–10000 Hybrid",
    },
}


def _feat(
    dual_mppt: bool = False,
    dual_ac_output: bool = False,
    dual_ac_input: bool = False,
    battery_equalization: bool = True,
    ac_input_range: bool = True,
    low_dc_cutoff: bool = True,
    qflag_controls: bool = True,
    rgb_led_ring: bool = False,
    grid_feed_in: bool = False,
    parallel_capable: bool = True,
) -> Dict[str, bool]:
    return {
        "dual_mppt": dual_mppt,
        "dual_ac_output": dual_ac_output,
        "dual_ac_input": dual_ac_input,
        "battery_equalization": battery_equalization,
        "ac_input_range": ac_input_range,
        "low_dc_cutoff": low_dc_cutoff,
        "qflag_controls": qflag_controls,
        "rgb_led_ring": rgb_led_ring,
        "grid_feed_in": grid_feed_in,
        "parallel_capable": parallel_capable,
    }


# Verified datasheet ratings & per-model hardware capability flags.
INVERTER_MODELS: Dict[str, Dict[str, Any]] = {
    # ===================== PI30MAX FAMILY =====================
    "axpert_ultra_11k": {
        "label": "Axpert Ultra 11kW (Dual AC In + Dual AC Out · 2×5.5kW PV · Internal CT)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert Ultra 11kW", "Axpert Ultra 11K", "Kodak Ultra 11kW", "Voltronic 5th Gen 11kW"],
        "rated_ac_w": 11000,
        "max_pv_w": 11000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 5500,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, dual_ac_input=True, rgb_led_ring=True, parallel_capable=True),
    },
    "max_duplex_11k": {
        "label": "Axpert MAX II / MAX E Duplex 11kW (Dual AC In + Dual AC Out · 2×5.5kW PV)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MAX II Duplex 11kW", "Axpert MAX E Duplex 11kW", "Axpert MAX Duplex 8kW/11kW", "Kodak OG-11 Duplex"],
        "rated_ac_w": 11000,
        "max_pv_w": 11000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 5500,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, dual_ac_input=True, rgb_led_ring=True, parallel_capable=True),
    },
    "mks2_11000": {
        "label": "Axpert MAX / MKS2-11000 Twin (11kW · 2×5.5kW PV · Dual AC Out)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MAX 11kW", "MKS2-11000", "Axpert MAX II 11kW", "Axpert MAX E 11kW Twin", "Kodak OG-10/11", "EASun MAX 11kW"],
        "rated_ac_w": 11000,
        "max_pv_w": 11000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 5500,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, rgb_led_ring=True, parallel_capable=True),
    },
    "max_10k": {
        "label": "Axpert MAX II 10kW / 10.2kW Twin (2×5.1kW PV · Dual AC Out)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MAX II 10kW", "Axpert MAX 10.2kW", "Kodak OG-10.0", "EASun SMG II 10.2kW"],
        "rated_ac_w": 10200,
        "max_pv_w": 10200,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 5100,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, rgb_led_ring=True, parallel_capable=True),
    },
    "max_8k": {
        "label": "Axpert MAX 8kW / MAX II 8kW / PIP-8048MAX (2×4kW PV · Dual AC Out)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MAX 8kW", "Axpert MAX II 8kW", "Axpert MAX E 8kW", "PIP-8048MAX", "Kodak OG-8.0"],
        "rated_ac_w": 8000,
        "max_pv_w": 8000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 4000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, rgb_led_ring=True, parallel_capable=True),
    },
    "max_7_2k": {
        "label": "Axpert MAX 7.2kW / PIP-7248MAX / Kodak OG-7.2 (2×4kW PV)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MAX 7.2kW", "PIP-7248MAX", "Kodak OG-7.2", "Mecer SOL-I-AX-7.2M"],
        "rated_ac_w": 7200,
        "max_pv_w": 8000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 4000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, rgb_led_ring=True, parallel_capable=True),
    },
    "lv6548_eg4": {
        "label": "MPP Solar LV6548 / LV6048MAX / EG4 6500EX (6.5kW · 2×4kW PV)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["MPP Solar LV6548", "LV6048MAX", "PIP-6548", "EG4 6500EX-48"],
        "rated_ac_w": 6500,
        "max_pv_w": 8000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 4000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, rgb_led_ring=False, parallel_capable=True),
    },
    "mks4_5_6k": {
        "label": "Axpert MKS IV 5.6kW / 6kW Twin (6kW PV · RGB LED)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MKS IV 5.6kW", "Axpert MKS IV 6kW", "Kodak OG-5.6", "Mecer SOL-I-AX-5.6M4"],
        "rated_ac_w": 5600,
        "max_pv_w": 6000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 6000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=True, rgb_led_ring=True, parallel_capable=True),
    },
    "vm4_twin_6k": {
        "label": "Axpert VM IV 4kW / 6kW Twin (6kW PV · Dual AC Out · RGB LED)",
        "family": "voltronic_pi30max",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert VM IV 6kW Twin", "Axpert VM IV 4kW Twin", "EASun ISolar SMX 5.6kW"],
        "rated_ac_w": 6000,
        "max_pv_w": 6000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 6000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=True, rgb_led_ring=True, parallel_capable=False),
    },

    # ===================== PI30 FAMILY =====================
    "king_5k": {
        "label": "Axpert King / King II 5kW / Kodak OG-5.48 King (5kW PV)",
        "family": "voltronic_pi30",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert King 5kW", "Axpert King II 5kW", "PIP-5048MK", "PIP-5048MKX", "Kodak OG-5.48 King", "Mecer King 5kW"],
        "rated_ac_w": 5000,
        "max_pv_w": 5000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 5000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=False, rgb_led_ring=False, parallel_capable=True),
    },
    "mks_5k": {
        "label": "Axpert MKS / MKS II / MKS III 5kW / PIP-5048MS (4kW–5kW PV)",
        "family": "voltronic_pi30",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MKS 5kW", "Axpert MKS II 5kW", "Axpert MKS III 5kW", "PIP-5048MS", "PIP-5048MG", "Mecer SOL-I-AX-5P", "RCT Axpert 5kVA"],
        "rated_ac_w": 5000,
        "max_pv_w": 5000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 5000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=False, rgb_led_ring=False, parallel_capable=True),
    },
    "vm3_5k": {
        "label": "Axpert VM II / VM III 5kW / PIP-5048GK (5kW PV · Single Unit)",
        "family": "voltronic_pi30",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert VM II 5kW", "Axpert VM III 5kW", "PIP-5048GK", "Kodak OG-5.48", "EASun ISolar SM 5kW", "PowMr 5.5kW", "Vevor 5500W"],
        "rated_ac_w": 5000,
        "max_pv_w": 5000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 5000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=False, rgb_led_ring=False, parallel_capable=False),
    },
    "mks_4k": {
        "label": "Axpert MKS 4kW / PIP-4048MS / PIP-4048MST (4kW PV)",
        "family": "voltronic_pi30",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert MKS 4kW", "PIP-4048MS", "PIP-4048MST", "Mecer SOL-I-AX-5M (4kW)"],
        "rated_ac_w": 4000,
        "max_pv_w": 4000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 4000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=False, rgb_led_ring=False, parallel_capable=True),
    },
    "mks_3k_24v": {
        "label": "Axpert KS / MKS / VM II 3kW (24V · PIP-3024 / PIP-2424)",
        "family": "voltronic_pi30",
        "driver": "voltronic_pi30",
        "aliases": ["Axpert 3kW 24V", "PIP-3024MSXE", "PIP-2424MSE", "Kodak OG-3.24", "EASun SM 3kW", "Must PV1800 3kW"],
        "rated_ac_w": 3000,
        "max_pv_w": 3000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 3000,
        "battery_nominal_v": 24,
        "features": _feat(dual_mppt=False, dual_ac_output=False, rgb_led_ring=False, parallel_capable=False),
    },

    # ===================== PI18 FAMILY =====================
    "infini_v_5k": {
        "label": "InfiniSolar V / V II / V IV 5kW–5.6kW (PI18 · Grid Feed-In)",
        "family": "voltronic_pi18",
        "driver": "voltronic_pi18",
        "aliases": ["InfiniSolar V 5kW", "InfiniSolar V II 5kW", "InfiniSolar V IV 5.6kW", "MPP Solar MPI 5K", "EASun iGrid SV IV 5.6kW", "FSP Hybrid 5kW"],
        "rated_ac_w": 5600,
        "max_pv_w": 6000,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 6000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    "infini_v4_8k": {
        "label": "InfiniSolar V IV 8kW / 11kW Hybrid (PI18 · Dual MPPT · Feed-In)",
        "family": "voltronic_pi18",
        "driver": "voltronic_pi18",
        "aliases": ["InfiniSolar V IV 8kW", "InfiniSolar V IV 11kW", "EASun iGrid SV IV 8kW"],
        "rated_ac_w": 8000,
        "max_pv_w": 8000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 4000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    "mpp_lvx_6048": {
        "label": "MPP Solar LVX6048 / LVX6048WP / InfiniSolar LV (PI18 · Split-Phase)",
        "family": "voltronic_pi18",
        "driver": "voltronic_pi18",
        "aliases": ["MPP Solar LVX6048", "LVX6048WP", "InfiniSolar LV 6kW", "PIP-LVX"],
        "rated_ac_w": 6000,
        "max_pv_w": 6000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 3000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },

    # ===================== PI17 FAMILY =====================
    "mpi_hybrid_10k": {
        "label": "InfiniSolar / MPI Hybrid 10kW 3-Phase (PI17 · 2×7.4kW PV · Feed-In)",
        "family": "voltronic_pi17",
        "driver": "voltronic_pi17",
        "aliases": ["InfiniSolar 10kW 3P", "InfiniSolar V II WP 3P", "MPP Solar MPI 10K", "FSP PowerManager 10kW 3P"],
        "rated_ac_w": 10000,
        "max_pv_w": 14850,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 7425,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    "mpi_hybrid_15k": {
        "label": "InfiniSolar / MPI Hybrid 15kW 3-Phase (PI17 · 2×11kW PV · Feed-In)",
        "family": "voltronic_pi17",
        "driver": "voltronic_pi17",
        "aliases": ["InfiniSolar 15kW 3P", "MPP Solar MPI 15K", "FSP PowerManager 15kW 3P"],
        "rated_ac_w": 15000,
        "max_pv_w": 22500,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 11250,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    "infini_e_5_5k": {
        "label": "InfiniSolar E 5.5kW / Super 4kW (PI17 · Grid Feed-In)",
        "family": "voltronic_pi17",
        "driver": "voltronic_pi17",
        "aliases": ["InfiniSolar E 5.5kW", "InfiniSolar Super 4kW", "MPP Solar MPI 5.5K"],
        "rated_ac_w": 5500,
        "max_pv_w": 6500,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 3250,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },

    # ===================== PI16 FAMILY =====================
    "infini_3k": {
        "label": "InfiniSolar 3kW Plus / MPI 3K Classic (PI16 · Grid Feed-In)",
        "family": "voltronic_pi16",
        "driver": "voltronic_pi16",
        "aliases": ["InfiniSolar 3kW Plus", "InfiniSolar 3kW", "MPP Solar MPI 3K", "Voltronic Sunny 3kW"],
        "rated_ac_w": 3000,
        "max_pv_w": 4500,
        "mppt_count": 1,
        "max_pv_per_mppt_w": 4500,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=False, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=False),
    },
    "infini_10k_pi16": {
        "label": "InfiniSolar 10kW Classic / MPI 10K Classic (PI16 · Grid Feed-In)",
        "family": "voltronic_pi16",
        "driver": "voltronic_pi16",
        "aliases": ["InfiniSolar 10kW Classic", "MPP Solar MPI 10K Classic", "Voltronic Sunny 10kW"],
        "rated_ac_w": 10000,
        "max_pv_w": 14850,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 7425,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    # ===================== DEYE / SUNSYNK / SOL-ARK (BETA) =====================
    "deye_sun_5k_sg03": {
        "label": "Deye / SunSynk 5kW Hybrid (SUN-5K-SG03LP1 · 2 MPPT · Gen In · Smart Load)",
        "family": "deye_modbus",
        "driver": "deye_modbus",
        "aliases": ["Deye SUN-5K-SG03LP1", "SunSynk 5kW ECCO", "Sol-Ark 5K", "Deye 3.6kW", "Deye 6kW"],
        "rated_ac_w": 5000,
        "max_pv_w": 6500,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 3250,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, dual_ac_input=True, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    "deye_sun_8k_sg01": {
        "label": "Deye / SunSynk 8kW Hybrid (SUN-8K-SG01LP1 · 2 MPPT · Gen In · Smart Load)",
        "family": "deye_modbus",
        "driver": "deye_modbus",
        "aliases": ["Deye SUN-8K-SG01LP1", "SunSynk 8kW", "Sol-Ark 8K", "Deye 8kW"],
        "rated_ac_w": 8000,
        "max_pv_w": 10400,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 5200,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, dual_ac_input=True, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    "deye_sun_12k_sg04": {
        "label": "Deye / SunSynk 12kW–16kW Hybrid (SUN-12K/16K · Gen In · Smart Load)",
        "family": "deye_modbus",
        "driver": "deye_modbus",
        "aliases": ["Deye SUN-12K-SG04LP3", "Deye SUN-16K-SG01LP1", "SunSynk 12kW", "SunSynk 16kW", "Sol-Ark 12K", "Sol-Ark 15K"],
        "rated_ac_w": 12000,
        "max_pv_w": 15600,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 7800,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=True, dual_ac_input=True, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
    # ===================== GROWATT (BETA) =====================
    "growatt_spf5000es": {
        "label": "Growatt SPF 5000 ES / 6000 ES Plus (Off-Grid · Modbus RTU)",
        "family": "growatt_modbus",
        "driver": "growatt_modbus",
        "aliases": ["Growatt SPF 5000 ES", "Growatt SPF 6000 ES Plus", "Growatt SPF 3500 ES", "Growatt SPF 5000TL HVM"],
        "rated_ac_w": 5000,
        "max_pv_w": 6000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 3000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=True, qflag_controls=False, grid_feed_in=False, parallel_capable=True),
    },
    "growatt_sph6000": {
        "label": "Growatt SPH 3000–10000 Hybrid (Grid-Tie Hybrid · Modbus RTU)",
        "family": "growatt_modbus",
        "driver": "growatt_modbus",
        "aliases": ["Growatt SPH 3000", "Growatt SPH 5000", "Growatt SPH 6000", "Growatt SPH 10000TL3"],
        "rated_ac_w": 6000,
        "max_pv_w": 8000,
        "mppt_count": 2,
        "max_pv_per_mppt_w": 4000,
        "battery_nominal_v": 48,
        "features": _feat(dual_mppt=True, dual_ac_output=False, battery_equalization=False, qflag_controls=False, grid_feed_in=True, parallel_capable=True),
    },
}


def get_model_spec(model_key: str) -> Dict[str, Any]:
    return INVERTER_MODELS.get(model_key, INVERTER_MODELS["mks2_11000"])


def guess_model_from_probe(
    qpi: str = "",
    qmn: str = "",
    rated_ac_w: float = 0.0,
    battery_nominal_v: float = 48.0,
    has_pv2: bool = False,
) -> str:
    """
    Auto-select the most probable inverter model ID from live QPI / QMN / QPIRI / QPIGS2 probe data.
    """
    qpi_u = (qpi or "").strip().upper()
    qmn_u = (qmn or "").strip().upper()

    # 1. Protocol-specific families first (PI16 / PI17 / PI18)
    if "PI16" in qpi_u:
        return "infini_10k_pi16" if rated_ac_w >= 7000 else "infini_3k"
    if "PI17" in qpi_u:
        if rated_ac_w >= 13000:
            return "mpi_hybrid_15k"
        if rated_ac_w >= 8000:
            return "mpi_hybrid_10k"
        return "infini_e_5_5k"
    if "PI18" in qpi_u:
        if "LVX" in qmn_u:
            return "mpp_lvx_6048"
        if rated_ac_w >= 7000 or has_pv2:
            return "infini_v4_8k"
        return "infini_v_5k"

    # 2. Direct QMN string matching for PI30 / PI30MAX models
    if "ULTRA" in qmn_u:
        return "axpert_ultra_11k"
    if "DUPLEX" in qmn_u:
        return "max_duplex_11k"
    if "MKS2" in qmn_u or "MKSII" in qmn_u or "11000" in qmn_u or "11K" in qmn_u:
        return "mks2_11000"
    if "10200" in qmn_u or "10000" in qmn_u or "MAXII-10" in qmn_u or "MAX-10" in qmn_u:
        return "max_10k"
    if "8048" in qmn_u or "MAX-8" in qmn_u or "8000" in qmn_u:
        return "max_8k"
    if "7248" in qmn_u or "7200" in qmn_u or "7.2" in qmn_u:
        return "max_7_2k"
    if "6548" in qmn_u or "6500" in qmn_u or "LV6548" in qmn_u:
        return "lv6548_eg4"
    if "MKS4" in qmn_u or "MKSIV" in qmn_u or "5600" in qmn_u:
        return "mks4_5_6k"
    if "VM4" in qmn_u or "VMIV" in qmn_u or "VM-IV" in qmn_u:
        return "vm4_twin_6k"
    if "KING" in qmn_u or "5048MK" in qmn_u:
        return "king_5k"
    if "VM3" in qmn_u or "VMIII" in qmn_u or "VM2" in qmn_u or "VMII" in qmn_u or "5048GK" in qmn_u:
        return "vm3_5k"
    if "4048" in qmn_u:
        return "mks_4k"
    if "3024" in qmn_u or "2424" in qmn_u:
        return "mks_3k_24v"

    # 3. Fallback by measured QPIRI ratings & dual-MPPT probe
    if battery_nominal_v > 0 and battery_nominal_v <= 30.0:
        return "mks_3k_24v"
    if rated_ac_w >= 10500:
        return "mks2_11000"
    if rated_ac_w >= 9500:
        return "max_10k"
    if rated_ac_w >= 7600:
        return "max_8k"
    if rated_ac_w >= 6800:
        return "max_7_2k"
    if rated_ac_w >= 6200:
        return "lv6548_eg4" if has_pv2 else "vm4_twin_6k"
    if rated_ac_w >= 5400:
        return "mks4_5_6k"
    if rated_ac_w >= 4500:
        return "mks_5k"
    if rated_ac_w >= 3500:
        return "mks_4k"
    if has_pv2 or "PI30MAX" in qpi_u:
        return "max_8k"
    return "mks_5k"


def get_catalog_payload() -> Dict[str, Any]:
    """Return full Protocol Family + Inverter Model catalog for the frontend popup picker."""
    families_out: List[Dict[str, Any]] = []
    for fam_id, fam in PROTOCOL_FAMILIES.items():
        models = [
            {"id": mid, **mspec}
            for mid, mspec in INVERTER_MODELS.items()
            if mspec.get("family") == fam_id
        ]
        families_out.append({**fam, "models": models})
    return {
        "families": families_out,
        "models": INVERTER_MODELS,
    }
