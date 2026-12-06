import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
from pixelpulse.config import Config, ConfigStore
from pixelpulse.service import HeartService
from pixelpulse.ui import MainWindow


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        if not QFontDatabase.families():
            for file in ("msyh.ttc", "segoeui.ttf"):
                QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + file)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ConfigStore(Path(self.temp.name) / "config.json")
        self.service = HeartService(Config(), preview=True)
        self.window = MainWindow(self.store, self.service, preview=True, tray_enabled=False)

    def tearDown(self):
        self.window.timer.stop()
        self.window.tray.hide()
        self.window.hide()
        self.window.deleteLater()
        self.service.close()
        self.app.processEvents()
        self.temp.cleanup()

    def test_close_to_tray_keeps_monitoring_and_settings_can_be_restored(self):
        self.service.start_monitoring().result(2)
        self.window.tray_available = True
        self.window.show()
        self.app.processEvents()
        self.window.close()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(self.service.snapshot().monitoring)
        self.window.show_settings()
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.advanced_toggle.isChecked())

    def test_invalid_setup_does_not_save_or_start_bluetooth(self):
        self.window.name_edit.setText("")
        self.window.address_edit.setText("")
        self.assertFalse(self.window.save_settings(connect=True))
        self.assertTrue(self.window.advanced_toggle.isChecked())
        self.assertFalse(self.store.path.exists())
        self.assertFalse(self.service.snapshot().monitoring)

    def test_selection_updates_name_and_address_and_rescan_clears_selection(self):
        self.window._show_devices([{"name":"Sensor", "address":"AA:00:00:00:00:01",
                                    "rssi":-50, "heart_rate":True}])
        self.window.device_table.selectRow(0)
        self.assertEqual(self.window.name_edit.text(), "Sensor")
        self.assertEqual(self.window.address_edit.text(), "AA:00:00:00:00:01")
        self.window._show_devices([{"name":"Other", "address":"BB:00:00:00:00:01",
                                    "rssi":-60, "heart_rate":True}])
        self.assertEqual(self.window.device_table.currentRow(), -1)

    def test_tooltip_is_bounded_and_does_not_show_expired_heart_rate(self):
        self.service._update(monitoring=True, connected=True, bpm=123, received_at=time.monotonic(),
                             device_name="Long sensor name " * 12)
        self.window._tick()
        self.assertIn("123 BPM", self.window.tray.toolTip())
        self.assertLessEqual(len(self.window.tray.toolTip()), 127)
        self.service._update(received_at=time.monotonic() - 100)
        self.window._tick()
        self.assertEqual(self.window.number.value, "--")

    def test_small_display_can_scroll_settings_without_clipping_the_window(self):
        self.window.resize(860, 550)
        self.window.set_advanced(True)
        self.window.show()
        self.app.processEvents()
        self.assertLessEqual(self.window.height(), 550)
        self.assertGreater(self.window.page_scroll.verticalScrollBar().maximum(), 0)

    def test_single_page_has_only_the_requested_sections_with_collapsed_settings(self):
        self.assertFalse(hasattr(self.window, "pages"))
        self.assertFalse(hasattr(self.window, "trend"))
        self.assertFalse(hasattr(self.window, "log_view"))
        self.assertFalse(self.window.advanced_toggle.isChecked())
        self.assertTrue(self.window.advanced_content.isHidden())
        self.window.set_advanced(True)
        self.assertFalse(self.window.advanced_content.isHidden())
        self.window.set_advanced(False)
        self.assertTrue(self.window.advanced_content.isHidden())

    def test_numeric_settings_have_room_for_their_text(self):
        for field in (self.window.port_edit, self.window.interval_edit, self.window.stale_edit):
            self.assertGreaterEqual(field.minimumHeight(), 38)

    def test_heart_rate_shows_the_connected_device_until_disconnection(self):
        self.service._update(monitoring=True, connected=True, bpm=80, received_at=time.monotonic(),
                             device_name="Connected Sensor", device_address="AA:00:00:00:00:01")
        self.window._show_devices([{"name":"Other Sensor", "address":"BB:00:00:00:00:01", "rssi":-50}])
        self.window.device_table.selectRow(0)
        self.window._tick()
        self.assertEqual(self.window.connected_device_label.text(), "Connected Sensor")
        self.assertEqual(self.window.connected_device_label.toolTip(), "AA:00:00:00:00:01")
        self.assertFalse(self.window.connected_device_label.isHidden())
        self.service._update(received_at=time.monotonic() - 100)
        self.window._tick()
        self.assertEqual(self.window.number.value, "--")
        self.assertFalse(self.window.connected_device_label.isHidden())
        self.service._update(connected=False)
        self.window._tick()
        self.assertTrue(self.window.connected_device_label.isHidden())

    def test_live_heart_rate_uses_the_shared_color_bands(self):
        for bpm, color in ((74,"#83adff"),(75,"#f2d479"),(89,"#f2d479"),
                           (90,"#ff8796"),(129,"#ff8796"),(130,"#b3a0f6")):
            self.service._update(monitoring=True, connected=True, bpm=bpm, received_at=time.monotonic())
            self.window._tick()
            self.assertEqual(self.window.number.color.name(), color)

    def test_reset_button_clears_all_config_fields_and_stops_monitoring(self):
        config = Config(device_name="Sensor", device_address="AA:00:00:00:00:01", osc_port=9004,
                        publish_interval=1.2, stale_timeout=20, reconnect_delay=25,
                        scan_timeout=15, parameter_prefix="Custom")
        self.store.save(config)
        self.service.configure(config, connect=True).result(2)
        self.window.preview = False  # Persist to the isolated test file; the backend stays BLE/OSC-free.
        self.window._show_devices([{"name":"Sensor", "address":config.device_address, "rssi":-50}])
        self.window.device_table.selectRow(0)
        self.window.reset_button.click()
        for future, _ in self.window.pending:
            future.result(2)
        self.window._tick()
        self.assertEqual(self.store.config, Config())
        self.assertEqual(self.service.config, Config())
        self.assertFalse(self.service.snapshot().monitoring)
        self.assertEqual(self.window.name_edit.text(), "")
        self.assertEqual(self.window.address_edit.text(), "")
        self.assertEqual(self.window.host_edit.text(), "127.0.0.1")
        self.assertEqual(self.window.port_edit.value(), 9000)
        self.assertEqual(self.window.interval_edit.value(), 0.5)
        self.assertEqual(self.window.stale_edit.value(), 6)
        self.assertEqual(self.window.prefix_edit.text(), "PixelPulse")
        self.assertEqual(self.window.device_table.rowCount(), 0)
        self.assertEqual(self.window.selected_label.text(), "未选择设备")
        self.assertTrue(self.window.connected_device_label.isHidden())
        self.assertEqual(self.window.number.value, "--")
        self.assertTrue(self.window.advanced_toggle.isChecked())
        reread = ConfigStore(self.store.path)
        self.assertEqual(reread.load(), Config())
        self.assertFalse(reread.has_config)
        self.assertEqual(reread.error, "")

    def test_reset_write_failure_keeps_current_settings_and_connection(self):
        config = Config(device_name="Sensor")
        self.store.save(config)
        self.service.configure(config, connect=True).result(2)
        self.window.preview = False
        self.window.name_edit.setText(config.device_name)
        previous = self.store.path.read_bytes()
        with patch("pixelpulse.config.os.replace", side_effect=OSError("disk error")):
            self.assertFalse(self.window.restore_defaults())
        self.assertEqual(self.store.path.read_bytes(), previous)
        self.assertEqual(self.store.config, config)
        self.assertEqual(self.service.config, config)
        self.assertTrue(self.service.snapshot().monitoring)
        self.assertEqual(self.window.name_edit.text(), "Sensor")

    def test_ui_keeps_last_bpm_during_fallback_and_clears_after_expiry(self):
        self.window.preview = False
        now = time.monotonic()
        self.service._update(monitoring=True, connected=False, bpm=0, received_at=0,
                             last_valid_bpm=88, last_valid_at=now)
        self.window._tick()
        self.assertEqual(self.window.number.value, "88")
        self.assertEqual(self.window.connection_label.text(), "重连保持")
        self.service._update(last_valid_at=now - self.service.fallback_timeout - 1)
        self.window._tick()
        self.assertEqual(self.window.number.value, "--")
