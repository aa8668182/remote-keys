"""Windows backend.

Preferred: an Interception-compatible filter driver captures only the remote.
Fallback (opt-in, experimental): Raw Input plus low-level hooks.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..core import events as ev
from ..core import keys
from ..core.config import config_dir
from ..core.events import InputEvent
from .base import Backend, Check, DeviceInfo

log = logging.getLogger(__name__)

DRIVER_URL = "https://github.com/oblitum/Interception/releases"
_USB = re.compile(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})", re.I)
_BT = re.compile(r"vid&([0-9a-f]{4})?([0-9a-f]{4})_pid&([0-9a-f]{4})", re.I)
_BT_SHORT = re.compile(r"vid&[0-9a-f]{2}([0-9a-f]{4})_pid&([0-9a-f]{4})", re.I)
_ADDR = re.compile(r"_([0-9a-f]{12})(?:&|_|#|\\|$)", re.I)


def parse_hwid(path: str) -> str:
    """Extract 'vvvv:pppp' from USB, Bluetooth or BLE HID identifiers."""
    m = _USB.search(path)
    if m:
        return f"{m[1]}:{m[2]}".lower()
    m = _BT.search(path)
    if m:
        return f"{m[2]}:{m[3]}".lower()
    m = _BT_SHORT.search(path)
    if m:
        return f"{m[1]}:{m[2]}".lower()
    return ""


def group_key(path: str) -> str:
    """Collections of one physical device share this key."""
    m = _ADDR.search(path)
    hwid = parse_hwid(path)
    return f"{hwid}/{m[1].lower()}" if m else (hwid or path.lower())


def instance_id(path: str) -> str:
    """\\\\?\\HID#VID_1&PID_2#7&abc&0#{guid} -> HID\\VID_1&PID_2\\7&abc&0"""
    p = path[4:] if path.startswith(("\\\\?\\", "\\??\\")) else path
    parts = p.split("#")
    return "\\".join(parts[:3])


_BUTTONS = ((0x01, "left", 1), (0x02, "left", 0), (0x04, "right", 1), (0x08, "right", 0),
            (0x10, "middle", 1), (0x20, "middle", 0))


def mouse_events(t, buttons, absolute, x, y, wheel=0) -> list[InputEvent]:
    """Mouse class flags are identical for Interception and Raw Input."""
    out = []
    # Presses go before movement in the same report, releases after it.
    out += [InputEvent(t, ev.BTN, n, 1) for bit, n, v in _BUTTONS if v and buttons & bit]
    if absolute:
        out += [InputEvent(t, ev.ABS, "x", x), InputEvent(t, ev.ABS, "y", y)]
    else:
        if x:
            out.append(InputEvent(t, ev.REL, "x", x))
        if y:
            out.append(InputEvent(t, ev.REL, "y", y))
    if buttons & 0x400:
        out.append(InputEvent(t, ev.REL, "wheel", round(wheel / 120)))
    if buttons & 0x800:
        out.append(InputEvent(t, ev.REL, "hwheel", round(wheel / 120)))
    out += [InputEvent(t, ev.BTN, n, 0) for bit, n, v in _BUTTONS if not v and buttons & bit]
    if out:
        out.append(InputEvent(t, ev.SYN))
    return out


def key_events(t, name, down) -> list[InputEvent]:
    return [InputEvent(t, ev.KEY, name, 1 if down else 0), InputEvent(t, ev.SYN)]


class UsageTracker:
    """Diff successive sets of pressed HID usages into key events."""

    def __init__(self):
        self.down: set[str] = set()

    def update(self, t, now: set[str]) -> list[InputEvent]:
        out = []
        for n in sorted(self.down - now):
            out += key_events(t, n, False)
        for n in sorted(now - self.down):
            out += key_events(t, n, True)
        self.down = set(now)
        return out


class Suppressor:
    """Best-effort correlation between Raw Input and global hooks."""

    def __init__(self, window=0.12, clock=time.monotonic):
        self.window, self.clock = window, clock
        self.mouse_until = 0.0
        self.mouse_held = False
        self.held_since = 0.0
        self.keys: dict[int, float] = {}

    def saw_mouse(self, events):
        now = self.clock()
        self.mouse_until = now + self.window
        for e in events:
            if e.kind == ev.BTN and e.code == "left":
                self.mouse_held, self.held_since = bool(e.value), now

    def block_mouse(self) -> bool:
        now = self.clock()
        # Never hold the real mouse hostage for long if a release was missed.
        return now < self.mouse_until or (self.mouse_held and now - self.held_since < 1.5)

    def saw_key(self, vk):
        self.keys[vk] = self.clock() + self.window

    def block_key(self, vk) -> bool:
        return self.clock() < self.keys.get(vk, 0.0)

    def clear(self):
        self.mouse_until, self.mouse_held = 0.0, False
        self.keys.clear()


# ---- Interception ---------------------------------------------------
class MouseStroke(ctypes.Structure):
    _fields_ = [("state", ctypes.c_ushort), ("flags", ctypes.c_ushort), ("rolling", ctypes.c_short),
                ("x", ctypes.c_int), ("y", ctypes.c_int), ("information", ctypes.c_uint)]


