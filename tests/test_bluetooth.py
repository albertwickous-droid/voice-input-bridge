from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.helpers import make_config
from voicebridge.capture import (
    CaptureUnavailable,
    iter_device_pcm,
    list_input_devices,
    resolve_input_device,
)
from voicebridge.config import load_config
from voicebridge.connection import ConnectionRejected
from voicebridge.protocol import encode_audio_frame, encode_control
from voicebridge.runtime import BridgeRuntime
from voicebridge.service import VoiceBridgeService
from voicebridge.transports import BluetoothTransport


def test_bluetooth_config_is_loaded(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[server]
http_port = 28765
ws_port = 28766
tcp_port = 28767

[transports.websocket]
enabled = false

[transports.tcp]
enabled = false

[transports.bluetooth]
enabled = true
port = "/dev/rfcomm0"
baudrate = 9600
device_name = "Speaker"
device_address = "AA:BB:CC:DD:EE:FF"

[asr]
provider = "mock"

[input]
backend = "null"
""",
        encoding="utf-8",
    )
    config = load_config(path)
    bluetooth = config.transports.bluetooth
    assert bluetooth.enabled
    assert bluetooth.port == "/dev/rfcomm0"
    assert bluetooth.baudrate == 9600
    assert bluetooth.device_name == "Speaker"
    assert bluetooth.device_address == "AA:BB:CC:DD:EE:FF"


def test_bluetooth_auto_port_prefers_bluetooth_device() -> None:
    config = make_config(bluetooth=True, bluetooth_name="Speaker")
    transport = BluetoothTransport(config, VoiceBridgeService(config))
    transport._list_ports = SimpleNamespace(
        comports=lambda: [
            SimpleNamespace(
                device="COM3", description="USB Serial", hwid="USB\\VID_303A", vid=0x303A
            ),
            SimpleNamespace(device="COM7", description="Speaker SPP", hwid="Bluetooth", vid=None),
        ]
    )
    assert transport._resolve_port() == "COM7"


def test_bluetooth_explicit_port_wins() -> None:
    config = make_config(bluetooth=True, bluetooth_port="COM9")
    transport = BluetoothTransport(config, VoiceBridgeService(config))
    assert transport._resolve_port() == "COM9"


class FakeBluetoothSerial:
    def __init__(self, inbound: list[bytes]) -> None:
        self.inbound = list(inbound)
        self.writes: list[bytes] = []
        self.session_done = threading.Event()
        self.closed = False

    def read(self, _size: int) -> bytes:
        if self.inbound:
            return self.inbound.pop(0)
        if self.session_done.wait(timeout=5):
            raise ConnectionRejected("session finished")
        raise TimeoutError("session did not finish")

    def write(self, data: bytes) -> None:
        self.writes.append(data)
        if b'"type":"session_end"' in data:
            self.session_done.set()

    def flush(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_bluetooth_transport_handles_a_full_session() -> None:
    config = make_config(bluetooth=True, bluetooth_port="fake-bt")
    runtime = BridgeRuntime(config)
    transport = runtime.bluetooth
    inbound = [
        encode_control({"type": "hello"})
        + encode_control({"type": "start", "sampleRate": 16000})
        + b"".join(encode_audio_frame(b"\x00\x00" * 400, sequence=i) for i in range(8))
        + encode_control({"type": "stop"})
    ]
    fake = FakeBluetoothSerial(inbound)
    await transport._run_connection(fake)
    joined = b"".join(fake.writes)
    assert b'"type":"hello_ack"' in joined
    assert b'"type":"listening"' in joined
    assert b'"type":"final"' in joined
    assert b'"type":"session_end"' in joined
    await runtime.close()


class FakeSoundDevice:
    def query_devices(self) -> list[dict[str, Any]]:
        return [
            {"name": "Built-in Mic", "max_input_channels": 2, "default_samplerate": 48_000},
            {"name": "Desktop Speaker", "max_input_channels": 0, "default_samplerate": 48_000},
            {
                "name": "AirPods Pro Bluetooth",
                "max_input_channels": 1,
                "default_samplerate": 16_000,
            },
        ]

    class RawInputStream:
        def __init__(self, **kwargs: Any) -> None:
            self.callback = kwargs["callback"]
            self.kwargs = kwargs
            self.thread: threading.Thread | None = None

        def __enter__(self) -> FakeSoundDevice.RawInputStream:
            self.thread = threading.Thread(target=self._emit, daemon=True)
            self.thread.start()
            return self

        def _emit(self) -> None:
            for payload in (b"\x01\x02" * 320, b"\x03\x04" * 320):
                self.callback(payload, 320, None, None)
                time.sleep(0.01)

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            if self.thread is not None:
                self.thread.join(timeout=2)


def test_bluetooth_microphone_device_resolution() -> None:
    fake = FakeSoundDevice()
    devices = list_input_devices(fake)
    assert [device.index for device in devices] == [0, 2]
    selected = resolve_input_device("AirPods", fake)
    assert selected is not None and selected.index == 2
    with pytest.raises(CaptureUnavailable, match="no input device matches"):
        resolve_input_device("missing", fake)


@pytest.mark.asyncio
async def test_bluetooth_microphone_streams_pcm() -> None:
    stop = threading.Event()
    received: list[bytes] = []
    async for chunk in iter_device_pcm(
        device_index=2,
        sample_rate=16_000,
        channels=1,
        blocksize=320,
        module=FakeSoundDevice(),
        stop_event=stop,
    ):
        received.append(chunk)
        if len(received) == 2:
            stop.set()
    assert received == [b"\x01\x02" * 320, b"\x03\x04" * 320]
