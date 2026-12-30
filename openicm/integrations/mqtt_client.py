from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, Optional

from openicm.drivers.base import SystemTelemetry

logger = logging.getLogger("openicm.mqtt")

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None  # type: ignore


class MQTTBridge:
    """Optional MQTT publisher (OpenICM + ICM-compatible topics + Home Assistant discovery)."""

    def __init__(self, on_mode_command: Optional[Callable[[str], None]] = None):
        self._client: Any = None
        self._cfg: Dict[str, Any] = {}
        self._connected = False
        self._discovery_sent = False
        self._on_mode_command = on_mode_command

    def configure(self, cfg: Dict[str, Any]) -> None:
        self.stop()
        self._cfg = cfg or {}
        if not self._cfg.get("enabled") or mqtt is None:
            return
        try:
            # paho-mqtt v2 compatibility
            if hasattr(mqtt, "CallbackAPIVersion"):
                client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            else:
                client = mqtt.Client()
            user = str(self._cfg.get("username") or "").strip()
            pwd = str(self._cfg.get("password") or "").strip()
            if user:
                client.username_pw_set(user, pwd)

            base = str(self._cfg.get("base_topic") or "openicm").strip("/")

            def on_connect(cl, userdata, flags, reason_code, properties=None):
                self._connected = True
                self._discovery_sent = False
                cl.subscribe(f"{base}/set_mode")
                if self._cfg.get("icm_compat_topics"):
                    cl.subscribe("Inverter/SetMode")

            def on_disconnect(cl, userdata, *args):
                self._connected = False

            def on_message(cl, userdata, msg):
                payload = msg.payload.decode("utf-8", errors="ignore").strip()
                if self._on_mode_command and payload:
                    self._on_mode_command(payload)

            client.on_connect = on_connect
            client.on_disconnect = on_disconnect
            client.on_message = on_message
            client.connect_async(
                str(self._cfg.get("host") or "127.0.0.1"),
                int(self._cfg.get("port") or 1883),
                keepalive=60,
            )
            client.loop_start()
            self._client = client
        except Exception as exc:
            logger.warning("MQTT bridge init failed: %s", exc)

    def stop(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass
            self._client = None
        self._connected = False

    def _publish_ha_discovery(self, base: str, bms_bank: Optional[Dict[str, Any]] = None) -> None:
        if not self._client or not self._cfg.get("ha_discovery"):
            return
        sensors = [
            ("total_grid_w", "Grid Power", "W", "power", "measurement", f"{base}/state", "{{ value_json.total_grid_w }}"),
            ("total_load_w", "Load Power", "W", "power", "measurement", f"{base}/state", "{{ value_json.total_load_w }}"),
            ("total_pv_w", "Solar PV Power", "W", "power", "measurement", f"{base}/state", "{{ value_json.total_pv_w }}"),
            ("total_battery_w", "Battery Power", "W", "power", "measurement", f"{base}/state", "{{ value_json.total_battery_w }}"),
            ("battery_soc", "Battery SOC", "%", "battery", "measurement", f"{base}/state", "{{ value_json.battery_soc }}"),
            ("battery_voltage", "Battery Voltage", "V", "voltage", "measurement", f"{base}/state", "{{ value_json.battery_voltage }}"),
            ("grid_voltage", "Grid Voltage", "V", "voltage", "measurement", f"{base}/state", "{{ value_json.grid_voltage }}"),
            ("max_temp_c", "Inverter Temperature", "°C", "temperature", "measurement", f"{base}/state", "{{ value_json.max_temp_c }}"),
            # Home Assistant Energy Dashboard (total_increasing daily kWh)
            ("energy_pv_today", "Solar PV Energy Today", "kWh", "energy", "total_increasing", f"{base}/energy", "{{ value_json.pv_kwh }}"),
            ("energy_load_today", "Home Load Energy Today", "kWh", "energy", "total_increasing", f"{base}/energy", "{{ value_json.load_kwh }}"),
            ("energy_grid_today", "Grid Import Energy Today", "kWh", "energy", "total_increasing", f"{base}/energy", "{{ value_json.grid_kwh }}"),
            ("energy_batt_chg_today", "Battery Charged Today", "kWh", "energy", "total_increasing", f"{base}/energy", "{{ value_json.battery_charge_kwh }}"),
            ("energy_batt_dis_today", "Battery Discharged Today", "kWh", "energy", "total_increasing", f"{base}/energy", "{{ value_json.battery_discharge_kwh }}"),
            ("pi_cpu_temp", "Raspberry Pi CPU Temp", "°C", "temperature", "measurement", f"{base}/energy", "{{ value_json.pi_temp_c }}"),
            # BMS Bank Summary Sensors
            ("bms_bank_soc", "BMS Bank SOC", "%", "battery", "measurement", f"{base}/bms", "{{ value_json.weighted_soc }}"),
            ("bms_remaining_ah", "BMS Remaining Capacity", "Ah", None, "measurement", f"{base}/bms", "{{ value_json.total_remaining_ah }}"),
            ("bms_cell_delta_mv", "BMS Worst Cell Spread", "mV", None, "measurement", f"{base}/bms", "{{ value_json.max_cell_delta_mv }}"),
            ("bms_min_cell_v", "BMS Lowest Cell Voltage", "V", "voltage", "measurement", f"{base}/bms", "{{ value_json.worst_min_cell_v }}"),
            ("bms_max_cell_v", "BMS Highest Cell Voltage", "V", "voltage", "measurement", f"{base}/bms", "{{ value_json.worst_max_cell_v }}"),
        ]
        device = {
            "identifiers": ["openicm_controller"],
            "name": "OpenICM Inverter Controller",
            "manufacturer": "OpenICM",
            "model": "OpenICM Solar & BMS Bridge",
        }
        for key, name, unit, dev_cls, st_cls, topic, tpl in sensors:
            cfg_topic = f"homeassistant/sensor/openicm/{key}/config"
            payload: Dict[str, Any] = {
                "name": name,
                "unique_id": f"openicm_{key}",
                "state_topic": topic,
                "unit_of_measurement": unit,
                "state_class": st_cls,
                "value_template": tpl,
                "device": device,
            }
            if dev_cls:
                payload["device_class"] = dev_cls
            self._client.publish(cfg_topic, json.dumps(payload), retain=True)
        self._discovery_sent = True

    def publish_telemetry(
        self,
        tel: SystemTelemetry,
        bms_bank: Optional[Dict[str, Any]] = None,
        today_energy: Optional[Dict[str, Any]] = None,
        pi_temp_c: Optional[float] = None,
    ) -> None:
        if not self._client or not self._connected:
            return
        base = str(self._cfg.get("base_topic") or "openicm").strip("/")
        if not self._discovery_sent:
            self._publish_ha_discovery(base, bms_bank)

        self._client.publish(f"{base}/state", json.dumps(tel.to_dict()))

        if bms_bank is not None:
            self._client.publish(f"{base}/bms", json.dumps(bms_bank))
            for pk in (bms_bank.get("packs") or []):
                pid = pk.get("pack_id", 1)
                self._client.publish(f"{base}/bms/pack_{pid}", json.dumps(pk))

        energy_payload = dict(today_energy or {})
        if pi_temp_c is not None:
            energy_payload["pi_temp_c"] = round(float(pi_temp_c), 1)
        if energy_payload:
            self._client.publish(f"{base}/energy", json.dumps(energy_payload))

        if self._cfg.get("icm_compat_topics"):
            self._client.publish("Inverter/TotalGridWatts", str(round(tel.total_grid_w, 1)))
            self._client.publish("Inverter/TotalLoadWatts", str(round(tel.total_load_w, 1)))
            self._client.publish("Inverter/PvWattsTotal", str(round(tel.total_pv_w, 1)))
            self._client.publish("Inverter/GridVoltage", str(round(tel.grid_voltage, 1)))
            self._client.publish("Inverter/Mode/State", tel.system_mode)
            self._client.publish("Battery/SOC", str(round(tel.battery_soc, 1)))
            self._client.publish("Battery/Voltage", str(round(tel.battery_voltage, 2)))
            self._client.publish("Battery/Amps", str(round(tel.battery_amps, 2)))
            self._client.publish("Battery/Watts", str(round(tel.total_battery_w, 1)))
