"""Command line entry point."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__
from .core import config as C


def _setup_logging(verbose):
    handlers = [logging.StreamHandler()] if sys.stderr else []
    try:
        d = C.config_dir(); d.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(d / "remote-keys.log", maxBytes=500_000,
                                            backupCount=1, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def replay(path: str):
    from .core.decoder import Decoder
    from .core.events import load_events
    cfg, _ = C.load_config()
    dec = Decoder(cfg.all_devices()[0], lambda g, b: print(f"{g.describe()} -> {b or '未识别'}"))
    for e in load_events(Path(path).read_text("utf-8")):
        dec.feed(e)


def run_headless(engine):
    done = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: done.set())
    signal.signal(signal.SIGTERM, lambda *_: done.set())

    def show(topic, data):
        if topic == "devices":
            for d in data:
                if engine.definition_for(d):
                    print(f"{d.name}: {d.mode or d.error or '未接管'}", flush=True)
        elif topic == "gesture":
            print(f"{data[1].describe()} -> {data[2] or '未识别'}", flush=True)
        elif topic == "error":
            print(data, file=sys.stderr, flush=True)

    engine.observe(show)
    engine.start()
    print("RemoteKeys 正在后台运行，按 Ctrl+C 退出", flush=True)
    while not done.wait(0.5):
        pass
    engine.stop()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="remote-keys", description="把蓝牙遥控器变成快捷键控制器")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--hidden", action="store_true", help="启动时隐藏窗口")
    ap.add_argument("--headless", action="store_true", help="不显示界面，在终端中运行")
    ap.add_argument("--replay", metavar="FILE", help="解析录制的事件文件")
    ap.add_argument("--demo", action="store_true", help="使用模拟设备打开界面")
    ap.add_argument("--verbose", action="store_true")
    args, _ = ap.parse_known_args(argv)
    if args.replay:
        replay(args.replay)
        return 0
    _setup_logging(args.verbose)

    from .backends import FakeBackend, DeviceInfo, create_backend
    from .core.engine import Engine
    cfg, warning = C.load_config()
    if args.demo:
        backend = FakeBackend()
        backend.available.append(DeviceInfo("demo", "Beauty-R1", "0e05:0a00"))
    else:
        backend = create_backend(cfg.settings)
    engine = Engine(cfg, backend)

    if args.headless:
        if warning:
            print(warning, file=sys.stderr)
        run_headless(engine)
        return 0

    import getpass
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication, QMessageBox
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("RemoteKeys")
    app.setQuitOnLastWindowClosed(False)
    name = f"remote-keys-{getpass.getuser()}"
    sock = QLocalSocket(); sock.connectToServer(name)
    if sock.waitForConnected(300):
        sock.write(b"show"); sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(name)
    server = QLocalServer(); server.listen(name)

    win = MainWindow(engine)
    server.newConnection.connect(lambda: (server.nextPendingConnection(), win.show_front()))
    engine.start()
    if not ((args.hidden or cfg.settings.start_hidden) and win.tray):
        win.show()
    if warning:
        QMessageBox.warning(win, "RemoteKeys", warning)
    try:
        return app.exec()
    finally:
        engine.stop()


if __name__ == "__main__":
    sys.exit(main())
