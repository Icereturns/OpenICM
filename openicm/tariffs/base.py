from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple


@dataclass
class HalfHourRate:
    valid_from: str  # ISO-8601 UTC string e.g. 2026-12-25T16:00:00Z
    valid_to: str
    unit_rate_pence: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def normalize_iso_utc(raw: str) -> str:
    """Normalize ISO-8601 timestamps to YYYY-MM-DDTHH:MM:SSZ."""
    s = str(raw).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class TariffProvider(ABC):
    provider_name: str = "base"

    @abstractmethod
    async def fetch_rates(self) -> Tuple[str, List[HalfHourRate]]:
        """Fetch upcoming/current rates. Returns (tariff_label, list of HalfHourRate)."""
        pass
