"""Bluetooth HRS decoding and the typed OSC contract for the avatar."""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct
import time

from .config import Config

HEART_RATE_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb"
HEART_RATE_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
DEFAULT_FALLBACK_SECONDS = 30.0


@dataclass(frozen=True)
class Measurement:
    bpm: int
    contact: bool | None
    rr_seconds: tuple[float, ...]
    energy_expended: int | None = None


def decode_measurement(data: bytes | bytearray) -> Measurement:
    """Decode 8/16-bit HR, optional contact, energy and 1/1024s RR intervals."""
    if len(data) < 2:
        raise ValueError("心率数据包过短")
    flags = data[0]
    cursor = 1
    width = 2 if flags & 1 else 1
    if cursor + width > len(data):
        raise ValueError("16 位心率数据不完整")
    bpm = int.from_bytes(data[cursor:cursor + width], "little")
    cursor += width
    contact = bool(flags & 2) if flags & 4 else None
    energy = None
    if flags & 8:
        if cursor + 2 > len(data):
            raise ValueError("能量字段不完整")
        energy = int.from_bytes(data[cursor:cursor + 2], "little")
        cursor += 2
    rr: list[float] = []
    if flags & 16:
        if cursor == len(data) or (len(data) - cursor) % 2:
            raise ValueError("RR 间期字段不完整")
        while cursor < len(data):
            interval = struct.unpack_from("<H", data, cursor)[0] / 1024.0
            if interval > 0:
                rr.append(interval)
            cursor += 2
    if not 1 <= bpm <= 255:
        raise ValueError(f"心率 {bpm} 超出预制件支持范围 1–255")
    return Measurement(bpm, contact, tuple(rr), energy)


def is_fresh(bpm: int, received: float, now: float, timeout: float, contact: bool | None) -> bool:
    return 1 <= bpm <= 255 and received > 0 and 0 <= now - received < timeout and contact is not False


def is_fallback_active(last_bpm: int, last_received: float, now: float, hold_seconds: float) -> bool:
    return 1 <= last_bpm <= 255 and last_received > 0 and hold_seconds > 0 and 0 <= now - last_received < hold_seconds


class OscSender:
    def __init__(self, config: Config, client=None):
        from pythonosc.udp_client import SimpleUDPClient
        self.config = config
        self.client = client or SimpleUDPClient(config.osc_host, config.osc_port)
        self._alive = False
        self._last_alive = -math.inf
        self._last_packet = -math.inf
        self._last_bpm: int | None = None

    def send(self, bpm: int, active: bool, *, now: float | None = None, force: bool = False) -> bool:
        now = time.monotonic() if now is None else now
        value = int(bpm) if active else 0
        alive_changed = active and now - self._last_alive >= 1.0
        if alive_changed:
            self._alive = not self._alive
            self._last_alive = now
        if not (force or value != self._last_bpm or alive_changed or now - self._last_packet >= 1.0):
            return False
        base = "/avatar/parameters/" + self.config.parameter_prefix
        # Live/Alive are unsynced inputs. The owner animator publishes the final
        # integer BPM; stopping this bridge never overwrites the manual dial.
        self.client.send_message(base + "/Live", value)
        self.client.send_message(base + "/Alive", bool(self._alive))
        self._last_bpm = value
        self._last_packet = now
        return True

    def close(self) -> None:
        socket = getattr(self.client, "_sock", None)
        if socket:
            socket.close()
