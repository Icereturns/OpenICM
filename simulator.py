from __future__ import annotations

import random
from typing import Any, Dict, List

from openicm.bms.base import BMSDriver, BMSTelemetry
from openicm.drivers.base import AlarmItem


class SimulatorBMSDriver(BMSDriver):
    """Realistic 16S LiFePO4 BMS simulator supporting multi-pack parallel banks."""

    driver_name = "simulator"

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.pack_id = int(cfg.get("id", 1))
        self.pack_name = str(cfg.get("name") or f"Battery {self.pack_id}")
        self.cell_count = int(cfg.get("cell_count", 16))
        self.capacity_ah = float(cfg.get("capacity_ah", 360.0))
        rng = random.Random(1000 + self.pack_id * 37)
        self._cell_offsets = [rng.uniform(-0.006, 0.006) for _ in range(self.cell_count)]
        self._soc_offset = rng.uniform(-1.2, 1.2)
        self._temp_offset = rng.uniform(-0.8, 1.4)
        self._cycles = 110 + self.pack_id * 17
        self._injected_alarms: List[AlarmItem] = []

    def connect(self) -> None:
        pass

    def disconnect(self) -> None:
        pass

    def poll(self, fallback_voltage: float = 52.8, fallback_amps: float = 0.0, fallback_soc: float = 74.0) -> BMSTelemetry:
        pack_v = fallback_voltage if fallback_voltage > 10 else 52.8
        avg_cell = pack_v / max(1, self.cell_count)
        cells = [
            round(avg_cell + self._cell_offsets[i] + random.uniform(-0.001, 0.001), 4)
            for i in range(self.cell_count)
        ]
        delta_mv = (max(cells) - min(cells)) * 1000.0 if cells else 0.0
        balancing = delta_mv > 10.0 and pack_v > 53.5
        pack_soc = max(0.0, min(100.0, fallback_soc + self._soc_offset))

        return BMSTelemetry(
            connected=True,
            driver=self.driver_name,
            name=f"{self.pack_name} ({self.cell_count}S Sim)",
            pack_voltage=round(sum(cells), 2),
            pack_current=round(fallback_amps, 2),
            soc=round(pack_soc, 1),
            soh=round(max(92.0, 100.0 - self.pack_id * 0.4), 1),
            remaining_ah=round(self.capacity_ah * (pack_soc / 100.0), 1),
            capacity_ah=self.capacity_ah,
            cycles=self._cycles,
            cell_voltages=cells,
            temperatures_c=[
                round(23.2 + self._temp_offset, 1),
                round(23.8 + self._temp_offset, 1),
                round(23.5 + self._temp_offset, 1),
                round(22.9 + self._temp_offset, 1),
            ],
            mos_temp_c=round(28.0 + self._temp_offset + abs(fallback_amps) * 0.08, 1),
            charge_mos_on=True,
            discharge_mos_on=True,
            balancing=balancing,
            alarms=list(self._injected_alarms),
        )
