import asyncio
from dataclasses import replace
from types import SimpleNamespace
import time
import unittest

from pixelpulse.config import Config
from pixelpulse.protocol import OscSender
from pixelpulse.service import HeartService
from test_protocol import Recorder


DEVICE = SimpleNamespace(name="Test Sensor", address="AA:00:00:00:00:01")


class Scanner:
    addresses = []

    @classmethod
    async def find_device_by_address(cls, address, **kwargs):
        cls.addresses.append(address)
        return DEVICE

    @classmethod
    async def find_device_by_filter(cls, callback, **kwargs):
        advertisement = SimpleNamespace(local_name=DEVICE.name)
        return DEVICE if callback(DEVICE, advertisement) else None


class Client:
    instances = []
    exit_delay = 0

    def __init__(self, device, disconnected_callback=None, **kwargs):
        self.device = device
        self.disconnected_callback = disconnected_callback
        self.is_connected = False
        self.closed = False
        self.notify_callback = None
        self.__class__.instances.append(self)

    async def __aenter__(self):
        self.is_connected = True
        return self

    async def __aexit__(self, *args):
        await asyncio.sleep(self.exit_delay)
        self.closed = True
        self.is_connected = False

    async def start_notify(self, uuid, callback):
        self.notify_callback = callback
        callback(uuid, bytearray([0, 75]))

    def drop(self):
        self.is_connected = False
        if self.disconnected_callback:
            self.disconnected_callback(self)


