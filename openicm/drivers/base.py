from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class AlarmItem:
    code: str
    severity: str  # "fault" | "warning"
    description: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class InverterTelemetry:
    inverter_id: int
    name: str
    connected: bool = True
    active_port: str = ""
    pinned_serial: str = ""
    serial_number: str = ""
    firmware_main: str = ""
    firmware_panel: str = ""
    model: str = "Voltronic PI30"
    rated_ac_w: int = 11000
    max_pv_w: int = 11000
    role: str = "main"  # "main" | "charger_only" | "standalone"
    group_name: str = "Main Bank"
    parallel_role: str = "Parallel"  # "Single" | "Master" | "Slave" | "Parallel"
    fault_code: str = "00"
    work_mode: str = "Unknown"  # "Battery" | "Line" | "Standby" | "Fault" | "Power On" | "Bypass"
    work_mode_code: str = ""
    output_priority: str = "SBU"  # "GRID" | "SOLAR" | "SBU" | "SUB"
    charger_priority: str = "SOLAR_ONLY"  # "UTILITY_FIRST" | "SOLAR_FIRST" | "UTILITY_AND_SOLAR" | "SOLAR_ONLY"
    grid_voltage: float = 0.0
    grid_frequency: float = 0.0
    ac_output_voltage: float = 0.0
    ac_output_frequency: float = 0.0
    ac_output_apparent_va: float = 0.0
    ac_output_active_w: float = 0.0
    load_percent: float = 0.0
    bus_voltage: float = 0.0
    battery_voltage: float = 0.0
    battery_charge_amps: float = 0.0
    battery_discharge_amps: float = 0.0
    battery_soc: float = 0.0
    heatsink_temp_c: float = 0.0
    pv1_voltage: float = 0.0
    pv1_current: float = 0.0
    pv1_watts: float = 0.0
    pv2_voltage: float = 0.0
    pv2_current: float = 0.0
    pv2_watts: float = 0.0
    scc_battery_voltage: float = 0.0
    grid_watts: float = 0.0
    max_ac_charge_amps: int = 60
    max_total_charge_amps: int = 80
    bulk_voltage: float = 55.2
    float_voltage: float = 54.0
    back_to_grid_voltage: float = 48.0
    back_to_discharge_voltage: float = 53.0
    overload_restart_enabled: bool = True
    overtemp_restart_enabled: bool = True
    settings_synced: bool = False
    supported_ac_charge_amps: List[int] = field(default_factory=list)
    supported_total_charge_amps: List[int] = field(default_factory=list)
    consecutive_failures: int = 0
    via_parallel_bus: bool = False
    alarms: List[AlarmItem] = field(default_factory=list)
    last_error: str = ""

    @property
    def total_pv_watts(self) -> float:
        return round(self.pv1_watts + self.pv2_watts, 1)

    @property
    def battery_net_amps(self) -> float:
        return round(self.battery_charge_amps - self.battery_discharge_amps, 2)

    @property
    def battery_watts(self) -> float:
        return round(self.battery_net_amps * self.battery_voltage, 1)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["total_pv_watts"] = self.total_pv_watts
        d["battery_net_amps"] = self.battery_net_amps
        d["battery_watts"] = self.battery_watts
        return d


@dataclass
class SystemTelemetry:
    timestamp: str
    driver: str
    inverters: List[InverterTelemetry] = field(default_factory=list)
    total_grid_w: float = 0.0
    total_load_w: float = 0.0
    total_pv_w: float = 0.0
    total_battery_w: float = 0.0
    battery_voltage: float = 0.0
    battery_amps: float = 0.0
    battery_soc: float = 0.0
    grid_voltage: float = 0.0
    grid_frequency: float = 0.0
    max_temp_c: float = 0.0
    system_mode: str = "Unknown"
    active_alarms: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "driver": self.driver,
            "inverters": [inv.to_dict() for inv in self.inverters],
            "total_grid_w": round(self.total_grid_w, 1),
            "total_load_w": round(self.total_load_w, 1),
            "total_pv_w": round(self.total_pv_w, 1),
            "total_battery_w": round(self.total_battery_w, 1),
            "battery_voltage": round(self.battery_voltage, 2),
            "battery_amps": round(self.battery_amps, 2),
            "battery_soc": round(self.battery_soc, 1),
            "grid_voltage": round(self.grid_voltage, 1),
            "grid_frequency": round(self.grid_frequency, 2),
            "max_temp_c": round(self.max_temp_c, 1),
            "system_mode": self.system_mode,
            "active_alarms": self.active_alarms,
        }


class InverterDriver(ABC):
    """Abstract driver interface for inverter hardware & simulators."""

    driver_name: str = "base"

    @abstractmethod
    def connect(self) -> None:
        pass

    @abstractmethod
    def disconnect(self) -> None:
        pass

    @abstractmethod
    def poll(self) -> SystemTelemetry:
        pass

    @abstractmethod
    def set_output_priority(self, mode: str, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        """Set output source priority: 'GRID' (Utility), 'SOLAR', 'SBU', or 'SUB'."""
        pass

    @abstractmethod
    def set_charger_priority(self, mode: str, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        """Set charger priority: 'UTILITY_FIRST', 'SOLAR_FIRST', 'UTILITY_AND_SOLAR', 'SOLAR_ONLY'."""
        pass

    @abstractmethod
    def set_max_ac_charge_amps(self, amps: int, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        pass

    @abstractmethod
    def set_max_total_charge_amps(self, amps: int, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        pass

    @abstractmethod
    def set_bulk_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        pass

    @abstractmethod
    def set_float_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        pass

    @abstractmethod
    def set_back_to_grid_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        pass

    @abstractmethod
    def set_back_to_discharge_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        pass

    def send_raw_command(self, cmd: str, inverter_id: int = 1) -> Tuple[bool, str]:
        return False, "Raw commands not supported by this driver"

    def set_auto_restart(
        self,
        overload_restart: Optional[bool] = None,
        overtemp_restart: Optional[bool] = None,
        inverter_id: Optional[int] = None,
    ) -> Tuple[bool, str]:
        return False, "Auto-restart flags not supported by this driver"

    def discover_inverters(self) -> List[Dict[str, Any]]:
        """Scan connected ports and return list of {serial_number, port, transport}."""
        return []

    def recover_inverter(self, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        """Trigger targeted USB reset + serial-number port re-discovery."""
        return False, "USB recovery not supported by this driver"

    def resync_settings(self, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        """Force immediate re-read of live inverter parameters (QPIRI/QFLAG/QMUCHGCR/QMCHGCR)."""
        return True, "Resync queued"

    def set_advanced_features(
        self,
        features: Dict[str, Any],
        inverter_id: Optional[int] = None,
        role: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Apply model/family-specific features (dual AC output, equalization, QFLAG, RGB LED, grid feed-in)."""
        return False, "Advanced feature controls not supported by this driver"
