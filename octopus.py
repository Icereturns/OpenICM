from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

import httpx

from openicm.tariffs.base import HalfHourRate, TariffProvider, normalize_iso_utc

OCTOPUS_API_BASE = "https://api.octopus.energy/v1"


def extract_product_from_tariff(tariff_code: str) -> str:
    """
    Extract Octopus product code from a full tariff code.
    Example: 'E-1R-AGILE-24-10-01-C' -> 'AGILE-24-10-01'
    """
    m = re.match(r"^[A-Z]-\d[A-Z]-(.+)-[A-Z]$", tariff_code.strip().upper())
    if m:
        return m.group(1)
    return tariff_code.strip().upper()


class OctopusTariffProvider(TariffProvider):
    provider_name = "octopus"

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg

    async def _discover_account_tariff(self, client: httpx.AsyncClient, account_number: str, api_key: str) -> Tuple[str, str]:
        url = f"{OCTOPUS_API_BASE}/accounts/{account_number.strip()}/"
        resp = await client.get(url, auth=(api_key.strip(), ""))
        resp.raise_for_status()
        data = resp.json()

        now = datetime.now(timezone.utc)
        best_tariff = ""
        for prop in data.get("properties", []):
            for mp in prop.get("electricity_meter_points", []):
                if mp.get("is_export"):
                    continue
                for ag in mp.get("agreements", []):
                    vf = ag.get("valid_from")
                    vt = ag.get("valid_to")
                    t_code = ag.get("tariff_code", "")
                    if not t_code:
                        continue
                    valid_to_ok = True
                    if vt:
                        vt_dt = datetime.fromisoformat(vt.replace("Z", "+00:00"))
                        valid_to_ok = vt_dt > now
                    if valid_to_ok:
                        best_tariff = t_code
                        break
                if best_tariff:
                    break
            if best_tariff:
                break

        if not best_tariff:
            raise ValueError("No active electricity import tariff found on Octopus account")
        product_code = extract_product_from_tariff(best_tariff)
        return product_code, best_tariff

    async def fetch_rates(self) -> Tuple[str, List[HalfHourRate]]:
        mode = self.cfg.get("mode", "public")
        product_code = str(self.cfg.get("product_code", "")).strip()
        tariff_code = str(self.cfg.get("tariff_code", "")).strip()
        account_number = str(self.cfg.get("account_number", "")).strip()
        api_key = str(self.cfg.get("api_key", "")).strip()

        async with httpx.AsyncClient(timeout=15.0) as client:
            if mode == "account":
                if not account_number or not api_key:
                    raise ValueError("Octopus account mode requires both Account Number and API Key")
                product_code, tariff_code = await self._discover_account_tariff(client, account_number, api_key)
            else:
                if not tariff_code:
                    raise ValueError("Octopus public mode requires a Tariff Code (e.g. E-1R-AGILE-24-10-01-C)")
                if not product_code:
                    product_code = extract_product_from_tariff(tariff_code)

            now = datetime.now(timezone.utc)
            period_from = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            period_to = (now + timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")

            url = (
                f"{OCTOPUS_API_BASE}/products/{product_code}/electricity-tariffs/"
                f"{tariff_code}/standard-unit-rates/"
            )
            resp = await client.get(
                url,
                params={"period_from": period_from, "period_to": period_to, "page_size": 150},
            )
            resp.raise_for_status()
            payload = resp.json()

        rates: List[HalfHourRate] = []
        for item in payload.get("results", []):
            vf = item.get("valid_from")
            vt = item.get("valid_to")
            val = item.get("value_inc_vat")
            if vf is None or val is None:
                continue
            vf_iso = normalize_iso_utc(vf)
            if vt:
                vt_iso = normalize_iso_utc(vt)
            else:
                dt_from = datetime.fromisoformat(vf_iso.replace("Z", "+00:00"))
                vt_iso = (dt_from + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            rates.append(
                HalfHourRate(
                    valid_from=vf_iso,
                    valid_to=vt_iso,
                    unit_rate_pence=round(float(val), 4),
                )
            )
        rates.sort(key=lambda r: r.valid_from)
        return tariff_code, rates
