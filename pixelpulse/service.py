"""One owned asyncio thread; no UI calls, bounded events, graceful BLE teardown."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from dataclasses import dataclass, replace
import logging
from queue import Empty, Full, Queue
import threading
import time
from typing import Any

from .config import Config
from .protocol import (
    DEFAULT_FALLBACK_SECONDS, HEART_RATE_MEASUREMENT, HEART_RATE_SERVICE,
    OscSender, decode_measurement, is_fallback_active, is_fresh,
)


@dataclass(frozen=True)
class Snapshot:
    monitoring: bool = False
    connected: bool = False
    status: str = "已暂停"
    bpm: int = 0
    received_at: float = 0.0
    last_valid_bpm: int = 0
    last_valid_at: float = 0.0
    device_name: str = ""
    device_address: str = ""
    contact: bool | None = None
    rr_seconds: tuple[float, ...] = ()
    osc_sending: bool = False
    osc_error: str = ""


class HeartService:
    def __init__(self, config: Config, *, preview: bool = False, scanner=None, client_factory=None,
                 sender_factory=OscSender, fallback_timeout: float = DEFAULT_FALLBACK_SECONDS):
        self.config = config
        self.preview = preview
        self.fallback_timeout = fallback_timeout
        self.events: Queue[tuple[str, Any]] = Queue(maxsize=256)
        self._snapshot = Snapshot(device_name=config.device_name, device_address=config.device_address)
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._thread_main, name="PixelPulse BLE", daemon=True)
        self._scanner = scanner
        self._client_factory = client_factory
        self._sender_factory = sender_factory
        self._sender = None
        self._monitor_task: asyncio.Task | None = None
        self._closed = False
        self._thread.start()
        if not self._ready.wait(5):
            raise RuntimeError("蓝牙服务启动超时")

    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot

    def _update(self, **changes) -> None:
        with self._lock:
            self._snapshot = replace(self._snapshot, **changes)

    def _expire_fallback(self, expected_valid_at: float) -> bool:
        with self._lock:
            if self._snapshot.last_valid_at != expected_valid_at or self._snapshot.last_valid_bpm == 0:
                return False
            self._snapshot = replace(self._snapshot, last_valid_bpm=0, last_valid_at=0.0)
            return True

    def _emit(self, kind: str, payload: Any) -> None:
        if kind == "log":
            logging.getLogger("pixelpulse").info(payload)
        try:
            self.events.put_nowait((kind, payload))
        except Full:
            try:
                self.events.get_nowait()
            except Empty:
                pass
            try:
                self.events.put_nowait((kind, payload))
            except Full:
                pass

    def _status(self, message: str, **changes) -> None:
        changed = self.snapshot().status != message
        self._update(status=message, **changes)
        if changed:
            self._emit("log", message)

    def _thread_main(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._run())
        except Exception:
            logging.getLogger("pixelpulse").exception("BLE service failed")
            self._emit("error", "蓝牙服务出现错误，请重新启动程序。")
        finally:
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            if pending:
                self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            self.loop.run_until_complete(self.loop.shutdown_default_executor())
            self.loop.close()

    async def _run(self) -> None:
        self._shutdown = asyncio.Event()
        self._radio_lock = asyncio.Lock()
        self._control_lock = asyncio.Lock()
        if not self.preview:
            from bleak import BleakClient, BleakScanner
            self._scanner = self._scanner or BleakScanner
            self._client_factory = self._client_factory or BleakClient
            if self.config.device_name.strip() or self.config.device_address.strip():
                self._sender = self._sender_factory(self.config)
        publisher = asyncio.create_task(self._publish(), name="OSC publisher")
        self._ready.set()
        try:
            await self._shutdown.wait()
        finally:
            async with self._control_lock:
                await self._pause()
            publisher.cancel()
            await asyncio.gather(publisher, return_exceptions=True)
            if self._sender:
                try:
                    self._sender.send(0, False, force=True)
                except OSError:
                    pass
                self._sender.close()

    def _submit(self, coroutine) -> Future:
        if self._closed or not self._thread.is_alive():
            coroutine.close()
            future: Future = Future()
            future.set_exception(RuntimeError("服务已关闭"))
            return future
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def start_monitoring(self) -> Future:
        return self._submit(self._control(self._start))

    async def _control(self, operation) -> None:
        async with self._control_lock:
            if not self._closed:
                await operation()

    async def _start(self) -> None:
        if self.preview:
            self._status("模拟预览", monitoring=True, connected=True, bpm=72,
                         device_name="PixelPulse Demo", received_at=time.monotonic())
            return
        self.config.validate()
        if self._monitor_task is None or self._monitor_task.done():
            self._update(monitoring=True)
            self._monitor_task = asyncio.create_task(self._monitor(), name="BLE monitor")

    def pause_monitoring(self) -> Future:
        return self._submit(self._control(self._pause))

    async def _pause(self) -> None:
        task = self._monitor_task
        self._monitor_task = None
        self._update(monitoring=False, connected=False, bpm=0, received_at=0,
                     last_valid_bpm=0, last_valid_at=0.0,
                     osc_sending=False, contact=None, rr_seconds=())
        if self._sender:
            try:
                self._sender.send(0, False, force=True)
            except OSError:
                pass
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._status("已暂停")

    def configure(self, config: Config, *, connect: bool = True) -> Future:
        config.validate(require_device=connect)
        return self._submit(self._control(lambda: self._configure(config, connect)))

    async def _configure(self, config: Config, connect: bool) -> None:
        await self._pause()
        if self._sender:
            self._sender.close()
        self.config = config
        configured = bool(config.device_name.strip() or config.device_address.strip())
        self._sender = None if self.preview or not configured else self._sender_factory(config)
        self._update(device_name=config.device_name, device_address=config.device_address, osc_error="")
        if connect:
            await self._start()
        self._emit("log", "设置已应用")

    async def _discover(self) -> list[dict]:
        if self.preview:
            await asyncio.sleep(0.15)
            return [{"name": "PixelPulse Demo", "address": "DE:MO:00:00:00:01", "rssi": -48,
                     "heart_rate": True}]
        async with self._radio_lock:
            found = await self._scanner.discover(timeout=self.config.scan_timeout, return_adv=True)
        results = []
        for device, advertisement in found.values():
            name = advertisement.local_name or device.name or "未命名设备"
            results.append({"name": name, "address": device.address,
                            "rssi": advertisement.rssi,
                            "heart_rate": HEART_RATE_SERVICE in [s.lower() for s in advertisement.service_uuids]})
        return sorted(results, key=lambda d: (not d["heart_rate"], -d["rssi"], d["name"]))

    def scan_devices(self) -> Future:
        return self._submit(self._scan_for_ui())

    async def _scan_for_ui(self) -> list[dict]:
        try:
            devices = await self._discover()
            self._emit("devices", devices)
            return devices
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._emit("scan_error", f"扫描失败：{exc}")
            return []

    async def _find_device(self):
        config = self.config
        # Resolve the stored address to the actual BLEDevice when possible. This
        # avoids choosing another user's identically named heart-rate sensor.
        async with self._radio_lock:
            if config.device_address:
                return await self._scanner.find_device_by_address(
                    config.device_address, timeout=config.scan_timeout)
            return await self._scanner.find_device_by_filter(
                lambda device, adv: config.device_name.casefold() in
                (adv.local_name or device.name or "").casefold(), timeout=config.scan_timeout)

    async def _monitor(self) -> None:
        while True:
            try:
                self._status("正在寻找设备", connected=False)
                device = await self._find_device()
                if device is None:
                    self._status("等待设备广播 · 将自动重试")
                else:
                    self._status("正在连接设备")
                    disconnected = asyncio.Event()
                    def on_disconnect(_client):
                        try:
                            self.loop.call_soon_threadsafe(disconnected.set)
                        except RuntimeError:
                            pass
                    async with self._client_factory(device, disconnected_callback=on_disconnect, timeout=15) as client:
                        self._update(connected=True, device_name=device.name or self.config.device_name,
                                     device_address=device.address)
                        self._status("已连接 · 等待心率数据")
                        await client.start_notify(HEART_RATE_MEASUREMENT, self._notification)
                        while client.is_connected and not disconnected.is_set():
                            try:
                                await asyncio.wait_for(disconnected.wait(), timeout=0.5)
                            except asyncio.TimeoutError:
                                pass
                    self._status("连接已断开 · 将自动重连", connected=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._status("连接暂不可用 · 将自动重试", connected=False)
                self._emit("log", f"蓝牙：{exc}")
            finally:
                self._update(connected=False, bpm=0, received_at=0, contact=None, rr_seconds=())
            await asyncio.sleep(self.config.reconnect_delay)

    def _notification(self, _sender, data: bytearray) -> None:
        try:
            measurement = decode_measurement(data)
        except ValueError as exc:
            self._emit("log", f"忽略无效数据：{exc}")
            return
        now = time.monotonic()
        changes: dict[str, Any] = {
            "bpm": measurement.bpm,
            "received_at": now,
            "contact": measurement.contact,
            "rr_seconds": measurement.rr_seconds,
        }
        if measurement.contact is not False:
            changes["last_valid_bpm"] = measurement.bpm
            changes["last_valid_at"] = now
        self._update(**changes)
        if measurement.contact is False:
            snap = self.snapshot()
            if is_fallback_active(snap.last_valid_bpm, snap.last_valid_at, now, self.fallback_timeout):
                self._status("设备未贴合 · 保持上次心率")
            else:
                self._status("设备未贴合 · 等待有效心率")
        else:
            self._status("正在接收心率")

    async def _publish(self) -> None:
        while True:
            now = time.monotonic()
            snap = self.snapshot()
            live = snap.monitoring and snap.connected and is_fresh(
                snap.bpm, snap.received_at, now, self.config.stale_timeout, snap.contact)
            fallback = not live and snap.monitoring and is_fallback_active(
                snap.last_valid_bpm, snap.last_valid_at, now, self.fallback_timeout)
            if not live and not fallback and snap.last_valid_bpm > 0:
                self._expire_fallback(snap.last_valid_at)
                snap = self.snapshot()
            active = live or fallback
            effective_bpm = snap.bpm if live else snap.last_valid_bpm if fallback else 0
            if self.preview:
                if snap.monitoring:
                    self._update(received_at=now)
            elif self._sender:
                try:
                    self._sender.send(effective_bpm, active, now=now)
                    self._update(osc_sending=active, osc_error="")
                except OSError as exc:
                    message = f"OSC 发送失败：{exc}"
                    if self.snapshot().osc_error != message:
                        self._emit("log", message)
                    self._update(osc_sending=False, osc_error=message)
            if snap.connected and fallback and snap.contact is not False:
                self._status("心率信号暂停 · 保持上次心率")
            elif snap.connected and snap.received_at and not active and snap.contact is not False:
                self._status("心率数据超时 · 已交给固定心率")
            await asyncio.sleep(self.config.publish_interval)

    def close(self, timeout: float = 8) -> bool:
        if not self._closed:
            self._closed = True
            if self.loop.is_running():
                self.loop.call_soon_threadsafe(self._shutdown.set)
        self._thread.join(timeout)
        return not self._thread.is_alive()
