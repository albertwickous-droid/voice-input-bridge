from __future__ import annotations

import re
from typing import Any

from voicebridge.transports.serial import SerialTransport

_BLUETOOTH_HINTS = ("bluetooth", "rfcomm", "spp", "serial port", "bt serial")


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


class BluetoothTransport(SerialTransport):
    """Bluetooth Classic SPP/RFCOMM transport backed by optional pyserial.

    The bridge does not capture a system Bluetooth microphone. This transport
    accepts PCM frames from a paired device that exposes a Bluetooth serial
    port, such as an ESP32 module using SPP. Use the capture client for a
    Bluetooth microphone connected to the host operating system.
    """

    name = "bluetooth"
    settings_name = "bluetooth"
    dependency_extra = "serial"

    def _candidate_text(self, candidate: Any) -> str:
        return " ".join(
            part
            for part in (
                str(getattr(candidate, "device", "")),
                str(getattr(candidate, "description", "")),
                str(getattr(candidate, "manufacturer", "")),
                str(getattr(candidate, "hwid", "")),
            )
            if part
        )

    def _score(self, candidate: Any) -> int:
        text = self._candidate_text(candidate)
        lowered = text.lower()
        normalized = _normalize(text)
        settings = self._settings
        score = 0
        address = _normalize(settings.device_address.strip())
        if address and address in normalized:
            score += 100
        name_hint = settings.device_name.strip().lower()
        if name_hint and name_hint in lowered:
            score += 50
        if any(hint in lowered for hint in _BLUETOOTH_HINTS):
            score += 10
        if "rfcomm" in lowered:
            score += 5
        return score

    def _resolve_port(self) -> str:
        configured = self._settings.port.strip()
        if configured.lower() != "auto":
            return configured
        candidates = list(self._list_ports.comports())
        if not candidates:
            raise RuntimeError("no Bluetooth serial ports found; pair the device first")
        ranked = sorted(candidates, key=lambda item: (-self._score(item), str(item.device)))
        best = ranked[0]
        if self._score(best) == 0:
            raise RuntimeError(
                "no likely Bluetooth SPP/RFCOMM port found; set transports.bluetooth.port explicitly"
            )
        return str(best.device)

    def status(self) -> dict[str, Any]:
        result = super().status()
        result["deviceFilterConfigured"] = bool(
            self._settings.device_name.strip() or self._settings.device_address.strip()
        )
        return result
