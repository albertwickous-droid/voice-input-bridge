from __future__ import annotations

import asyncio
import contextlib
import queue
import re
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any


class CaptureUnavailable(RuntimeError):
    """Raised when host audio capture is missing or cannot be configured."""


@dataclass(frozen=True, slots=True)
class CaptureDevice:
    index: int
    name: str
    max_input_channels: int
    default_sample_rate: float


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _load_sounddevice(module: Any | None) -> Any:
    if module is not None:
        return module
    try:
        import sounddevice
    except ImportError as exc:
        raise CaptureUnavailable(
            "install the bluetooth extra: pip install 'voice-input-bridge[bluetooth]'"
        ) from exc
    return sounddevice


def list_input_devices(module: Any | None = None) -> list[CaptureDevice]:
    sounddevice = _load_sounddevice(module)
    try:
        devices = sounddevice.query_devices()
    except Exception as exc:
        raise CaptureUnavailable(f"could not query audio devices: {exc}") from exc
    result: list[CaptureDevice] = []
    for index, info in enumerate(devices):
        channels = int(info.get("max_input_channels", 0) or 0)
        if channels <= 0:
            continue
        result.append(
            CaptureDevice(
                index=index,
                name=str(info.get("name", f"device-{index}")),
                max_input_channels=channels,
                default_sample_rate=float(info.get("default_samplerate", 48_000) or 48_000),
            )
        )
    return result


def resolve_input_device(hint: str, module: Any | None = None) -> CaptureDevice | None:
    if not hint.strip():
        return None
    devices = list_input_devices(module)
    normalized = _normalize(hint)
    exact = [device for device in devices if _normalize(device.name) == normalized]
    if exact:
        return exact[0]
    matches = [device for device in devices if normalized in _normalize(device.name)]
    if not matches:
        raise CaptureUnavailable(f"no input device matches: {hint}")
    if len(matches) > 1:
        names = ", ".join(device.name for device in matches[:5])
        raise CaptureUnavailable(f"multiple input devices match '{hint}': {names}")
    return matches[0]


def _pump_input(
    sounddevice: Any,
    device_index: int | None,
    sample_rate: int,
    channels: int,
    blocksize: int,
    stop: threading.Event,
    outgoing: queue.Queue[bytes | None],
) -> None:
    errors: list[BaseException] = []

    def callback(indata: Any, frames: int, time_info: Any, status: Any) -> None:
        del frames, time_info
        if status and not errors:
            errors.append(RuntimeError(str(status)))
        if errors:
            return
        with contextlib.suppress(queue.Full):
            outgoing.put_nowait(bytes(indata))

    try:
        with sounddevice.RawInputStream(
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
            device=device_index,
            blocksize=blocksize,
            callback=callback,
        ):
            while not stop.is_set():
                if errors:
                    raise errors[0]
                time.sleep(0.05)
    finally:
        with contextlib.suppress(queue.Full):
            outgoing.put_nowait(None)


async def iter_device_pcm(
    *,
    device_index: int | None,
    sample_rate: int = 16_000,
    channels: int = 1,
    blocksize: int = 640,
    module: Any | None = None,
    stop_event: threading.Event | None = None,
) -> AsyncIterator[bytes]:
    sounddevice = _load_sounddevice(module)
    if sample_rate <= 0 or channels <= 0 or blocksize <= 0:
        raise CaptureUnavailable("sample rate, channels, and blocksize must be positive")
    outgoing: queue.Queue[bytes | None] = queue.Queue(maxsize=64)
    stop = stop_event or threading.Event()
    pump = asyncio.create_task(
        asyncio.to_thread(
            _pump_input,
            sounddevice,
            device_index,
            sample_rate,
            channels,
            blocksize,
            stop,
            outgoing,
        ),
        name="voicebridge-audio-capture",
    )
    try:
        while True:
            try:
                chunk = await asyncio.to_thread(outgoing.get, True, 0.1)
            except queue.Empty:
                if pump.done():
                    pump.result()
                    break
                continue
            if chunk is None:
                break
            yield chunk
    finally:
        stop.set()
        if not pump.done():
            pump.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pump
