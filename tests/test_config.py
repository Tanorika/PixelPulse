from dataclasses import asdict, replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pixelpulse.config import Config, ConfigError, ConfigStore


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_first_run_has_no_config_and_no_default_personal_device(self):
        store = ConfigStore(self.folder / "config.json")
        self.assertEqual(store.load().device_name, "")
        self.assertFalse(store.has_config)
        self.assertFalse(store.path.exists())

    def test_atomic_saved_settings_round_trip(self):
        store = ConfigStore(self.folder / "config.json")
        config = Config(device_name="Sensor", device_address="AA:00:00:00:00:01", osc_port=9002)
        store.save(config)
        reread = ConfigStore(store.path)
        self.assertEqual(reread.load(), config)
        self.assertTrue(reread.has_config)

    def test_failed_replace_preserves_previous_settings(self):
        store = ConfigStore(self.folder / "config.json")
        config = Config(device_name="Sensor")
        store.save(config)
        previous = store.path.read_bytes()
        with patch("pixelpulse.config.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                store.save(replace(config, osc_port=9003))
        self.assertEqual(store.path.read_bytes(), previous)
        self.assertEqual(list(self.folder.glob("*.tmp")), [])

    def test_bad_config_reopens_setup_instead_of_silent_defaults(self):
        path = self.folder / "config.json"
        for contents in ("not json", "[]", '{"schema_version":9,"device_name":"X"}',
                         '{"device_name":"X","osc_port":true}', '{"device_name":"X","osc_host":"wrong"}'):
            path.write_text(contents, encoding="utf-8")
            store = ConfigStore(path)
            store.load()
            self.assertFalse(store.has_config, contents)
            self.assertTrue(store.error, contents)

    def test_import_old_config_preserves_device_and_target_without_old_throttle(self):
        old = self.folder / "old.json"
        old.write_text(json.dumps({"device_name":"HUAWEI WATCH HR-487", "osc_ip":"127.0.0.1",
                                   "osc_port":9010, "update_interval":5}), encoding="utf-8")
        store = ConfigStore(self.folder / "config.json", old)
        config = store.load()
        self.assertTrue(store.has_config)
        self.assertTrue(store.migrated)
        self.assertEqual(config.device_name, "HUAWEI WATCH HR-487")
        self.assertEqual(config.osc_port, 9010)
        self.assertNotIn("protocol", json.loads(store.path.read_text(encoding="utf-8")))
        self.assertEqual(config.publish_interval, 0.5)
        self.assertTrue(old.exists())

    def test_invalid_fields_are_rejected_before_save(self):
        valid = Config(device_name="Sensor")
        for change in ({"device_name":""}, {"osc_port":0}, {"osc_port":65536},
                       {"publish_interval":float("nan")}, {"stale_timeout":0},
                       {"parameter_prefix":"space here"},
                       {"parameter_prefix":"PixelPulse/"}):
            with self.subTest(change=change), self.assertRaises(ConfigError):
                replace(valid, **change).validate()

    def test_previous_protocol_settings_are_migrated_and_removed(self):
        path = self.folder / "config.json"
        path.write_text(json.dumps({"schema_version":2, "device_name":"Sensor",
            "device_address":"AA:00:00:00:00:01", "osc_host":"127.0.0.1", "osc_port":9011,
            "protocol":"legacy", "legacy_hr":"invalid old address", "legacy_speed":"old",
            "legacy_active":"old", "publish_interval":0.8}), encoding="utf-8")
        store = ConfigStore(path)
        config = store.load()
        self.assertTrue(store.has_config)
        self.assertTrue(store.migrated)
        self.assertEqual(config.device_address, "AA:00:00:00:00:01")
        self.assertEqual(config.osc_port, 9011)
        self.assertEqual(config.publish_interval, 0.8)
        self.assertFalse(any(key.startswith("legacy_") or key == "protocol"
                             for key in json.loads(path.read_text(encoding="utf-8"))))
        reread = ConfigStore(path)
        self.assertEqual(reread.load(), config)
        self.assertFalse(reread.migrated)

    def test_reset_persists_all_defaults_and_prevents_historical_reimport(self):
        old = self.folder / "old.json"
        old.write_text(json.dumps({"device_name":"Old Sensor", "osc_ip":"127.0.0.1"}), encoding="utf-8")
        store = ConfigStore(self.folder / "config.json", old)
        store.save(Config(device_name="Sensor", device_address="AA:00:00:00:00:01",
            osc_host="192.168.1.2", osc_port=9004, publish_interval=1.2, stale_timeout=20,
            reconnect_delay=25, scan_timeout=15, parameter_prefix="Custom"))
        self.assertEqual(store.reset(), Config())
        self.assertEqual(json.loads(store.path.read_text(encoding="utf-8")), asdict(Config()))
        self.assertFalse(store.has_config)
        self.assertFalse(store.migrated)
        reread = ConfigStore(store.path, old)
        self.assertEqual(reread.load(), Config())
        self.assertFalse(reread.has_config)
        self.assertFalse(reread.migrated)
        self.assertEqual(reread.error, "")
        self.assertTrue(old.exists())
