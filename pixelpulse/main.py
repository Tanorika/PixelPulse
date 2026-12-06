"""Native Python entry point; configured startup stays in the tray."""

from __future__ import annotations

import argparse
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

from .config import Config, ConfigStore, application_dir, default_config_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="PixelPulse VRChat 心率桥接")
    parser.add_argument("--settings", action="store_true", help="启动时打开设置")
    parser.add_argument("--portable", action="store_true", help="将配置保存到程序目录")
    parser.add_argument("--config", type=Path, help="指定配置文件")
    parser.add_argument("--preview", action="store_true", help="离线模拟界面，不访问蓝牙或 OSC")
    parser.add_argument("--capture", type=Path, help="将离线预览保存为 PNG 后退出")
    parser.add_argument("--quit", action="store_true", help="退出同配置下正在运行的实例")
    args = parser.parse_args(argv)
    if args.capture:
        args.preview = True
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import QDir, QLockFile, QTimer
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication
    from .service import HeartService
    from .ui import MainWindow, app_icon

    app = QApplication(sys.argv[:1])
    app.setApplicationName("PixelPulse")
    app.setOrganizationName("PixelPulse")
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    # Qt's Windows offscreen plugin has no system font database. Load fonts
    # from Windows for captures only; system fonts are never redistributed.
    if not QFontDatabase.families() and sys.platform == "win32":
        windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for filename in ("msyh.ttc", "segoeui.ttf"):
            QFontDatabase.addApplicationFont(str(windows_fonts / filename))
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setWindowIcon(app_icon())
    path = (args.config or default_config_path(args.portable)).resolve()
    channel = "pixelpulse-" + hashlib.sha256((str(path).casefold() + str(args.preview)).encode()).hexdigest()[:24]
    socket = QLocalSocket()
    if not args.capture:
        socket.connectToServer(channel)
        if socket.waitForConnected(400):
            socket.write(b"quit" if args.quit else b"settings" if args.settings else b"show")
            socket.flush()
            socket.waitForBytesWritten(400)
            socket.disconnectFromServer()
            return 0
    if args.quit:
        return 0
    instance_lock = QLockFile(str(Path(QDir.tempPath()) / (channel + ".lock")))
    if not args.capture and not instance_lock.tryLock(0):
        # Another instance can be between acquiring its lock and opening IPC.
        for _ in range(8):
            socket.abort()
            socket.connectToServer(channel)
            if socket.waitForConnected(200):
                socket.write(b"settings" if args.settings else b"show")
                socket.flush()
                socket.waitForBytesWritten(200)
                return 0
        return 2

    legacy = None if args.config or args.preview else application_dir() / "heart_rate_config.json"
    store = ConfigStore(path, legacy)
    if args.preview:
        store.config = Config(device_name="PixelPulse Demo")
    else:
        store.load()
    logger = logging.getLogger("pixelpulse")
    logger.setLevel(logging.INFO)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path.parent / "pixelpulse.log", maxBytes=512_000,
                                      backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())

    service = HeartService(store.config, preview=args.preview)
    window = MainWindow(store, service, preview=args.preview, tray_enabled=not bool(args.capture))
    if args.capture:
        window.resize(760, 980 if args.settings else 580)
    if args.settings:
        window.set_advanced(True)
    app.aboutToQuit.connect(service.close)
    app.aboutToQuit.connect(window.tray.hide)
    server = QLocalServer(app)
    sockets = []
    def incoming():
        connection = server.nextPendingConnection()
        sockets.append(connection)
        def read():
            message = bytes(connection.readAll())
            if message == b"quit":
                app.quit()
            elif message == b"settings":
                window.show_settings()
            else:
                window.show_window()
            connection.disconnectFromServer()
        connection.readyRead.connect(read)
        connection.disconnected.connect(lambda: sockets.remove(connection) if connection in sockets else None)
        if connection.bytesAvailable():
            read()
    server.newConnection.connect(incoming)
    if not args.capture:
        QLocalServer.removeServer(channel)
        if not server.listen(channel):
            service.close()
            return 2

    if store.has_config or args.preview:
        window.track(service.start_monitoring(), "启动连接")
    if args.preview or args.settings or not store.has_config or not window.tray_available:
        window.show_window()

    if args.capture:
        def capture():
            args.capture.parent.mkdir(parents=True, exist_ok=True)
            window._show_devices([{"name": "PixelPulse Demo", "address": "DE:MO:00:00:00:01",
                                   "rssi": -48, "heart_rate": True}])
            window.device_table.selectRow(0)
            window._tick()
            window.grab().save(str(args.capture))
            app.quit()
        QTimer.singleShot(350, capture)
    logger.info("PixelPulse started%s", " (preview)" if args.preview else "")
    result = app.exec()
    service.close()
    logger.info("PixelPulse stopped")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