def eventually(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class ServiceTests(unittest.TestCase):
    def setUp(self):
        Client.instances = []
        Client.exit_delay = 0
        Scanner.addresses = []
        self.recorders = []
        def sender_factory(config):
            recorder = Recorder()
            self.recorders.append(recorder)
            return OscSender(config, recorder)
        self.service = HeartService(Config(device_name="Test Sensor", device_address=DEVICE.address,
            publish_interval=0.1, stale_timeout=2), scanner=Scanner, client_factory=Client,
            sender_factory=sender_factory)

    def tearDown(self):
        self.assertTrue(self.service.close())

    def connect(self):
        self.service.start_monitoring().result(2)
        self.assertTrue(eventually(lambda: self.service.snapshot().bpm == 75))

    def test_connect_uses_selected_address_and_ble_device_object(self):
        self.connect()
        self.assertEqual(Scanner.addresses, [DEVICE.address])
        self.assertIs(Client.instances[0].device, DEVICE)
        self.assertEqual(self.service.snapshot().status, "正在接收心率")

    def test_pause_restart_and_shutdown_disconnect_without_leaking_loop(self):
        for _ in range(3):
            self.connect()
            self.service.pause_monitoring().result(2)
            self.assertTrue(Client.instances[-1].closed)
            self.assertFalse(self.service.snapshot().monitoring)
        self.assertEqual(len(Client.instances), 3)
        self.assertTrue(self.service.close())
        self.assertTrue(self.service.loop.is_closed())
        self.assertFalse(self.service._thread.is_alive())

    def test_pause_clears_live_input_before_slow_disconnect_finishes(self):
        Client.exit_delay = 0.35
        self.connect()
        future = self.service.pause_monitoring()
        self.assertTrue(eventually(lambda: not self.service.snapshot().monitoring, timeout=0.2))
        self.assertFalse(future.done())
        self.assertEqual(self.recorders[0].messages[-2][1], 0)
        future.result(2)

    def test_rapid_pause_start_is_serialized_and_does_not_overlap_clients(self):
        Client.exit_delay = 0.25
        self.connect()
        pause = self.service.pause_monitoring()
        start = self.service.start_monitoring()
        pause.result(2)
        start.result(2)
        self.assertTrue(eventually(lambda: len(Client.instances) == 2))
        self.assertTrue(Client.instances[0].closed)

    def test_reconfigure_replaces_osc_target_and_disconnects_previous_session(self):
        self.connect()
        new = replace(self.service.config, osc_port=9004)
        self.service.configure(new, connect=False).result(2)
        self.assertEqual(self.service.config.osc_port, 9004)
        self.assertTrue(Client.instances[0].closed)
        self.assertEqual(len(self.recorders), 2)

    def test_reset_disconnects_and_releases_sender_without_creating_default_target(self):
        self.connect()
        self.service.configure(Config(), connect=False).result(2)
        self.assertEqual(self.service.config, Config())
        self.assertTrue(Client.instances[0].closed)
        self.assertFalse(self.service.snapshot().monitoring)
        self.assertFalse(self.service.snapshot().connected)
        self.assertEqual(self.service.snapshot().bpm, 0)
        self.assertEqual(self.service.snapshot().device_name, "")
        self.assertIsNone(self.service._sender)
        self.assertEqual(len(self.recorders), 1)
        self.assertEqual(self.recorders[0].messages[-2][1], 0)

    def test_pause_cancels_an_in_progress_scan_immediately(self):
        async def long_scan(*args, **kwargs):
            await asyncio.sleep(20)
        self.service._scanner = SimpleNamespace(find_device_by_address=long_scan)
        self.service.start_monitoring().result(2)
        started = time.monotonic()
        self.service.pause_monitoring().result(1)
        self.assertLess(time.monotonic() - started, 0.5)

    def test_preview_never_creates_sender_or_calls_bluetooth(self):
        self.service.close()
        self.service = HeartService(Config(), preview=True)
        self.service.start_monitoring().result(2)
        self.assertIsNone(self.service._sender)
        self.assertEqual(self.service.snapshot().bpm, 72)

    def test_first_setup_does_not_send_to_a_default_osc_target(self):
        self.service.close()
        def forbidden_sender(_config):
            raise AssertionError("Unconfigured startup must not create an OSC sender")
        self.service = HeartService(Config(), scanner=Scanner, client_factory=Client,
                                   sender_factory=forbidden_sender)
        self.assertIsNone(self.service._sender)

    def test_default_fallback_timeout_is_30_seconds(self):
        self.assertEqual(self.service.fallback_timeout, 30.0)

    def test_disconnect_keeps_last_bpm_during_fallback_then_sends_zero(self):
        self.service.close()
        recorders = []
        def sender_factory(config):
            recorder = Recorder()
            recorders.append(recorder)
            return OscSender(config, recorder)
        async def missing_device(*args, **kwargs):
            return None
        scanner = SimpleNamespace(find_device_by_address=lambda *a, **kw: asyncio.sleep(0, result=DEVICE))
        self.service = HeartService(
            Config(device_name="Test Sensor", device_address=DEVICE.address,
                   publish_interval=0.1, stale_timeout=2, reconnect_delay=1.0),
            scanner=scanner, client_factory=Client, sender_factory=sender_factory,
            fallback_timeout=0.45,
        )
        self.service.start_monitoring().result(2)
        self.assertTrue(eventually(lambda: self.service.snapshot().bpm == 75 and self.service.snapshot().osc_sending))
        sent_before = len(recorders[0].messages)
        scanner.find_device_by_address = missing_device
        Client.instances[0].drop()
        self.assertTrue(eventually(lambda: not self.service.snapshot().connected))
        # During fallback window, OSC continues holding 75 and does not send 0 yet.
        time.sleep(0.18)
        self.assertTrue(self.service.snapshot().osc_sending)
        live_values = [v for addr, v in recorders[0].messages[sent_before:] if addr.endswith("/Live")]
        self.assertTrue(all(v == 75 for v in live_values))
        # After fallback expires, it proceeds with the normal disconnect flow (Live=0).
        self.assertTrue(eventually(lambda: not self.service.snapshot().osc_sending, timeout=2))
        self.assertEqual(recorders[0].messages[-2][1], 0)
        self.assertEqual(self.service.snapshot().last_valid_bpm, 0)

    def test_contact_loss_and_stale_signal_recover_within_fallback_without_zeroing(self):
        self.service.close()
        recorders = []
        def sender_factory(config):
            recorder = Recorder()
            recorders.append(recorder)
            return OscSender(config, recorder)
        self.service = HeartService(
            Config(device_name="Test Sensor", device_address=DEVICE.address,
                   publish_interval=0.1, stale_timeout=2, reconnect_delay=1.0),
            scanner=Scanner, client_factory=Client, sender_factory=sender_factory,
            fallback_timeout=0.6,
        )
        self.service.start_monitoring().result(2)
        self.assertTrue(eventually(lambda: self.service.snapshot().bpm == 75 and self.service.snapshot().osc_sending))
        sent_before = len(recorders[0].messages)
        # Simulate unstable watch reporting contact lost briefly
        Client.instances[0].notify_callback(None, bytearray([0x04, 60]))
        time.sleep(0.25)
        self.assertTrue(self.service.snapshot().osc_sending)
        live_values = [v for addr, v in recorders[0].messages[sent_before:] if addr.endswith("/Live")]
        self.assertTrue(all(v == 75 for v in live_values))
        # Watch recovers with a new valid sample before fallback expires
        Client.instances[0].notify_callback(None, bytearray([0x06, 92]))
        self.assertTrue(eventually(lambda: any(
            addr.endswith("/Live") and v == 92 for addr, v in recorders[0].messages[sent_before:])))
        live_values = [v for addr, v in recorders[0].messages[sent_before:] if addr.endswith("/Live")]
        self.assertNotIn(0, live_values)

    def test_pause_ignores_fallback_and_clears_immediately(self):
        self.connect()
        Client.instances[0].drop()
        self.assertTrue(eventually(lambda: not self.service.snapshot().connected))
        self.service.pause_monitoring().result(2)
        self.assertEqual(self.recorders[0].messages[-2][1], 0)
        self.assertEqual(self.service.snapshot().last_valid_bpm, 0)
