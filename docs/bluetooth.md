# Bluetooth input

Voice Input Bridge 0.2 supports two Bluetooth input paths. They solve different problems:

| Path | Use it when | Built in | Dependency |
| --- | --- | --- | --- |
| Bluetooth Classic SPP/RFCOMM bridge | A paired module exposes a Bluetooth serial port and sends `AUD1` PCM frames | Yes, as a transport | `pyserial` |
| Host Bluetooth microphone capture | A Bluetooth microphone or headset is paired with the computer running the bridge | Yes, as a capture client | `sounddevice` |

**Not supported:** direct BLE Audio / LE Audio streams. BLE devices that only expose a proprietary audio service must be handled by a device-side or separate capture client that outputs PCM.

## Install

```powershell
python -m pip install "voice-input-bridge[bluetooth]"
```

This installs both `pyserial` and `sounddevice`. The bridge still works without them if you only use WebSocket or TCP.

## Path 1: Bluetooth SPP/RFCOMM transport

Pair the device with the operating system first. Windows exposes it as a COM port; Linux commonly uses `/dev/rfcomm0` after binding; macOS exposure depends on the adapter and driver.

Enable the transport in `config.toml`:

```toml
[transports.bluetooth]
enabled = true
port = "COM7"          # or /dev/rfcomm0
baudrate = 115200
# Optional filters used only when port = "auto"
device_name = ""
device_address = ""
```

Then start the bridge:

```powershell
voicebridge doctor --config config.toml
voicebridge serve --config config.toml
```

The device side uses exactly the same protocol as TCP and USB serial: newline-delimited JSON control messages and binary `AUD1` PCM frames. It must send `hello`, then `start`, then audio frames, then `stop`.

If `port = "auto"`, the bridge selects a serial port whose description contains `Bluetooth`, `RFCOMM`, `SPP`, or the configured `device_name`. `device_address` is normalized and compared against the port description/hardware ID when available. If selection is ambiguous, set `port` explicitly.

`doctor` reports whether `pyserial` is installed and whether an explicit port or device filter is configured. It does not pair devices or create RFCOMM bindings.

## Path 2: host Bluetooth microphone capture

This path reads a system audio input device and streams PCM to the bridge over WebSocket or TCP. The bridge itself still receives bytes over an existing transport; the capture client is what selects the Bluetooth microphone.

List input devices:

```powershell
voicebridge capture --list-devices
```

Capture from a specific device for five seconds:

```powershell
voicebridge capture `
  --device "AirPods" `
  --target ws://127.0.0.1:18766/v1/audio `
  --seconds 5
```

Omit `--device` to use the operating system default input. Omit `--seconds` to stream until `Ctrl+C`. Use `tcp://127.0.0.1:18767` for the TCP transport.

The default capture format is 16 kHz, mono, S16LE, with 640-sample blocks (20 ms). Change it only when the device or ASR provider requires another format:

```powershell
voicebridge capture --device "Headset" --sample-rate 16000 --channels 1 --blocksize 640
```

## Privacy and reliability

- Audio is sent only to the configured bridge target and then to the selected ASR provider.
- Do not put tokens, API keys, or Wi-Fi passwords in command history or committed config files. Use environment variables.
- Bluetooth audio quality varies by adapter, codec, and OS routing. If recognition is noisy, test with the system default microphone first, then select the Bluetooth device explicitly.
- The SPP transport is for PCM-capable firmware, not for a system Bluetooth microphone exposed as an audio endpoint.
- BLE bandwidth and codec limitations make raw PCM over BLE unsuitable for most dictation use cases. Prefer Wi-Fi, wired serial, or classic SPP.
