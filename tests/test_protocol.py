from dataclasses import replace
import socket
import unittest

from pythonosc.osc_message import OscMessage
from pixelpulse.config import Config
from pixelpulse.protocol import OscSender, decode_measurement, is_fallback_active, is_fresh


class Recorder:
    def __init__(self):
        self.messages = []

    def send_message(self, address, value):
        self.messages.append((address, value))


class MeasurementTests(unittest.TestCase):
    def test_8_bit_measurement(self):
        sample = decode_measurement(bytes([0, 75]))
        self.assertEqual(sample.bpm, 75)
        self.assertIsNone(sample.contact)

    def test_16_bit_measurement_with_rr(self):
        sample = decode_measurement(b"\x11\xc8\x00\x00\x02")
        self.assertEqual(sample.bpm, 200)
        self.assertEqual(sample.rr_seconds, (0.5,))

    def test_contact_energy_and_multiple_rr_intervals(self):
        sample = decode_measurement(b"\x1e\x4b\x05\x00\x00\x04\x00\x02")
        self.assertTrue(sample.contact)
        self.assertEqual(sample.energy_expended, 5)
        self.assertEqual(sample.rr_seconds, (1.0, 0.5))

    def test_contact_lost_is_not_a_valid_live_input(self):
        sample = decode_measurement(b"\x04\x4b")
        self.assertFalse(sample.contact)
        self.assertFalse(is_fresh(75, 100, 101, 6, sample.contact))

    def test_malformed_or_unrepresentable_measurements_are_rejected(self):
        for packet in (b"", b"\x00", b"\x01\xff", b"\x08\x4b\x01", b"\x10\x4b",
                       b"\x10\x4b\x01", b"\x00\x00", b"\x01\x00\x01"):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                decode_measurement(packet)

    def test_sample_expiry_uses_monotonic_age(self):
        self.assertTrue(is_fresh(75, 100, 105.9, 6, None))
        self.assertFalse(is_fresh(75, 100, 106, 6, None))
        self.assertFalse(is_fresh(75, 100, 99, 6, None))

    def test_fallback_hold_window(self):
        self.assertTrue(is_fallback_active(75, 100, 129.9, 30.0))
        self.assertFalse(is_fallback_active(75, 100, 130.0, 30.0))
        self.assertFalse(is_fallback_active(0, 100, 105.0, 30.0))
        self.assertFalse(is_fallback_active(75, 0, 105.0, 30.0))
        self.assertFalse(is_fallback_active(75, 100, 99.0, 30.0))


class OscTests(unittest.TestCase):
    def test_packet_throttle_and_one_second_watchdog_toggle(self):
        client = Recorder()
        sender = OscSender(Config(), client)
        self.assertTrue(sender.send(75, True, now=100))
        self.assertFalse(sender.send(75, True, now=100.5))
        self.assertTrue(sender.send(75, True, now=101.1))
        self.assertEqual(client.messages, [('/avatar/parameters/PixelPulse/Live',75),
            ('/avatar/parameters/PixelPulse/Alive',True), ('/avatar/parameters/PixelPulse/Live',75),
            ('/avatar/parameters/PixelPulse/Alive',False)])

    def test_disconnect_sends_zero_without_overwriting_dial_or_visibility(self):
        client = Recorder()
        sender = OscSender(Config(), client)
        sender.send(75, True, now=100)
        sender.send(75, False, now=100.2)
        self.assertEqual(client.messages[-2][1], 0)
        self.assertTrue(all(address.endswith(("/Live", "/Alive")) for address, _ in client.messages))

    def test_changed_bpm_does_not_wait_for_keepalive(self):
        client = Recorder()
        sender = OscSender(Config(), client)
        sender.send(75, True, now=100)
        self.assertTrue(sender.send(76, True, now=100.1))
        self.assertEqual(client.messages[-2][1], 76)

    def test_migrated_settings_only_send_the_pixelpulse_inputs(self):
        client = Recorder()
        sender = OscSender(Config.from_dict({"device_name":"Sensor", "protocol":"legacy"}), client)
        sender.send(120, True, now=100)
        self.assertEqual(client.messages, [('/avatar/parameters/PixelPulse/Live',120),
            ('/avatar/parameters/PixelPulse/Alive',True)])

    def test_real_udp_packets_have_vrchat_osc_int_and_bool_types(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(1)
        sender = OscSender(replace(Config(), osc_port=listener.getsockname()[1]))
        try:
            sender.send(123, True)
            messages = [OscMessage(listener.recvfrom(1024)[0]) for _ in range(2)]
            self.assertEqual(messages[0].address, "/avatar/parameters/PixelPulse/Live")
            self.assertEqual(messages[0].params, [123])
            self.assertIs(type(messages[0].params[0]), int)
            self.assertEqual(messages[1].params, [True])
            self.assertIs(type(messages[1].params[0]), bool)
        finally:
            sender.close()
            listener.close()
