"""Single-page heart-rate window with a collapsed advanced-settings section."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from queue import Empty
import time

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QAbstractScrollArea, QAbstractSpinBox,
    QDoubleSpinBox, QFormLayout, QFrame, QHeaderView, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMenu, QPushButton, QScrollArea, QSpinBox,
    QSystemTrayIcon, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from .config import Config, ConfigError, ConfigStore
from .palette import band_for_bpm
from .protocol import is_fallback_active, is_fresh
from .service import HeartService

PIXELS = json.loads((Path(__file__).parent / "assets" / "pixels.json").read_text(encoding="utf-8"))
ACCENT = QColor("#4cc2ff")
MUTED = QColor("#858585")

STYLE = """
QWidget { color: #f3f3f3; font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 13px; }
QMainWindow, QWidget#content, QWidget#mainPage { background: #202020; }
QScrollArea#pageScroll, QScrollArea#pageScroll > QWidget { background: #202020; border: none; }
QFrame[card="true"] { background: #2b2b2b; border: 1px solid #353535; border-radius: 8px; }
QFrame#metric { background: #2b2b2b; border: 1px solid #353535; border-radius: 8px; }
QLabel { background: transparent; border: none; }
QLabel[muted="true"] { color: #9e9e9e; }
QLabel#notice { color: #d6ecff; padding: 3px 0; }
QLabel#notice[error="true"] { color: #ff8b8b; }
QLabel#chip { color: #dcdcdc; background: #383838; border: 1px solid #454545; border-radius: 6px; padding: 4px 10px; }
QPushButton { background: #333333; border: 1px solid #454545; border-radius: 5px; padding: 8px 14px; }
QPushButton:hover { background: #3d3d3d; border-color: #575757; }
QPushButton:pressed { background: #2a2a2a; border-color: #404040; }
QPushButton:disabled { color: #707070; border-color: #333333; background: #262626; }
QPushButton[primary="true"] { color: #ffffff; background: #0078d4; border-color: #1084d8; font-weight: 600; }
QPushButton[primary="true"]:hover { background: #1a86d9; border-color: #2b92e0; }
QPushButton[primary="true"]:pressed { background: #006cbe; border-color: #006cbe; }
QPushButton[primary="true"]:disabled { background: #2d3f4e; color: #7f9bb3; border-color: #2d3f4e; }
QToolButton#advancedToggle { color: #cccccc; border: none; background: transparent; text-align: left; padding: 9px 3px; }
QToolButton#advancedToggle:hover { color: #ffffff; }
QLineEdit, QSpinBox, QDoubleSpinBox { background: #242424; border: 1px solid #3f3f3f; border-radius: 5px; padding: 6px 10px; selection-background-color: #0078d4; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #4cc2ff; background: #1e1e1e; }
QTableWidget { background: #2b2b2b; border: none; outline: 0; gridline-color: #353535; }
QTableWidget::item { padding: 6px; border-bottom: 1px solid #353535; }
QTableWidget::item:selected { background: #374b5e; color: #ffffff; }
QHeaderView::section { color: #9e9e9e; background: #2b2b2b; padding: 7px; border: none; border-bottom: 1px solid #3d3d3d; font-size: 12px; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 0; }
QScrollBar::handle:vertical { background: #4d4d4d; min-height: 24px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: #666666; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QMenu { background: #2b2b2b; border: 1px solid #404040; padding: 6px; }
QMenu::item { padding: 8px 22px; }
QMenu::item:selected { background: #3a3a3a; }
QMenu::separator { height: 1px; background: #3d3d3d; margin: 5px; }
QToolTip { background: #2b2b2b; color: #f3f3f3; border: 1px solid #454545; padding: 8px; }
"""


def label(text: str = "", *, size: int | None = None, muted: bool = False, bold: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("muted", muted)
    style = []
    if size:
        style.append(f"font-size: {size}px")
    if bold:
        style.append("font-weight: 600")
    if style:
        widget.setStyleSheet("; ".join(style))
    return widget


def button(text: str, callback, *, primary: bool = False) -> QPushButton:
    widget = QPushButton(text)
    widget.setProperty("primary", primary)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.clicked.connect(callback)
    return widget


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(12)
    return frame, layout


def paint_heart(painter: QPainter, box: QRectF, color: QColor = ACCENT) -> None:
    rows = PIXELS["heart"]
    step = min(box.width() / 15, box.height() / 12)
    ox = box.center().x() - len(rows[0]) * step / 2
    oy = box.center().y() - len(rows) * step / 2
    cells = {(x, y) for y, row in enumerate(rows) for x, item in enumerate(row) if item == "#"}
    painter.setPen(Qt.PenStyle.NoPen)
    for x, y in cells:
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            if (x + dx, y + dy) not in cells:
                painter.setBrush(QColor("#1e1e1e"))
                painter.drawRect(QRectF(ox + (x + dx) * step, oy + (y + dy) * step, step, step))
    for x, y in cells:
        painter.setBrush(color.lighter(115) if x < 4 and y < 4 else color.darker(127) if x > 8 or y > 6 else color)
        painter.drawRect(QRectF(ox + x * step, oy + y * step, step, step))
    painter.setBrush(QColor(255, 255, 255, 190))
    painter.drawRect(QRectF(ox + 2 * step, oy + 2 * step, step * 2, step))


def app_icon(color: QColor = ACCENT) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_heart(painter, QRectF(2, 2, 60, 60), color)
    painter.end()
    return QIcon(pixmap)


class HeartWidget(QWidget):
    def __init__(self, size: int = 32):
        super().__init__()
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        paint_heart(QPainter(self), QRectF(self.rect()))


class PixelNumber(QWidget):
    def __init__(self):
        super().__init__()
        self.value = "--"
        self.color = MUTED
        self.setMinimumSize(205, 90)

    def set_value(self, value: str, color: QColor | None = None) -> None:
        color = color or (ACCENT if value != "--" else MUTED)
        if value != self.value or color != self.color:
            self.value, self.color = value, color
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.color)
        step = min(self.height() / 10, self.width() / (len(self.value) * 9))
        oy = (self.height() - 9 * step) / 2
        for index, char in enumerate(self.value):
            for y, row in enumerate(PIXELS["glyphs"].get(char, PIXELS["glyphs"][" "])):
                for x, pixel in enumerate(row):
                    if pixel == "#":
                        painter.drawRect(QRectF((index * 9 + x) * step, oy + y * step, step, step))


class MainWindow(QMainWindow):
    def __init__(self, store: ConfigStore, service: HeartService, *, preview: bool = False, tray_enabled: bool = True):
        super().__init__()
        self.store, self.service, self.preview = store, service, preview
        self.pending = []
        self._last_tooltip = ""
        self.setWindowTitle("PixelPulse")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(560, 470)
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else None
        self.resize(min(760, max(560, available.width() - 50)) if available else 760,
                    min(580, max(470, available.height() - 64)) if available else 580)
        self.setStyleSheet(STYLE)
        self.tray_available = tray_enabled and QSystemTrayIcon.isSystemTrayAvailable()
        self._create_window()
        self._create_tray()
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.notice.hide)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(200)
        if store.error:
            self.set_advanced(True)
            self.show_notice(store.error, error=True)
        self._tick()

    def _create_window(self) -> None:
        content = QWidget()
        content.setObjectName("content")
        outer = QVBoxLayout(content)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(14)
        heading = QHBoxLayout()
        heading.addWidget(HeartWidget())
        heading.addWidget(label("PixelPulse", size=21, bold=True))
        heading.addStretch()
        self.hide_button = button("收起到托盘", self.hide_to_tray)
        self.hide_button.setVisible(self.tray_available)
        heading.addWidget(self.hide_button)
        outer.addLayout(heading)

        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("pageScroll")
        self.page_scroll.setWidgetResizable(True)
        self.main_page = QWidget()
        self.main_page.setObjectName("mainPage")
        body = QVBoxLayout(self.main_page)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        metric, metric_box = card()
        metric.setObjectName("metric")
        top = QHBoxLayout()
        top.addWidget(label("当前心率", size=16, bold=True))
        top.addStretch()
        self.connection_label = label("已暂停", size=11)
        self.connection_label.setObjectName("chip")
        top.addWidget(self.connection_label)
        metric_box.addLayout(top)
        values = QHBoxLayout()
        self.number = PixelNumber()
        values.addWidget(self.number)
        values.addWidget(label("BPM", muted=True), alignment=Qt.AlignmentFlag.AlignBottom)
        values.addStretch()
        metric_box.addLayout(values)
        self.connected_device_label = label("", size=12, muted=True)
        self.connected_device_label.setWordWrap(True)
        self.connected_device_label.hide()
        metric_box.addWidget(self.connected_device_label)
        body.addWidget(metric)

        devices, devices_box = card()
        top = QHBoxLayout()
        top.addWidget(label("蓝牙心率设备", size=16, bold=True))
        top.addStretch()
        self.scan_hint = label("", size=11, muted=True)
        top.addWidget(self.scan_hint)
        self.scan_button = button("扫描设备", self.scan)
        top.addWidget(self.scan_button)
        devices_box.addLayout(top)
        self.device_table = QTableWidget(0, 2)
        self.device_table.setHorizontalHeaderLabels(("设备名称", "信号"))
        self.device_table.verticalHeader().hide()
        self.device_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.device_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.device_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.device_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.device_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.device_table.setShowGrid(False)
        self.device_table.setMinimumHeight(98)
        self.device_table.setMaximumHeight(175)
        self.device_table.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        self.device_table.itemSelectionChanged.connect(self._select_device)
        devices_box.addWidget(self.device_table)
        controls = QHBoxLayout()
        self.selected_label = label(self.store.config.device_name or "未选择设备", size=12, muted=True)
        self.selected_label.setWordWrap(True)
        controls.addWidget(self.selected_label, 1)
        self.pause_button = button("暂停", self.toggle_monitor)
        controls.addWidget(self.pause_button)
        self.connect_button = button("连接", self.save_and_connect, primary=True)
        controls.addWidget(self.connect_button)
        devices_box.addLayout(controls)
        body.addWidget(devices)

        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setObjectName("advancedToggle")
        self.advanced_toggle.setText("高级设置")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_toggle.toggled.connect(self._advanced_changed)
        body.addWidget(self.advanced_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        self.advanced_content = self._advanced_settings()
        self.advanced_content.hide()
        body.addWidget(self.advanced_content)
        self.notice = label()
        self.notice.setObjectName("notice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        body.addWidget(self.notice)
        body.addStretch()
        self.page_scroll.setWidget(self.main_page)
        outer.addWidget(self.page_scroll, 1)
        self.setCentralWidget(content)
        if self.store.config.device_name or self.store.config.device_address:
            self._show_devices([{"name":self.store.config.device_name or self.store.config.device_address,
                                 "address":self.store.config.device_address, "rssi":None, "heart_rate":True}])

    def _advanced_settings(self) -> QWidget:
        config = self.store.config
        frame, box = card()
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(15)
        self.name_edit = QLineEdit(config.device_name)
        self.address_edit = QLineEdit(config.device_address)
        self.host_edit = QLineEdit(config.osc_host)
        self.port_edit = QSpinBox()
        self.port_edit.setRange(1, 65535)
        self.port_edit.setValue(config.osc_port)
        self.port_edit.setFixedWidth(112)
        self.port_edit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        form.addRow("设备名称", self.name_edit)
        form.addRow("设备地址", self.address_edit)
        target = QWidget()
        row = QHBoxLayout(target)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.host_edit, 1)
        row.addWidget(label(":"))
        row.addWidget(self.port_edit)
        form.addRow("OSC 目标", target)
        self.interval_edit = QDoubleSpinBox()
        self.interval_edit.setRange(0.1, 5)
        self.interval_edit.setDecimals(1)
        self.interval_edit.setSingleStep(0.1)
        self.interval_edit.setSuffix(" 秒")
        self.interval_edit.setValue(config.publish_interval)
        self.interval_edit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        form.addRow("发送间隔", self.interval_edit)
        self.stale_edit = QDoubleSpinBox()
        self.stale_edit.setRange(2, 30)
        self.stale_edit.setDecimals(1)
        self.stale_edit.setSuffix(" 秒")
        self.stale_edit.setValue(config.stale_timeout)
        self.stale_edit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        form.addRow("数据超时", self.stale_edit)
        self.prefix_edit = QLineEdit(config.parameter_prefix)
        form.addRow("参数前缀", self.prefix_edit)
        for field in (self.name_edit, self.address_edit, self.host_edit, self.port_edit,
                      self.interval_edit, self.stale_edit, self.prefix_edit):
            field.setFixedHeight(38)
        box.addLayout(form)
        actions = QHBoxLayout()
        self.reset_button = button("恢复默认", self.restore_defaults)
        actions.addWidget(self.reset_button)
        actions.addStretch()
        actions.addWidget(button("保存设置", lambda: self.save_settings(connect=self.service.snapshot().monitoring)))
        box.addLayout(actions)
        return frame

    def _advanced_changed(self, expanded: bool) -> None:
        self.advanced_content.setVisible(expanded)
        self.advanced_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def set_advanced(self, expanded: bool) -> None:
        self.advanced_toggle.setChecked(expanded)

    def _create_tray(self) -> None:
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray_menu = QMenu()
        self.tray_info = self.tray_menu.addAction("PixelPulse")
        self.tray_info.setEnabled(False)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("打开窗口", self.show_window)
        self.tray_menu.addAction("高级设置", self.show_settings)
        self.tray_toggle = self.tray_menu.addAction("开始连接", self.toggle_monitor)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("退出", QApplication.instance().quit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activated)
        if self.tray_available:
            self.tray.show()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        try:
            import ctypes
            import sys
            if sys.platform == "win32":
                dark = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), 20, ctypes.byref(dark), 4)
        except (AttributeError, OSError):
            pass

    def show_settings(self) -> None:
        self.set_advanced(True)
        self.show_window()

    def hide_to_tray(self) -> None:
        if self.tray_available:
            self.hide()

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def closeEvent(self, event) -> None:
        if self.tray_available:
            event.ignore()
            self.hide()
        else:
            event.accept()
            QApplication.instance().quit()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and self.tray_available:
            QTimer.singleShot(0, self.hide_to_tray)
        super().changeEvent(event)

    def show_notice(self, message: str, *, error: bool = False) -> None:
        self.notice_timer.stop()
        self.notice.setText(message)
        self.notice.setProperty("error", error)
        self.notice.style().unpolish(self.notice)
        self.notice.style().polish(self.notice)
        self.notice.show()
        if not error:
            self.notice_timer.start(2000)

    def track(self, future, description: str) -> None:
        self.pending.append((future, description))

    def scan(self) -> None:
        self.scan_button.setEnabled(False)
        self.scan_hint.setText("扫描中…")
        self.track(self.service.scan_devices(), "扫描")

    def _show_devices(self, devices: list[dict]) -> None:
        self.scan_button.setEnabled(True)
        self.device_table.clearSelection()
        self.device_table.setCurrentCell(-1, -1)
        self.device_table.setRowCount(len(devices))
        for row, device in enumerate(devices):
            item = QTableWidgetItem(device["name"])
            item.setData(Qt.ItemDataRole.UserRole, device)
            item.setToolTip(device["address"])
            self.device_table.setItem(row, 0, item)
            strength = f"{device['rssi']} dBm" if device.get("rssi") is not None else "—"
            self.device_table.setItem(row, 1, QTableWidgetItem(strength))
        self.scan_hint.setText("" if devices else "未发现设备")

    def _select_device(self) -> None:
        item = self.device_table.item(self.device_table.currentRow(), 0)
        if item and item.isSelected():
            device = item.data(Qt.ItemDataRole.UserRole)
            self.name_edit.setText(device["name"])
            self.address_edit.setText(device["address"])
            self.selected_label.setText(device["name"])
            self.selected_label.setToolTip(device["address"])

    def _read_config(self):
        return replace(self.store.config, device_name=self.name_edit.text().strip(),
                       device_address=self.address_edit.text().strip(), osc_host=self.host_edit.text().strip(),
                       osc_port=self.port_edit.value(), publish_interval=self.interval_edit.value(),
                       stale_timeout=self.stale_edit.value(),
                       parameter_prefix=self.prefix_edit.text().strip()).validate()

    def save_settings(self, *, connect: bool) -> bool:
        try:
            config = self._read_config()
            if not self.preview:
                self.store.save(config)
            else:
                self.store.config = config
            self.track(self.service.configure(config, connect=connect), "保存")
            self.selected_label.setText(config.device_name or config.device_address)
            self.show_notice("已保存")
            return True
        except (ConfigError, OSError) as exc:
            self.set_advanced(True)
            self.show_notice(str(exc), error=True)
            return False

    def save_and_connect(self) -> None:
        self.save_settings(connect=True)

    def restore_defaults(self) -> bool:
        try:
            if self.preview:
                config = Config()
                self.store.config = config
                self.store.has_config = False
                self.store.error = ""
                self.store.migrated = False
            else:
                config = self.store.reset()
            self.track(self.service.configure(config, connect=False), "恢复默认")
            self.name_edit.setText(config.device_name)
            self.address_edit.setText(config.device_address)
            self.host_edit.setText(config.osc_host)
            self.port_edit.setValue(config.osc_port)
            self.interval_edit.setValue(config.publish_interval)
            self.stale_edit.setValue(config.stale_timeout)
            self.prefix_edit.setText(config.parameter_prefix)
            self._show_devices([])
            self.scan_hint.clear()
            self.selected_label.setText("未选择设备")
            self.selected_label.setToolTip("")
            self.set_advanced(True)
            self.show_notice("已恢复默认")
            return True
        except (ConfigError, OSError) as exc:
            self.set_advanced(True)
            self.show_notice(str(exc), error=True)
            return False

    def toggle_monitor(self) -> None:
        if self.service.snapshot().monitoring:
            self.track(self.service.pause_monitoring(), "暂停")
        elif self.store.has_config or self.preview:
            self.track(self.service.start_monitoring(), "连接")
        else:
            self.show_settings()

    def _tick(self) -> None:
        for _ in range(80):
            try:
                kind, payload = self.service.events.get_nowait()
            except Empty:
                break
            if kind == "devices":
                self._show_devices(payload)
            elif kind == "scan_error":
                self.scan_button.setEnabled(True)
                self.scan_hint.setText("扫描失败")
                self.show_notice(payload, error=True)
            elif kind == "error":
                self.show_notice(payload, error=True)
        remaining = []
        for future, description in self.pending:
            if future.done():
                try:
                    future.result()
                except Exception as exc:
                    self.show_notice(f"{description}失败：{exc}", error=True)
            else:
                remaining.append((future, description))
        self.pending = remaining
        snapshot = self.service.snapshot()
        now = time.monotonic()
        live = snapshot.monitoring and snapshot.connected and is_fresh(
            snapshot.bpm, snapshot.received_at, now, self.service.config.stale_timeout, snapshot.contact)
        fallback = not live and snapshot.monitoring and is_fallback_active(
            snapshot.last_valid_bpm, snapshot.last_valid_at, now, self.service.fallback_timeout)
        active = live or fallback
        display_bpm = snapshot.bpm if live else snapshot.last_valid_bpm
        bpm = str(display_bpm) if active else "--"
        color = QColor(band_for_bpm(display_bpm)["color"]) if active else MUTED
        self.number.set_value(bpm, color)
        if self.preview:
            status = "预览"
        elif not snapshot.monitoring:
            status = "已暂停"
        elif live:
            status = "已连接"
        elif fallback:
            status = "信号保持" if snapshot.connected else "重连保持"
        elif snapshot.connected:
            status = "未贴合" if snapshot.contact is False else "等待心率"
        else:
            status = "连接中" if snapshot.status == "正在连接设备" else "搜索设备"
        self.connection_label.setText(status)
        device = snapshot.device_name or snapshot.device_address or self.service.config.device_name or self.service.config.device_address
        self.connected_device_label.setText(device)
        self.connected_device_label.setToolTip(snapshot.device_address)
        self.connected_device_label.setVisible(snapshot.connected and bool(device))
        self.pause_button.setText("暂停" if snapshot.monitoring else "继续")
        self.pause_button.setVisible(snapshot.monitoring or self.store.has_config)
        self.tray_toggle.setText("暂停连接" if snapshot.monitoring else "开始连接")
        self.tray_info.setText(f"{bpm} BPM" if active else status)
        config = self.service.config
        tooltip = (f"PixelPulse · {bpm} BPM\n{snapshot.status}\n"
                   f"设备：{(snapshot.device_name or config.device_name or '未选择')[:28]}\n"
                   f"OSC：{config.osc_host}:{config.osc_port}")[:127]
        if tooltip != self._last_tooltip:
            self.tray.setToolTip(tooltip)
            self.tray.setIcon(app_icon(color))
            self._last_tooltip = tooltip
