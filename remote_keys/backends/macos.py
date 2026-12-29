"""macOS backend: IOHIDManager for input, CGEvent for output."""
from __future__ import annotations

import logging
import threading
import time

from ..core import events as ev
from ..core import keys
from ..core.events import InputEvent
from .base import Backend, Check, DeviceInfo

log = logging.getLogger(__name__)

PRIVACY = "x-apple.systempreferences:com.apple.preference.security?Privacy_"
MOD_FLAGS = {"shift": 0x20000, "rshift": 0x20000, "ctrl": 0x40000, "rctrl": 0x40000,
             "alt": 0x80000, "ralt": 0x80000, "meta": 0x100000, "rmeta": 0x100000}
# Arrow and function keys carry these flags on real Apple keyboards.
FN_KEYS = {"up", "down", "left", "right", "home", "end", "pageup", "pagedown", "delete"}
MOUSE_TAP_TYPES = (1, 2, 3, 4, 5, 6, 7, 22, 25, 26, 27)


class HidTranslator:
    """Convert (usage page, usage, value) triples of one report into events."""

    def __init__(self):
        self.down: set[str] = set()

    def translate(self, t, values) -> list[InputEvent]:
        out: list[InputEvent] = []
        for page, usage, value, relative in values:
            if page == 0x01:
                if usage in (0x30, 0x31):
                    axis = "x" if usage == 0x30 else "y"
                    if relative:
                        if value:
                            out.append(InputEvent(t, ev.REL, axis, value))
                    else:
                        out.append(InputEvent(t, ev.ABS, axis, value))
                elif usage == 0x38 and value:
                    out.append(InputEvent(t, ev.REL, "wheel", value))
            elif page == 0x09 and usage in (1, 2, 3):
                self._edge(out, t, ev.BTN, ("left", "right", "middle")[usage - 1], value)
            elif page == 0x0D and usage == 0x42:
                self._edge(out, t, ev.BTN, "touch", value)
            elif page == 0x0C:
                if usage == 0x238:
                    if value:
                        out.append(InputEvent(t, ev.REL, "hwheel", value))
                elif 0 < usage < 0xFFFF:
                    self._edge(out, t, ev.KEY, keys.consumer_name(usage), value)
            elif page == 0x07 and 0x03 < usage < 0xE8:
                self._edge(out, t, ev.KEY, keys.hid_key_name(usage), value)
        if out:
            out.append(InputEvent(t, ev.SYN))
        return out

    def _edge(self, out, t, kind, code, value):
        ident = f"{kind}:{code}"
        on = bool(value)
        if on != (ident in self.down):
            (self.down.add if on else self.down.discard)(ident)
            out.append(InputEvent(t, kind, code, int(on)))


class MacBackend(Backend):
    name = "macos-iohid"

    def __init__(self, settings=None, api=None):
        super().__init__(settings)
        if api is None:
            from .macapi import MacApi
            api = MacApi()
        self.api = api
        self.devices: dict[str, dict] = {}
        self._lock = threading.RLock()
        self._tap_until = 0.0
        self._tap_held = False
        self._last = None

    def start(self, listener):
        super().start(listener)
        self.api.start(self)

    def stop(self):
        self.api.stop()
        with self._lock:
            self.devices.clear()

    def refresh(self):
        self.api.call_soon(self.reconcile)

    # ---- called on the IOHID run loop thread
    def attached(self, key, name, vid, pid, ref):
        with self._lock:
            self.devices[key] = {"name": name or "未知设备", "hwid": f"{vid:04x}:{pid:04x}", "ref": ref,
                                 "mode": "", "error": "", "tr": HidTranslator()}
        self.reconcile()

    def detached(self, key):
        with self._lock:
            self.devices.pop(key, None)
        self.reconcile()

    def reconcile(self):
        with self._lock:
            for key, d in self.devices.items():
                want = self.listener.wants(DeviceInfo(key, d["name"], d["hwid"]))
                if want and not d["mode"]:
                    if self.api.open(d["ref"], key, seize=True):
                        d["mode"], d["error"] = "独占接管", ""
                    elif self.api.open(d["ref"], key, seize=False):
                        d["mode"] = "共享读取"
                        d["error"] = "无法独占设备，原始鼠标动作可能漏出"
                        self.api.enable_tap()
                    else:
                        d["error"] = "无法打开设备，请授予“输入监控”权限后重启程序"
                    d["tr"] = HidTranslator()
                elif not want and d["mode"]:
                    self.api.close(d["ref"], d["mode"] == "独占接管")
                    d["mode"], d["error"] = "", ""
                elif not want:
                    d["error"] = ""
            infos = [DeviceInfo(k, d["name"], d["hwid"], bool(d["mode"]), d["mode"], d["error"])
                     for k, d in self.devices.items()]
        if infos != self._last:
            self._last = infos
            self.listener.on_devices(infos)

    def report(self, key, values):
        d = self.devices.get(key)
        if not d or not d["mode"]:
            return
        t = time.monotonic()
        evs = d["tr"].translate(t, values)
        if d["mode"] == "共享读取" and evs:
            self._tap_until = t + 0.1
            self._tap_held = "btn:left" in d["tr"].down
        for e in evs:
            self.listener.on_event(key, e)

    def should_block(self, etype) -> bool:
        if etype not in MOUSE_TAP_TYPES:
            return False
        now = time.monotonic()
        return now < self._tap_until or (self._tap_held and now < self._tap_until + 1.0)

    # ---- status
    def checks(self):
        listen, post = self.api.can_listen(), self.api.can_post()
        return [
            Check("输入监控", listen, "已授权" if listen else "用于读取遥控器，授权后请重启程序",
                  "打开系统设置", PRIVACY + "ListenEvent"),
            Check("辅助功能", post, "已授权" if post else "用于发送按键",
                  "打开系统设置", PRIVACY + "Accessibility"),
        ]

    def battery(self, dev):
        d = self.devices.get(dev.key)
        return self.api.battery(d["ref"]) if d else None

    # ---- output
    def send_keys(self, names):
        seq = []
        for n in names:
            k = keys.get(n)
            if k.mac is None and k.mac_media is None:
                raise ValueError(f"macOS 不支持按键 {k.label}")
            seq.append(k)
        flags = 0
        for k in seq:
            flags |= MOD_FLAGS.get(k.name, 0)
            self._post(k, True, flags)
        time.sleep(0.02)
        for k in reversed(seq):
            flags &= ~MOD_FLAGS.get(k.name, 0)
            self._post(k, False, flags)

    def _post(self, k, down, flags):
        if k.mac_media is not None:
            self.api.post_media(k.mac_media, down)
            return
        if k.name in FN_KEYS:
            flags |= 0x800000 | (0x200000 if k.name in ("up", "down", "left", "right") else 0)
        elif k.name[0] == "f" and k.name[1:].isdigit():
            flags |= 0x800000
        self.api.post_key(k.mac, down, flags)

    def scroll(self, dx, dy):
        # Quartz: positive horizontal means scrolling left.
        self.api.post_scroll(dy, -dx)
