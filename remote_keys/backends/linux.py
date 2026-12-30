"""Linux backend: evdev exclusive grab for input, uinput for output."""
from __future__ import annotations

import ctypes
import errno
import logging
import os
import select
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..core import events as ev
from ..core import keys
from ..core.events import InputEvent
from .base import Backend, Check, DeviceInfo

log = logging.getLogger(__name__)

EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3
REL_MAP = {0: "x", 1: "y", 8: "wheel", 6: "hwheel"}
ABS_MAP = {0: "x", 1: "y", 0x35: "x", 0x36: "y"}
BTN_MAP = {0x110: "left", 0x111: "right", 0x112: "middle", 0x14A: "touch"}
VIRTUAL_NAME = "RemoteKeys Virtual Input"
SUFFIXES = (" Consumer Control", " System Control", " Keyboard", " Mouse", " Touchpad")


def translate(t: float, etype: int, code: int, value: int) -> InputEvent | None:
    if etype == EV_SYN:
        return InputEvent(t, ev.SYN) if code == 0 else None
    if etype == EV_REL:
        return InputEvent(t, ev.REL, REL_MAP[code], value) if code in REL_MAP else None
    if etype == EV_ABS:
        return InputEvent(t, ev.ABS, ABS_MAP[code], value) if code in ABS_MAP else None
    if etype == EV_KEY:
        if code in BTN_MAP:
            return InputEvent(t, ev.BTN, BTN_MAP[code], value)
        if 0x140 <= code <= 0x14F:  # tool / finger contact bits on touch devices
            return None
        return InputEvent(t, ev.KEY, keys.from_linux(code), value)
    return None


def base_name(name: str) -> str:
    for s in SUFFIXES:
        if name.endswith(s) and len(name) > len(s):
            return name[: -len(s)]
    return name


def _read(p: Path) -> str:
    try:
        return p.read_text(errors="replace").strip()
    except OSError:
        return ""


@dataclass
class Group:
    key: str
    name: str
    hwid: str
    uniq: str
    nodes: list[str] = field(default_factory=list)
    handles: dict = field(default_factory=dict)
    error: str = ""


def scan(sys_root: Path = Path("/sys/class/input"), dev_root: str = "/dev/input",
         include_virtual: bool = False) -> dict[str, Group]:
    """Group evdev nodes that belong to the same physical device."""
    groups: dict[str, Group] = {}
    for node in sorted(sys_root.glob("event*")):
        d = node / "device"
        name = _read(d / "name")
        if not name or name.startswith(VIRTUAL_NAME):
            continue
        real = os.path.realpath(d)
        parent = os.path.realpath(d / "device") if (d / "device").exists() else ""
        virtual = "/devices/virtual/input/" in real or not parent
        if virtual and not include_virtual:
            continue
        bus = _read(d / "id" / "bustype")
        # Only USB and Bluetooth devices are plausible remotes.
        if not include_virtual and bus not in ("0003", "0005"):
            continue
        key = real if virtual else parent
        g = groups.get(key)
        if g is None:
            hwid = f"{_read(d / 'id' / 'vendor')}:{_read(d / 'id' / 'product')}".lower()
            g = groups[key] = Group(key, base_name(name), hwid, _read(d / "uniq"))
        elif len(base_name(name)) < len(g.name):
            g.name = base_name(name)
        g.nodes.append(f"{dev_root}/{node.name}")
    return groups