class KeyStroke(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("state", ctypes.c_ushort),
                ("information", ctypes.c_uint), ("_pad", ctypes.c_byte * 12)]


def find_interception(configured: str = "") -> str | None:
    cands = [configured] if configured else []
    cands += [str(config_dir() / "interception.dll"),
              str(Path(sys.executable).parent / "interception.dll")]
    arch = "x64" if ctypes.sizeof(ctypes.c_void_p) == 8 else "x86"
    for root in (os.environ.get("ProgramFiles"), "C:\\"):
        if root:
            cands.append(os.path.join(root, "Interception", "library", arch, "interception.dll"))
    return next((c for c in cands if c and os.path.isfile(c)), None)


class Interception:
    def __init__(self, dll):
        self.dll = dll
        P, I, U = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint
        self._pred_t = ctypes.CFUNCTYPE(I, I)
        for fn, res, args in (
            ("create_context", P, []), ("destroy_context", None, [P]),
            ("set_filter", None, [P, self._pred_t, ctypes.c_ushort]),
            ("wait_with_timeout", I, [P, ctypes.c_ulong]),
            ("receive", I, [P, I, P, U]), ("send", I, [P, I, P, U]),
            ("get_hardware_id", U, [P, I, P, U]),
        ):
            f = getattr(dll, "interception_" + fn)
            f.restype, f.argtypes = res, args
        self.ctx = dll.interception_create_context()
        if not self.ctx:
            raise OSError("Interception 驱动未安装或未加载")

    def hardware_id(self, dev: int) -> str:
        buf = ctypes.create_unicode_buffer(500)
        n = self.dll.interception_get_hardware_id(self.ctx, dev, buf, ctypes.sizeof(buf))
        return buf.value if 0 < n < ctypes.sizeof(buf) else ""

    def set_filter(self, devs: set[int], on: bool):
        if devs:
            pred = self._pred_t(lambda d: 1 if d in devs else 0)
            self.dll.interception_set_filter(self.ctx, pred, 0xFFFF if on else 0)

    def receive(self, timeout_ms=200):
        dev = self.dll.interception_wait_with_timeout(self.ctx, timeout_ms)
        if dev <= 0:
            return None
        s = MouseStroke() if dev > 10 else KeyStroke()
        if self.dll.interception_receive(self.ctx, dev, ctypes.byref(s), 1) <= 0:
            return None
        return dev, s

    def forward(self, dev, s):
        self.dll.interception_send(self.ctx, dev, ctypes.byref(s), 1)

    def close(self):
        if self.ctx:
            self.dll.interception_destroy_context(self.ctx)
            self.ctx = None


@dataclass
class RawDevice:
    handle: int
    path: str
    kind: str          # mouse | keyboard | consumer | touch
    name: str = ""
    battery: int | None = None


