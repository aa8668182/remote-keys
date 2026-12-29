"""Thin ctypes layer over IOKit, CoreGraphics and AppKit."""
from __future__ import annotations

import ctypes as C
import logging
import queue
import threading

log = logging.getLogger(__name__)
P, I32, U32, I64, U64, LONG = C.c_void_p, C.c_int32, C.c_uint32, C.c_int64, C.c_uint64, C.c_long
UTF8 = 0x08000100
SEIZE = 1
MARK = 0x524B4559

DEV_CB = C.CFUNCTYPE(None, P, I32, P, P)
VAL_CB = C.CFUNCTYPE(None, P, I32, P, P)
TAP_CB = C.CFUNCTYPE(P, P, U32, P, P)


class CGPoint(C.Structure):
    _fields_ = [("x", C.c_double), ("y", C.c_double)]


def _lib(name, table):
    lib = C.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")
    for fn, res, args in table:
        f = getattr(lib, fn)
        f.restype, f.argtypes = res, args
    return lib


class MacApi:
    def __init__(self):
        B = C.c_bool
        self.cf = _lib("CoreFoundation", [
            ("CFStringCreateWithCString", P, [P, C.c_char_p, U32]),
            ("CFStringGetCString", B, [P, C.c_char_p, LONG, U32]),
            ("CFNumberGetValue", B, [P, LONG, P]),
            ("CFGetTypeID", C.c_ulong, [P]), ("CFStringGetTypeID", C.c_ulong, []),
            ("CFNumberGetTypeID", C.c_ulong, []),
            ("CFRetain", P, [P]), ("CFRelease", None, [P]),
            ("CFRunLoopGetCurrent", P, []),
            ("CFRunLoopRunInMode", I32, [P, C.c_double, B]),
            ("CFRunLoopAddSource", None, [P, P, P]), ("CFRunLoopWakeUp", None, [P]),
            ("CFMachPortCreateRunLoopSource", P, [P, P, LONG]),
        ])
        self.io = _lib("IOKit", [
            ("IOHIDManagerCreate", P, [P, U32]),
            ("IOHIDManagerSetDeviceMatching", None, [P, P]),
            ("IOHIDManagerRegisterDeviceMatchingCallback", None, [P, DEV_CB, P]),
            ("IOHIDManagerRegisterDeviceRemovalCallback", None, [P, DEV_CB, P]),
            ("IOHIDManagerScheduleWithRunLoop", None, [P, P, P]),
            ("IOHIDDeviceOpen", I32, [P, U32]), ("IOHIDDeviceClose", I32, [P, U32]),
            ("IOHIDDeviceGetProperty", P, [P, P]),
            ("IOHIDDeviceRegisterInputValueCallback", None, [P, P, P]),
            ("IOHIDDeviceScheduleWithRunLoop", None, [P, P, P]),
            ("IOHIDDeviceUnscheduleFromRunLoop", None, [P, P, P]),
            ("IOHIDValueGetElement", P, [P]), ("IOHIDValueGetIntegerValue", LONG, [P]),
            ("IOHIDValueGetTimeStamp", U64, [P]), ("IOHIDValueGetLength", LONG, [P]),
            ("IOHIDElementGetUsagePage", U32, [P]), ("IOHIDElementGetUsage", U32, [P]),
            ("IOHIDElementIsRelative", B, [P]), ("IOHIDElementGetDevice", P, [P]),
            ("IOHIDCheckAccess", U32, [U32]), ("IOHIDRequestAccess", B, [U32]),
        ])
        self.cg = _lib("CoreGraphics", [
            ("CGEventCreateKeyboardEvent", P, [P, C.c_uint16, B]),
            ("CGEventCreateScrollWheelEvent2", P, [P, U32, U32, I32, I32, I32]),
            ("CGEventSetFlags", None, [P, U64]),
            ("CGEventSetIntegerValueField", None, [P, U32, I64]),
            ("CGEventGetIntegerValueField", I64, [P, U32]),
            ("CGEventPost", None, [U32, P]),
            ("CGEventTapCreate", P, [U32, U32, U32, U64, TAP_CB, P]),
            ("CGEventTapEnable", None, [P, B]),
            ("CGPreflightPostEventAccess", B, []), ("CGRequestPostEventAccess", B, []),
        ])
        self.mode = P.in_dll(self.cf, "kCFRunLoopDefaultMode").value
        self._strs: dict[str, int] = {}
        self._refs: dict[int, str] = {}
        self._pending: dict[str, list] = {}
        self._stamps: dict[str, int] = {}
        self._calls: queue.Queue = queue.Queue()
        self._on_add = DEV_CB(self._added)
        self._on_del = DEV_CB(self._removed)
        self._on_val = VAL_CB(self._value)
        self._on_tap = TAP_CB(self._tapped)
        self._tap = None
        self._loop = None
        self._running = False
        self._thread = None
        self._objc = None

    # ---- helpers
    def _s(self, text):
        if text not in self._strs:
            self._strs[text] = self.cf.CFStringCreateWithCString(None, text.encode(), UTF8)
        return self._strs[text]

    def _prop(self, dev, name):
        v = self.io.IOHIDDeviceGetProperty(dev, self._s(name))
        if not v:
            return None
        tid = self.cf.CFGetTypeID(v)
        if tid == self.cf.CFStringGetTypeID():
            buf = C.create_string_buffer(512)
            return buf.value.decode("utf-8", "replace") if self.cf.CFStringGetCString(v, buf, 512, UTF8) else None
        if tid == self.cf.CFNumberGetTypeID():
            n = I64(0)
            self.cf.CFNumberGetValue(v, 4, C.byref(n))
            return n.value
        return None

    # ---- run loop
    def start(self, backend):
        self.backend = backend
        if not self.can_listen():
            self.io.IOHIDRequestAccess(1)
        if not self.can_post():
            self.cg.CGRequestPostEventAccess()
        self._running = True
        self._thread = threading.Thread(target=self._run, name="iohid", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._loop:
            self.cf.CFRunLoopWakeUp(self._loop)
        if self._thread:
            self._thread.join(3)

    def call_soon(self, fn):
        self._calls.put(fn)
        if self._loop:
            self.cf.CFRunLoopWakeUp(self._loop)

    def _run(self):
        self._loop = self.cf.CFRunLoopGetCurrent()
        mgr = self.io.IOHIDManagerCreate(None, 0)
        self.io.IOHIDManagerSetDeviceMatching(mgr, None)
        self.io.IOHIDManagerRegisterDeviceMatchingCallback(mgr, self._on_add, None)
        self.io.IOHIDManagerRegisterDeviceRemovalCallback(mgr, self._on_del, None)
        self.io.IOHIDManagerScheduleWithRunLoop(mgr, self._loop, self.mode)
        while self._running:
            while not self._calls.empty():
                try:
                    self._calls.get_nowait()()
                except Exception:
                    log.exception("iohid call")
            # Values of one HID report arrive back to back; flush once the loop is idle.
            r = self.cf.CFRunLoopRunInMode(self.mode, 0.0 if self._pending else 0.25, True)
            if r != 4:  # kCFRunLoopRunHandledSource
                self._flush()
                if r == 1:
                    threading.Event().wait(0.25)
        for d in list(self.backend.devices.values()):
            if d["mode"]:
                self.close(d["ref"], d["mode"] == "独占接管")
        self._loop = None

    def _added(self, _ctx, _res, _sender, dev):
        try:
            transport = self._prop(dev, "Transport") or ""
            if not (transport.startswith("Bluetooth") or transport == "USB"):
                return
            key = str(dev)
            self.cf.CFRetain(dev)
            self._refs[dev] = key
            self.backend.attached(key, self._prop(dev, "Product"), self._prop(dev, "VendorID") or 0,
                                  self._prop(dev, "ProductID") or 0, dev)
        except Exception:
            log.exception("device attach")

    def _removed(self, _ctx, _res, _sender, dev):
        key = self._refs.pop(dev, None)
        if key:
            self._pending.pop(key, None)
            self.backend.detached(key)
            self.cf.CFRelease(dev)

    def open(self, dev, key, seize):
        if self.io.IOHIDDeviceOpen(dev, SEIZE if seize else 0) != 0:
            return False
        self.io.IOHIDDeviceRegisterInputValueCallback(dev, C.cast(self._on_val, P), None)
        self.io.IOHIDDeviceScheduleWithRunLoop(dev, self._loop, self.mode)
        return True

    def close(self, dev, seized):
        self.io.IOHIDDeviceRegisterInputValueCallback(dev, None, None)
        self.io.IOHIDDeviceUnscheduleFromRunLoop(dev, self._loop, self.mode)
        self.io.IOHIDDeviceClose(dev, SEIZE if seized else 0)

    def _value(self, _ctx, _res, _sender, val):
        try:
            if self.io.IOHIDValueGetLength(val) > 8:
                return
            el = self.io.IOHIDValueGetElement(val)
            key = self._refs.get(self.io.IOHIDElementGetDevice(el))
            if not key:
                return
            stamp = self.io.IOHIDValueGetTimeStamp(val)
            if self._pending.get(key) and self._stamps.get(key) != stamp:
                self.backend.report(key, self._pending.pop(key))
            self._stamps[key] = stamp
            self._pending.setdefault(key, []).append((
                self.io.IOHIDElementGetUsagePage(el), self.io.IOHIDElementGetUsage(el),
                self.io.IOHIDValueGetIntegerValue(val), bool(self.io.IOHIDElementIsRelative(el))))
        except Exception:
            log.exception("hid value")

    def _flush(self):
        pending, self._pending = self._pending, {}
        for key, vals in pending.items():
            self.backend.report(key, vals)

    # ---- fallback event tap
    def enable_tap(self):
        if self._tap:
            return
        from .macos import MOUSE_TAP_TYPES
        mask = sum(1 << t for t in MOUSE_TAP_TYPES)
        self._tap = self.cg.CGEventTapCreate(1, 0, 0, mask, self._on_tap, None)
        if self._tap:
            src = self.cf.CFMachPortCreateRunLoopSource(None, self._tap, 0)
            self.cf.CFRunLoopAddSource(self._loop, src, self.mode)
            self.cg.CGEventTapEnable(self._tap, True)

    def _tapped(self, _proxy, etype, event, _ctx):
        if etype in (0xFFFFFFFE, 0xFFFFFFFF):
            self.cg.CGEventTapEnable(self._tap, True)
            return event
        if self.cg.CGEventGetIntegerValueField(event, 42) == MARK:
            return event
        self._flush()
        return None if self.backend.should_block(etype) else event

    # ---- status
    def can_listen(self):
        return self.io.IOHIDCheckAccess(1) == 0

    def can_post(self):
        return bool(self.cg.CGPreflightPostEventAccess())

    def battery(self, dev):
        if dev not in self._refs:
            return None
        v = self._prop(dev, "BatteryPercent")
        return v if isinstance(v, int) else None

    # ---- output
    def _post(self, e):
        if not e:
            raise OSError("无法创建输入事件")
        self.cg.CGEventSetIntegerValueField(e, 42, MARK)
        self.cg.CGEventPost(0, e)
        self.cf.CFRelease(e)

    def post_key(self, code, down, flags):
        e = self.cg.CGEventCreateKeyboardEvent(None, code, down)
        if e:
            self.cg.CGEventSetFlags(e, flags)
        self._post(e)

    def post_scroll(self, dy, dx):
        self._post(self.cg.CGEventCreateScrollWheelEvent2(None, 1, 2, dy, dx, 0))

    def post_media(self, code, down):
        if self._objc is None:
            C.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
            o = C.CDLL("/usr/lib/libobjc.A.dylib")
            o.objc_getClass.restype, o.objc_getClass.argtypes = P, [C.c_char_p]
            o.sel_registerName.restype, o.sel_registerName.argtypes = P, [C.c_char_p]
            o.objc_autoreleasePoolPush.restype = P
            o.objc_autoreleasePoolPop.argtypes = [P]
            addr = C.cast(o.objc_msgSend, P).value
            self._make = C.CFUNCTYPE(P, P, P, C.c_ulong, CGPoint, C.c_ulong, C.c_double, LONG, P,
                                     C.c_short, LONG, LONG)(addr)
            self._get = C.CFUNCTYPE(P, P, P)(addr)
            self._objc = o
        o = self._objc
        pool = o.objc_autoreleasePoolPush()
        try:
            state = 0xA if down else 0xB
            sel = o.sel_registerName(
                b"otherEventWithType:location:modifierFlags:timestamp:windowNumber:context:subtype:data1:data2:")
            ns = self._make(o.objc_getClass(b"NSEvent"), sel, 14, CGPoint(0, 0), state << 8, 0.0, 0,
                            None, 8, (code << 16) | (state << 8), -1)
            e = self._get(ns, o.sel_registerName(b"CGEvent")) if ns else None
            if not e:
                raise OSError("无法创建媒体键事件")
            self.cg.CGEventPost(0, e)
        finally:
            o.objc_autoreleasePoolPop(pool)
