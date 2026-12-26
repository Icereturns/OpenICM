from __future__ import annotations

import json
import logging
from typing import Any, Dict

import httpx

from openicm.drivers.base import SystemTelemetry

logger = logging.getLogger("openicm.emoncms")


async def post_to_emoncms(cfg: Dict[str, Any], tel: SystemTelemetry) -> bool:
    if not cfg.get("enabled"):
        return False
    base_url = str(cfg.get("url") or "").strip().rstrip("/")
    api_key = str(cfg.get("api_key") or "").strip()
    node = str(cfg.get("node") or "OpenICM").strip()
    if not base_url or not api_key:
        return False

    payload = {
        "GridWatts": round(tel.total_grid_w, 1),
        "LoadWatts": round(tel.total_load_w, 1),
        "PVWatts": round(tel.total_pv_w, 1),
        "BatteryWatts": round(tel.total_battery_w, 1),
        "BatteryVolts": round(tel.battery_voltage, 2),
        "BatteryAmps": round(tel.battery_amps, 2),
        "BatterySOC": round(tel.battery_soc, 1),
        "GridVolts": round(tel.grid_voltage, 1),
        "InverterTemp": round(tel.max_temp_c, 1),
    }
    url = f"{base_url}/input/post.json"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                url,
                params={"node": node, "fulljson": json.dumps(payload), "apikey": api_key},
            )
            return resp.status_code == 200
    except Exception as exc:
        logger.debug("EmonCMS post failed: %s", exc)
        return False