class WindowsBackend(Backend):
    name = "windows"

    def __init__(self, settings=None, api=None, interception=None):
        super().__init__(settings)
        if api is None:
            from .win32api import Win32Api
            api = Win32Api()
        self.api = api
        self.icp = interception
        self.icp_error = ""
        self.driverless = bool(getattr(settings, "windows_driverless", False))
        self.sup = Suppressor()
        self.raw: dict[int, RawDevice] = {}
        self.captured: set[str] = set()
        self.filtered: dict[int, str] = {}   # interception id -> group key
        self.trackers: dict[int, UsageTracker] = {}
        self.touch_down: dict[int, bool] = {}
        self.batteries: dict[str, int] = {}
        self._lock = threading.RLock()
        self._dirty = threading.Event()
        self._running = False
        self._thread = None
        self._last = None

    # ---- lifecycle
    def start(self, listener):
        super().start(listener)
        if self.icp is None:
            path = find_interception(getattr(self.settings, "interception_dll", ""))
            if path:
                try:
                    self.icp = Interception(ctypes.CDLL(path))
                except (OSError, AttributeError) as err:
                    self.icp_error = str(err)
            else:
                self.icp_error = "未找到 interception.dll"
        self._running = True
        self.api.start(self)
        self._thread = threading.Thread(target=self._loop, name="windows-input", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        self._dirty.set()
        if self._thread:
            self._thread.join(3)
            self._thread = None
        self.api.stop()
        if self.icp:
            self.icp.close()
            self.icp = None

    def refresh(self):
        self._dirty.set()

    @property
    def active(self) -> bool:
        return self.icp is not None or self.driverless

    def _loop(self):
        last = 0.0
        while self._running:
            try:
                if self._dirty.is_set() or time.monotonic() - last > 2:
                    self._dirty.clear()
                    self.rescan()
                    last = time.monotonic()
                if self.icp:
                    self.poll_interception()
                else:
                    self._dirty.wait(2)
            except Exception:
                log.exception("windows input loop")
                time.sleep(1)

    def rescan(self):
        raw = {d.handle: d for d in self.api.list_devices()}
        groups: dict[str, DeviceInfo] = {}
        for d in raw.values():
            g = group_key(d.path)
            hwid = parse_hwid(d.path)
            if not hwid:
                continue
            prev = groups.get(g)
            if prev is None or (d.name and prev.name == hwid):
                groups[g] = DeviceInfo(g, d.name or hwid, hwid)
            if d.battery is not None:
                self.batteries[g] = d.battery
        wanted = {g for g, info in groups.items() if self.listener.wants(info)}
        captured = wanted if self.active else set()

        if self.icp:
            by_hwid = {groups[g].hwid: g for g in captured}
            new = {}
            for dev in range(1, 21):
                hid = self.icp.hardware_id(dev)
                if not hid:
                    continue
                g = group_key(hid)
                g = g if g in captured else by_hwid.get(parse_hwid(hid))
                if g:
                    new[dev] = g
            self.icp.set_filter(set(self.filtered) - set(new), False)
            self.icp.set_filter(set(new) - set(self.filtered), True)
            self.filtered = new

        with self._lock:
            self.raw = raw
            if captured != self.captured:
                self.sup.clear()
                self.trackers.clear()
            self.captured = captured
        mode = "驱动拦截" if self.icp else "免驱动模式（实验性）"
        infos = []
        for g, info in groups.items():
            err = "需要安装 Interception 驱动，或在设置中开启免驱动模式" if g in wanted and not self.active else ""
            infos.append(DeviceInfo(g, info.name, info.hwid, g in captured, mode if g in captured else "", err))
        if infos != self._last:
            self._last = infos
            self.listener.on_devices(infos)

    def _emit(self, g, events):
        for e in events:
            self.listener.on_event(g, e)

    def poll_interception(self, timeout=200):
        got = self.icp.receive(timeout)
        if not got:
            return
        dev, s = got
        g = self.filtered.get(dev)
        if g is None:
            self.icp.forward(dev, s)
            return
        t = time.monotonic()
        if dev > 10:
            self._emit(g, mouse_events(t, s.state, s.flags & 1, s.x, s.y, s.rolling))
        else:
            vk = self.api.scan_to_vk(s.code, bool(s.state & 2))
            self._emit(g, key_events(t, keys.from_win(vk), not s.state & 1))

    # ---- callbacks from the Raw Input thread
    def _target(self, handle):
        d = self.raw.get(handle)
        if d:
            g = group_key(d.path)
            if g in self.captured:
                return g
        return None

    def on_raw_mouse(self, handle, buttons, absolute, x, y, wheel):
        if self.icp:
            return
        g = self._target(handle)
        if g:
            evs = mouse_events(time.monotonic(), buttons, absolute, x, y, wheel)
            self.sup.saw_mouse(evs)
            self._emit(g, evs)
        elif not self.sup.mouse_held:
            self.sup.mouse_until = 0.0

    def on_raw_key(self, handle, vk, down):
        if self.icp:
            return
        g = self._target(handle)
        if g:
            self.sup.saw_key(vk)
            self._emit(g, key_events(time.monotonic(), keys.from_win(vk), down))

    def on_raw_consumer(self, handle, usages: set[int]):
        g = self._target(handle)
        if not g:
            return
        evs = self.trackers.setdefault(handle, UsageTracker()).update(
            time.monotonic(), {keys.consumer_name(u) for u in usages})
        for e in evs:
            k = keys.get(e.code)
            if k and k.win:
                self.sup.saw_key(k.win)
        self._emit(g, evs)

    def on_raw_touch(self, handle, down: bool, x: int, y: int):
        g = self._target(handle)
        if not g:
            return
        t = time.monotonic()
        evs = [InputEvent(t, ev.ABS, "x", x), InputEvent(t, ev.ABS, "y", y)]
        if down != self.touch_down.get(handle, False):
            self.touch_down[handle] = down
            evs.append(InputEvent(t, ev.BTN, "touch", int(down)))
        elif not down:
            return
        self._emit(g, evs + [InputEvent(t, ev.SYN)])

    def wants_handle(self, handle) -> bool:
        return self._target(handle) is not None

    def hook_mouse(self) -> bool:
        return bool(self.captured) and not self.icp and self.sup.block_mouse()

    def hook_key(self, vk) -> bool:
        return bool(self.captured) and self.sup.block_key(vk)

    # ---- status and output
    def checks(self):
        if self.icp:
            return [Check("Interception 驱动", True, "已加载，仅拦截遥控器")]
        out = [Check("Interception 驱动", False,
                     f"{self.icp_error}。安装驱动后，在设置中选择 interception.dll 并重启程序",
                     "下载驱动", DRIVER_URL)]
        if self.driverless:
            out.append(Check("免驱动模式", True, "实验性功能，可能漏出个别点击或按键"))
        return out

    def battery(self, dev):
        return self.batteries.get(dev.key)

    def send_keys(self, names):
        vks = [keys.get(n).win for n in names]
        for vk in vks:
            self.api.send_key(vk, True)
        time.sleep(0.02)
        for vk in reversed(vks):
            self.api.send_key(vk, False)

    def scroll(self, dx, dy):
        self.api.send_wheel(dx * 120, dy * 120)
