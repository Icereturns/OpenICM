from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List

from openicm.drivers.base import AlarmItem


@dataclass
class BMSTelemetry:
    connected: bool = False
    driver: str = "none"
    name: str = "Battery BMS"
    pack_voltage: float = 0.0
    pack_current: float = 0.0  # positive = charging, negative = discharging
    soc: float = 0.0
    soh: float = 100.0
    remaining_ah: float = 0.0
    capacity_ah: float = 0.0
    cycles: int = 0
    cell_voltages: List[float] = field(default_factory=list)
    temperatures_c: List[float] = field(default_factory=list)
    mos_temp_c: float = 0.0
    charge_mos_on: bool = True
    discharge_mos_on: bool = True
    balancing: bool = False
    alarms: List[AlarmItem] = field(default_factory=list)
    last_error: str = ""

    @property
    def pack_watts(self) -> float:
        return round(self.pack_voltage * self.pack_current, 1)

    @property
    def min_cell_v(self) -> float:
        return round(min(self.cell_voltages), 4) if self.cell_voltages else 0.0

    @property
    def max_cell_v(self) -> float:
        return round(max(self.cell_voltages), 4) if self.cell_voltages else 0.0

    @property
    def cell_delta_mv(self) -> float:
        if not self.cell_voltages:
            return 0.0
        return round((max(self.cell_voltages) - min(self.cell_voltages)) * 1000.0, 1)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["pack_watts"] = self.pack_watts
        d["min_cell_v"] = self.min_cell_v
        d["max_cell_v"] = self.max_cell_v
        d["cell_delta_mv"] = self.cell_delta_mv
        d["cell_count"] = len(self.cell_voltages)
        return d


class BMSDriver(ABC):
    driver_name: str = "none"

    @abstractmethod
    def connect(self) -> None:
        pass

    @abstractmethod
    def disconnect(self) -> None:
        pass

    @abstractmethod
    def poll(self, fallback_voltage: float = 0.0, fallback_amps: float = 0.0, fallback_soc: float = 0.0) -> BMSTelemetry:
        pass
