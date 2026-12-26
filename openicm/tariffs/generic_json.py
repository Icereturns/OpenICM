from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Tuple

import httpx

from openicm.tariffs.base import HalfHourRate, TariffProvider, normalize_iso_utc

GENERIC_PRESETS: Dict[str, Dict[str, Any]] = {
    "amber_au": {
        "label": "Amber Electric (Australia)",
        "url": "https://api.amber.com.au/v1/sites/{SITE_ID}/prices/current?next=48&resolution=30",
        "method": "GET",
        "auth_type": "bearer",
        "auth_header_name": "Authorization",
        "items_path": "",
        "start_field": "startTime",
        "end_field": "endTime",
        "price_field": "perKwh",
        "price_multiplier": 1.0,
    },
    "octopus_public": {
        "label": "Octopus Energy Public REST (UK)",
        "url": "https://api.octopus.energy/v1/products/AGILE-24-10-01/electricity-tariffs/E-1R-AGILE-24-10-01-C/standard-unit-rates/",
        "method": "GET",
        "auth_type": "none",
        "auth_header_name": "",
        "items_path": "results",
        "start_field": "valid_from",
        "end_field": "valid_to",
        "price_field": "value_inc_vat",
        "price_multiplier": 1.0,
    },
    "custom": {
        "label": "Custom REST JSON Endpoint (Worldwide)",
        "url": "",
        "method": "GET",
        "auth_type": "bearer",
        "auth_header_name": "X-API-Key",
        "items_path": "results",
        "start_field": "valid_from",
        "end_field": "valid_to",
        "price_field": "price",
        "price_multiplier": 1.0,
    },
}


def _extract_path(obj: Any, dot_path: str) -> Any:
    if not dot_path:
        return obj
    cur = obj
    for part in dot_path.split("."):
        part = part.strip()
        if not part:
            continue
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if 0 <= idx < len(cur) else None
        else:
            return None
        if cur is None:
            return None
    return cur


class GenericJSONTariffProvider(TariffProvider):
    """Open worldwide HTTP/JSON tariff provider with configurable auth and field mapping."""

    provider_name = "generic_json"

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg

    def parse_payload(self, data: Any) -> List[HalfHourRate]:
        items_path = str(self.cfg.get("items_path", "")).strip()
        start_field = str(self.cfg.get("start_field", "valid_from")).strip()
        end_field = str(self.cfg.get("end_field", "valid_to")).strip()
        price_field = str(self.cfg.get("price_field", "price")).strip()
        multiplier = float(self.cfg.get("price_multiplier", 1.0) or 1.0)

        items = _extract_path(data, items_path)
        if not isinstance(items, list):
            raise ValueError(f"Expected a JSON list at path '{items_path or '<root>'}', got {type(items).__name__}")

        rates: List[HalfHourRate] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_start = _extract_path(item, start_field)
            raw_end = _extract_path(item, end_field) if end_field else None
            raw_price = _extract_path(item, price_field)
            if raw_start is None or raw_price is None:
                continue
            vf_iso = normalize_iso_utc(str(raw_start))
            if raw_end:
                vt_iso = normalize_iso_utc(str(raw_end))
            else:
                dt_from = datetime.fromisoformat(vf_iso.replace("Z", "+00:00"))
                vt_iso = (dt_from + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            rates.append(
                HalfHourRate(
                    valid_from=vf_iso,
                    valid_to=vt_iso,
                    unit_rate_pence=round(float(raw_price) * multiplier, 4),
                )
            )
        rates.sort(key=lambda r: r.valid_from)
        return rates

    async def fetch_rates(self) -> Tuple[str, List[HalfHourRate]]:
        url = str(self.cfg.get("url", "")).strip()
        if not url:
            raise ValueError("Generic JSON provider requires an endpoint URL")

        method = str(self.cfg.get("method", "GET")).upper()
        auth_type = str(self.cfg.get("auth_type", "none")).lower()
        api_key = str(self.cfg.get("api_key", "")).strip()
        auth_header = str(self.cfg.get("auth_header_name", "X-API-Key")).strip() or "X-API-Key"

        headers: Dict[str, str] = {"Accept": "application/json"}
        auth = None
        if auth_type == "bearer" and api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        elif auth_type == "header" and api_key:
            headers[auth_header] = api_key
        elif auth_type == "basic" and api_key:
            if ":" in api_key:
                u, p = api_key.split(":", 1)
                auth = (u, p)
            else:
                auth = (api_key, "")

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.request(method, url, headers=headers, auth=auth)
            resp.raise_for_status()
            data = resp.json()

        rates = self.parse_payload(data)
        label = str(self.cfg.get("preset") or "custom-api")
        return label, rates