class LinuxBackend(Backend):
    name = "linux-evdev"

    def __init__(self, settings=None, include_virtual: bool = False):
        super().__init__(settings)
        self.include_virtual = include_virtual
        self.groups: dict[str, Group] = {}
        self._ui = None
        self._wheel = None
        self._ui_error = ""
        self._wake_r, self._wake_w = os.pipe()
        self._running = False
        self._thread = None
        self._last: list[DeviceInfo] | None = None

    # ---- lifecycle
    def start(self, listener):
        super().start(listener)
        self._open_output()
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="linux-input", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        self.refresh()
        if self._thread:
            self._thread.join(3)
            self._thread = None
        for u in (self._ui, self._wheel):
            if u:
                u.close()
        self._ui = self._wheel = None

    def refresh(self):
        os.write(self._wake_w, b"x")

    def _inotify(self) -> int | None:
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if fd < 0:
                return None
            # IN_ATTRIB | IN_CREATE | IN_DELETE: udev applies permissions after creation.
            libc.inotify_add_watch(fd, b"/dev/input", 0x004 | 0x100 | 0x200)
            return fd
        except (OSError, AttributeError):
            return None

    def _loop(self):
        ino = self._inotify()
        self._rescan()
        last_scan = time.monotonic()
        try:
            while self._running:
                handles = {h.fd: (g, h) for g in self.groups.values() for h in g.handles.values()}
                watch = [self._wake_r, *handles] + ([ino] if ino is not None else [])
                ready, _, _ = select.select(watch, [], [], 2.0)
                rescan = time.monotonic() - last_scan > 5 or (ino is None and not ready)
                for fd in ready:
                    if fd == self._wake_r or fd == ino:
                        os.read(fd, 4096)
                        rescan = True
                        continue
                    g, h = handles[fd]
                    try:
                        batch = list(h.read())  # read() is lazy; errors surface here
                    except BlockingIOError:
                        continue
                    except OSError:
                        self._release(g)
                        self.groups.pop(g.key, None)
                        rescan = True
                        break
                    now = time.monotonic()
                    events = []
                    for e in batch:
                        out = translate(now, e.type, e.code, e.value)
                        if out:
                            events.append(out)
                    if events:
                        self.listener.on_events(g.key, events)
                if rescan and self._running:
                    self._rescan()
                    last_scan = time.monotonic()
        finally:
            for g in self.groups.values():
                self._release(g)
            self.groups.clear()
            if ino is not None:
                os.close(ino)

    def _rescan(self):
        found = scan(include_virtual=self.include_virtual)
        for key in list(self.groups):
            if key not in found or found[key].nodes != self.groups[key].nodes:
                self._release(self.groups.pop(key))
        for key, g in found.items():
            g = self.groups.setdefault(key, g)
            want = self.listener.wants(DeviceInfo(g.key, g.name, g.hwid))
            if want and not g.handles:
                self._grab(g)
            elif not want:
                self._release(g)
                g.error = ""
        infos = [DeviceInfo(g.key, g.name, g.hwid, bool(g.handles),
                            "独占接管" if g.handles else "", g.error)
                 for g in self.groups.values()]
        if infos != self._last:
            self._last = infos
            self.listener.on_devices(infos)

    def _grab(self, g: Group):
        import evdev
        try:
            for node in g.nodes:
                h = evdev.InputDevice(node)
                g.handles[node] = h
                h.grab()
            g.error = ""
        except OSError as err:
            self._release(g)
            if err.errno == errno.EBUSY:
                g.error = "设备已被其他程序占用，请先关闭其他遥控映射工具"
            elif err.errno in (errno.EACCES, errno.EPERM):
                g.error = "没有读取该设备的权限，请安装 udev 规则"
            else:
                g.error = f"接管失败：{err.strerror}"

    def _release(self, g: Group):
        for h in g.handles.values():
            try:
                h.close()  # closing also drops the grab
            except OSError:
                pass
        g.handles.clear()

    # ---- status
    def checks(self):
        out = []
        ok = os.access("/dev/uinput", os.W_OK)
        out.append(Check("虚拟键盘（/dev/uinput）", ok and not self._ui_error,
                         "可用" if ok else "缺少写权限，请运行 packaging/linux/install-udev.sh"))
        nodes = [n for g in scan().values() for n in g.nodes
                 if self.listener and self.listener.wants(DeviceInfo(g.key, g.name, g.hwid))]
        if nodes:
            readable = all(os.access(n, os.R_OK) for n in nodes)
            out.append(Check("读取遥控器", readable,
                             "可用" if readable else "缺少读权限，请运行 packaging/linux/install-udev.sh"))
        else:
            out.append(Check("读取遥控器", True, "连接遥控器后检查"))
        return out

    def battery(self, dev):
        g = self.groups.get(dev.key)
        if not g:
            return None
        for ps in Path("/sys/class/power_supply").glob("*"):
            real = os.path.realpath(ps)
            if real.startswith(g.key + "/") or (g.uniq and g.uniq.lower() in ps.name.lower()):
                cap = _read(ps / "capacity")
                if cap.isdigit():
                    return int(cap)
        return None

    # ---- output
    def _open_output(self):
        import evdev
        try:
            self._ui = evdev.UInput({EV_KEY: sorted({k.linux for k in keys.all_keys()})},
                                    name=VIRTUAL_NAME)
            # A separate pointer device keeps libinput from reclassifying the keyboard.
            self._wheel = evdev.UInput({EV_KEY: [0x110, 0x111], EV_REL: [0, 1, 6, 8]},
                                       name=VIRTUAL_NAME + " Wheel")
            self._ui_error = ""
        except Exception as err:
            self._ui_error = str(err)
            log.warning("uinput unavailable: %s", err)

    def send_keys(self, names):
        if not self._ui:
            raise RuntimeError("虚拟键盘不可用，请检查 /dev/uinput 权限")
        codes = [keys.get(n).linux for n in names]
        for c in codes:
            self._ui.write(EV_KEY, c, 1)
        self._ui.syn()
        time.sleep(0.02)
        for c in reversed(codes):
            self._ui.write(EV_KEY, c, 0)
        self._ui.syn()

    def scroll(self, dx, dy):
        if not self._wheel:
            raise RuntimeError("虚拟滚轮不可用，请检查 /dev/uinput 权限")
        if dy:
            self._wheel.write(EV_REL, 8, dy)
        if dx:
            self._wheel.write(EV_REL, 6, dx)
        self._wheel.syn()
