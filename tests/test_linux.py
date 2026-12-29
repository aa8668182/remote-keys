import os
import sys
import time

import pytest

from remote_keys.backends import linux
from remote_keys.core import config as C
from remote_keys.core.decoder import Button, DeviceDef, Rule
from remote_keys.core.engine import Engine


def test_translate():
    assert linux.translate(0, 2, 1, -5).code == "y"
    assert linux.translate(0, 1, 0x110, 1).kind == "btn"
    assert linux.translate(0, 1, 115, 1).code == "volumeup"
    assert linux.translate(0, 1, 0x145, 1) is None
    assert linux.translate(0, 0, 0, 0).kind == "syn"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks")
def test_scan_groups_nodes(tmp_path):
    hid = tmp_path / "devices" / "uhid" / "0005:0E05:0A00.0001"
    root = tmp_path / "class"
    root.mkdir()
    for i, name in enumerate(["Beauty-R1 Consumer Control", "Beauty-R1 Mouse"]):
        d = hid / f"input{i}"
        (d / "id").mkdir(parents=True)
        (d / "name").write_text(name)
        (d / "device").symlink_to(hid)
        for k, v in (("bustype", "0005"), ("vendor", "0e05"), ("product", "0a00")):
            (d / "id" / k).write_text(v)
        (root / f"event{i}").mkdir()
        (root / f"event{i}" / "device").symlink_to(d)
    (g,) = linux.scan(root).values()
    assert g.name == "Beauty-R1" and g.hwid == "0e05:0a00" and len(g.nodes) == 2


def wait(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.mark.skipif(not sys.platform.startswith("linux") or not os.access("/dev/uinput", os.W_OK),
                    reason="needs writable /dev/uinput")
def test_live_uinput_roundtrip():
    import evdev
    name = f"rk-test-remote-{os.getpid()}"
    d = DeviceDef("t", name, [name], buttons=[Button("up", "上")],
                  rules=[Rule("up", "rel", features={"drag": (0, 200)}, tol=10)])
    cfg = C.Config([C.Profile("p", "p", {"up": {"click": {"type": "key", "keys": ["f24"]}}})], "p", devices=[d])
    be = linux.LinuxBackend(include_virtual=True)
    eng = Engine(cfg, be)
    eng.wants = lambda dev: dev.name == name   # never touch real devices
    eng.start()
    try:
        out = evdev.InputDevice(be._ui.device.path)
        out.grab()
        for _ in range(2):  # second round checks reconnection
            fake = evdev.UInput({1: [0x110], 2: [0, 1]}, name=name)
            assert wait(lambda: any(x.captured and x.name == name for x in eng.devices))
            fake.write(1, 0x110, 1); fake.syn()
            fake.write(2, 1, 200); fake.syn()
            fake.write(1, 0x110, 0); fake.syn()
            got = []
            def seen():
                try:
                    got.extend(e for e in out.read() if e.type == 1)
                except BlockingIOError:
                    pass
                return len(got) >= 2
            assert wait(seen)
            assert [(e.code, e.value) for e in got] == [(194, 1), (194, 0)]
            fake.close()
            assert wait(lambda: not any(x.name == name for x in eng.devices))
        assert be._thread.is_alive()
        out.close()
    finally:
        eng.stop()
