import ctypes
import struct

from remote_keys.backends import macos, win32api, windows
from remote_keys.core import config as C
from remote_keys.core.engine import Engine

BLE = r"\\?\HID#{00001812-0000-1000-8000-00805f9b34fb}_Dev_VID&010e05_PID&0a00_REV&4002_aabbccddeeff&Col0%d#8&1&0&0000#{guid}"
USB = r"\\?\HID#VID_046D&PID_C52B&MI_01&Col01#7&abc&0&0000#{guid}"


def test_parse_hwid():
    assert windows.parse_hwid(BLE % 1) == "0e05:0a00"
    assert windows.parse_hwid(USB) == "046d:c52b"
    assert windows.parse_hwid(r"HID\{00001124-0000-1000-8000-00805f9b34fb}_VID&000205ac_PID&022c") == "05ac:022c"
    assert windows.group_key(BLE % 1) == windows.group_key(BLE % 2)
    assert windows.instance_id(USB) == r"HID\VID_046D&PID_C52B&MI_01&Col01\7&abc&0&0000"


def test_win32_structs():
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(win32api.INPUT) == 40
        assert ctypes.sizeof(win32api.RAWINPUTHEADER) == 24
        assert ctypes.sizeof(win32api.MSLLHOOKSTRUCT) == 32
    assert ctypes.sizeof(windows.MouseStroke) == ctypes.sizeof(windows.KeyStroke) == 20
    hdr = bytes(win32api.RAWINPUTHEADER(0, 48, 77, 0))
    raw = hdr + struct.pack("<H2xHhIiiI", 0, 0x400, -120, 0, 5, -6, 0)
    assert win32api.parse_raw(raw) == ("mouse", 77, (0x400, False, 5, -6, -120))


class FakeWin:
    def __init__(self):
        self.sent = []
        self.devs = [windows.RawDevice(1, BLE % 1, "mouse", "Beauty-R1", 80),
                     windows.RawDevice(2, BLE % 2, "consumer", "Beauty-R1"),
                     windows.RawDevice(3, USB, "mouse", "Mouse")]

    def list_devices(self): return self.devs
    def send_key(self, vk, down): self.sent.append((vk, down))
    def send_wheel(self, dx, dy): self.sent.append(("wheel", dx, dy))
    def scan_to_vk(self, code, ext): return 0xAF
    def start(self, b): pass
    def stop(self): pass


class FakeIcp:
    def __init__(self):
        self.on, self.q, self.fwd = set(), [], []

    def hardware_id(self, d):
        return {11: r"HID\{00001812-0000-1000-8000-00805f9b34fb}_Dev_VID&010e05_PID&0a00_REV&4002_aabbccddeeff&Col01",
                12: r"HID\VID_046D&PID_C52B"}.get(d, "")

    def set_filter(self, devs, on):
        self.on = self.on | devs if on else self.on - devs

    def receive(self, t): return self.q.pop(0) if self.q else None
    def forward(self, d, s): self.fwd.append(d)


def attach(be, cfg):
    eng = Engine(cfg, be)
    be.listener = eng
    return eng


def cfg():
    return C.Config(C.default_profiles("win32"), "video")


def test_windows_interception():
    api, icp = FakeWin(), FakeIcp()
    be = windows.WindowsBackend(C.Settings(), api, icp)
    eng = attach(be, cfg())
    be.rescan(); eng.pump()
    assert icp.on == {11}
    assert be.battery(eng.devices[0]) == 80
    icp.q = [(11, windows.MouseStroke(1, 0, 0, 0, 0, 0)), (11, windows.MouseStroke(0, 0, 0, 2, -267, 0)),
             (11, windows.MouseStroke(2, 0, 0, 0, 0, 0)), (12, windows.MouseStroke())]
    for _ in range(4):
        be.poll_interception()
    eng.pump()
    assert api.sent == [(0x28, True), (0x28, False)] and icp.fwd == [12]
    eng.set_paused(True); be.rescan()
    assert icp.on == set()


def test_windows_driverless_and_consumer():
    api = FakeWin()
    be = windows.WindowsBackend(C.Settings(), api)
    eng = attach(be, cfg())
    be.rescan(); eng.pump()
    assert not eng.devices[0].captured and eng.devices[0].error
    be.driverless = True
    be.rescan(); eng.pump()
    be.on_raw_mouse(3, 1, False, 0, 0, 0)
    assert not be.hook_mouse()
    be.on_raw_mouse(1, 1, False, 0, 0, 0)
    assert be.hook_mouse()
    be.on_raw_mouse(1, 2, False, 0, 0, 0)
    eng.pump()
    assert api.sent[0] == (0x20, True)
    be.on_raw_consumer(2, {0xE9})
    assert be.hook_key(0xAF) and not be.hook_key(0x41)


class FakeMac:
    def __init__(self, seize=True):
        self.seize, self.opened, self.sent, self.tap = seize, [], [], False

    def open(self, ref, key, seize):
        ok = self.seize or not seize
        if ok:
            self.opened.append(key)
        return ok

    def close(self, ref, seized): pass
    def enable_tap(self): self.tap = True
    def call_soon(self, fn): fn()
    def post_key(self, c, d, f): self.sent.append((c, d, f))
    def post_media(self, c, d): self.sent.append(("m", c, d))
    def post_scroll(self, dy, dx): self.sent.append(("s", dy, dx))
    def can_listen(self): return True
    def can_post(self): return False


def test_macos_flow():
    api = FakeMac()
    be = macos.MacBackend(api=api)
    eng = attach(be, cfg())
    be.attached("a", "Beauty-R1", 0x0E05, 0x0A00, 1)
    be.attached("b", "Keyboard", 0x05AC, 0x0267, 2)
    eng.pump()
    assert api.opened == ["a"]
    be.report("a", [(9, 1, 1, False)])
    be.report("a", [(9, 1, 0, False)])
    eng.pump()
    assert api.sent == [(0x31, True, 0), (0x31, False, 0)]
    api.sent.clear()
    be.send_keys(["meta", "c"]); be.send_keys(["mute"])
    assert api.sent == [(0x37, True, 0x100000), (0x08, True, 0x100000), (0x08, False, 0x100000),
                        (0x37, False, 0), ("m", 7, True), ("m", 7, False)]
    assert [c.ok for c in be.checks()] == [True, False]


def test_macos_fallback_and_touch():
    api = FakeMac(seize=False)
    be = macos.MacBackend(api=api)
    eng = attach(be, cfg())
    be.attached("a", "Beauty-R1", 1, 2, 1)
    be.report("a", [(9, 1, 1, False)])
    assert api.tap and be.should_block(1) and not be.should_block(10)
    evs = macos.HidTranslator().translate(0, [(1, 0x30, 100, False), (0xD, 0x42, 1, False), (7, 0xFFFFFFFF, 1, False)])
    assert [(e.kind, e.code) for e in evs] == [("abs", "x"), ("btn", "touch"), ("syn", "")]


import sys
import time

import pytest


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="native Windows/macOS only")
def test_native_backend_smoke():
    from remote_keys.backends import create_backend
    c = cfg()
    c.settings.windows_driverless = True
    be = create_backend(c.settings)
    eng = Engine(c, be)
    eng.wants = lambda dev: False
    eng.start()
    try:
        time.sleep(1)
        be.refresh()
        assert be.checks()
        if sys.platform == "win32":
            assert be.api.hwnd
            be.api.list_devices()
    finally:
        eng.stop()
