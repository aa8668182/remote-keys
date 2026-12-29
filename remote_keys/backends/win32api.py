"""Thin ctypes layer over the Win32 input APIs."""
from __future__ import annotations

import ctypes as C
import logging
import struct
import threading
import uuid

from .windows import RawDevice, instance_id

log = logging.getLogger(__name__)

DWORD, WORD, LONG, ULONG, BOOL = C.c_uint32, C.c_uint16, C.c_int32, C.c_uint32, C.c_int32
HANDLE, LRESULT, WPARAM, LPARAM, ULONG_PTR = C.c_void_p, C.c_ssize_t, C.c_size_t, C.c_ssize_t, C.c_size_t
FUNCTYPE = getattr(C, "WINFUNCTYPE", C.CFUNCTYPE)
WNDPROC = FUNCTYPE(LRESULT, HANDLE, C.c_uint, WPARAM, LPARAM)
HOOKPROC = FUNCTYPE(LRESULT, C.c_int, WPARAM, LPARAM)

WM_INPUT, WM_INPUT_DEVICE_CHANGE, WM_CLOSE, WM_DESTROY = 0x00FF, 0x00FE, 0x0010, 0x0002
RID_INPUT, RIDI_PREPARSEDDATA, RIDI_DEVICENAME, RIDI_DEVICEINFO = 0x10000003, 0x20000005, 0x20000007, 0x2000000B
RIDEV_INPUTSINK, RIDEV_DEVNOTIFY = 0x100, 0x2000
HIDP_STATUS_SUCCESS = 0x00110000
MARK = 0x524B4559  # tag on our own injected events


class POINT(C.Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class MSG(C.Structure):
    _fields_ = [("hwnd", HANDLE), ("message", C.c_uint), ("wParam", WPARAM), ("lParam", LPARAM),
                ("time", DWORD), ("pt", POINT), ("lPrivate", DWORD)]


class WNDCLASSW(C.Structure):
    _fields_ = [("style", C.c_uint), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int),
                ("cbWndExtra", C.c_int), ("hInstance", HANDLE), ("hIcon", HANDLE),
                ("hCursor", HANDLE), ("hbrBackground", HANDLE), ("lpszMenuName", C.c_wchar_p),
                ("lpszClassName", C.c_wchar_p)]


class RAWINPUTDEVICE(C.Structure):
    _fields_ = [("usUsagePage", WORD), ("usUsage", WORD), ("dwFlags", DWORD), ("hwndTarget", HANDLE)]


class RAWINPUTDEVICELIST(C.Structure):
    _fields_ = [("hDevice", HANDLE), ("dwType", DWORD)]


class RAWINPUTHEADER(C.Structure):
    _fields_ = [("dwType", DWORD), ("dwSize", DWORD), ("hDevice", HANDLE), ("wParam", WPARAM)]


class MOUSEINPUT(C.Structure):
    _fields_ = [("dx", LONG), ("dy", LONG), ("mouseData", DWORD), ("dwFlags", DWORD),
                ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(C.Structure):
    _fields_ = [("wVk", WORD), ("wScan", WORD), ("dwFlags", DWORD), ("time", DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _IU(C.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(C.Structure):
    _fields_ = [("type", DWORD), ("u", _IU)]


class MSLLHOOKSTRUCT(C.Structure):
    _fields_ = [("pt", POINT), ("mouseData", DWORD), ("flags", DWORD), ("time", DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class KBDLLHOOKSTRUCT(C.Structure):
    _fields_ = [("vkCode", DWORD), ("scanCode", DWORD), ("flags", DWORD), ("time", DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class GUID(C.Structure):
    _fields_ = [("b", C.c_ubyte * 16)]


class DEVPROPKEY(C.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ULONG)]


def _propkey(g, pid):
    k = DEVPROPKEY()
    C.memmove(C.byref(k.fmtid), uuid.UUID(g).bytes_le, 16)
    k.pid = pid
    return k


KEY_FRIENDLY = _propkey("a45c254e-df1c-4efd-8020-67d146a850e0", 14)
KEY_BUSDESC = _propkey("540b947e-8b40-45bc-a8a2-6a0b894cbda2", 4)
KEY_BATTERY = _propkey("104ea319-6ee2-4701-bd47-8ddbf425bbe5", 2)

EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
            0xA3, 0xA5, *range(0xA6, 0xB8)}


def parse_raw(buf: bytes):
    """Decode a RAWINPUT buffer into (kind, handle, payload)."""
    h = RAWINPUTHEADER.from_buffer_copy(buf)
    off = C.sizeof(RAWINPUTHEADER)
    if h.dwType == 0:
        flags, bflags, bdata, _raw, x, y, _extra = struct.unpack_from("<H2xHhIiiI", buf, off)
        return "mouse", h.hDevice, (bflags, bool(flags & 1), x, y, bdata)
    if h.dwType == 1:
        _make, flags, _res, vk, _msg, _extra = struct.unpack_from("<HHHHII", buf, off)
        return "key", h.hDevice, (vk, not flags & 1)
    size, count = struct.unpack_from("<II", buf, off)
    start = off + 8
    return "hid", h.hDevice, [buf[start + i * size:start + (i + 1) * size] for i in range(count)]


def _sig(dll, table):
    for name, res, args in table:
        f = getattr(dll, name)
        f.restype, f.argtypes = res, args


class Win32Api:
    def __init__(self):
        self.u = u = C.WinDLL("user32", use_last_error=True)
        self.k = k = C.WinDLL("kernel32", use_last_error=True)
        self.hid = hid = C.WinDLL("hid")
        self.cm = cm = C.WinDLL("cfgmgr32")
        P, U, I, W = C.c_void_p, C.c_uint, C.c_int, C.c_wchar_p
        _sig(u, [
            ("DefWindowProcW", LRESULT, [HANDLE, U, WPARAM, LPARAM]),
            ("RegisterClassW", WORD, [P]),
            ("CreateWindowExW", HANDLE, [DWORD, W, W, DWORD, I, I, I, I, HANDLE, HANDLE, HANDLE, P]),
            ("DestroyWindow", BOOL, [HANDLE]),
            ("GetMessageW", BOOL, [P, HANDLE, U, U]),
            ("TranslateMessage", BOOL, [P]), ("DispatchMessageW", LRESULT, [P]),
            ("PostMessageW", BOOL, [HANDLE, U, WPARAM, LPARAM]), ("PostQuitMessage", None, [I]),
            ("RegisterRawInputDevices", BOOL, [P, U, U]),
            ("GetRawInputData", U, [HANDLE, U, P, P, U]),
            ("GetRawInputDeviceList", U, [P, P, U]),
            ("GetRawInputDeviceInfoW", U, [HANDLE, U, P, P]),
            ("SetWindowsHookExW", HANDLE, [I, HOOKPROC, HANDLE, DWORD]),
            ("UnhookWindowsHookEx", BOOL, [HANDLE]),
            ("CallNextHookEx", LRESULT, [HANDLE, I, WPARAM, LPARAM]),
            ("SendInput", U, [U, P, I]), ("MapVirtualKeyW", U, [U, U]),
        ])
        _sig(k, [("GetModuleHandleW", HANDLE, [W])])
        _sig(hid, [
            ("HidP_GetUsages", LONG, [I, WORD, WORD, P, P, P, P, ULONG]),
            ("HidP_GetUsageValue", LONG, [I, WORD, WORD, WORD, P, P, P, ULONG]),
        ])
        _sig(cm, [
            ("CM_Locate_DevNodeW", DWORD, [P, W, ULONG]),
            ("CM_Get_Parent", DWORD, [P, DWORD, ULONG]),
            ("CM_Get_Device_IDW", DWORD, [DWORD, W, ULONG, ULONG]),
            ("CM_Get_DevNode_PropertyW", DWORD, [DWORD, P, P, P, P, ULONG]),
        ])
        self.hwnd = None
        self.backend = None
        self._thread = None
        self._preparsed: dict[int, C.Array] = {}
        self._names: dict[str, tuple[str, int | None]] = {}
        self._wndproc = WNDPROC(self._on_msg)
        self._mhook = HOOKPROC(self._on_mouse)
        self._khook = HOOKPROC(self._on_key)

    # ---- message loop
    def start(self, backend):
        self.backend = backend
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), name="rawinput", daemon=True)
        self._thread.start()
        ready.wait(5)

    def stop(self):
        if self.hwnd:
            self.u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self._thread:
            self._thread.join(3)

    def _run(self, ready):
        inst = self.k.GetModuleHandleW(None)
        wc = WNDCLASSW(lpfnWndProc=self._wndproc, hInstance=inst, lpszClassName="RemoteKeysInput")
        self.u.RegisterClassW(C.byref(wc))
        self.hwnd = self.u.CreateWindowExW(0, "RemoteKeysInput", "RemoteKeys", 0, 0, 0, 0, 0,
                                           HANDLE(-3), None, inst, None)  # HWND_MESSAGE
        usages = [(0x01, 0x02), (0x01, 0x06), (0x0C, 0x01), (0x0D, 0x02), (0x0D, 0x04), (0x0D, 0x05)]
        arr = (RAWINPUTDEVICE * len(usages))(
            *[RAWINPUTDEVICE(p, us, RIDEV_INPUTSINK | RIDEV_DEVNOTIFY, self.hwnd) for p, us in usages])
        if not self.u.RegisterRawInputDevices(arr, len(usages), C.sizeof(RAWINPUTDEVICE)):
            log.error("RegisterRawInputDevices failed: %s", C.get_last_error())
        hooks = [self.u.SetWindowsHookExW(13, self._khook, inst, 0)]
        if not self.backend.icp and self.backend.driverless:
            hooks.append(self.u.SetWindowsHookExW(14, self._mhook, inst, 0))
        ready.set()
        msg = MSG()
        while self.u.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            self.u.TranslateMessage(C.byref(msg))
            self.u.DispatchMessageW(C.byref(msg))
        for h in hooks:
            if h:
                self.u.UnhookWindowsHookEx(h)
        self.hwnd = None

    def _on_msg(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_INPUT:
                self._read_input(lp)
            elif msg == WM_INPUT_DEVICE_CHANGE:
                self._preparsed.clear()
                self.backend.refresh()
            elif msg == WM_CLOSE:
                self.u.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                self.u.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("raw input handler")
        return self.u.DefWindowProcW(hwnd, msg, wp, lp)

    def _on_mouse(self, code, wp, lp):
        if code == 0:
            s = MSLLHOOKSTRUCT.from_address(lp)
            if not s.flags & 1 and self.backend.hook_mouse():
                return 1
        return self.u.CallNextHookEx(None, code, wp, lp)

    def _on_key(self, code, wp, lp):
        if code == 0:
            s = KBDLLHOOKSTRUCT.from_address(lp)
            if not s.flags & 0x10 and self.backend.hook_key(s.vkCode):
                return 1
        return self.u.CallNextHookEx(None, code, wp, lp)

    def _read_input(self, lp):
        size = C.c_uint(0)
        hdr = C.sizeof(RAWINPUTHEADER)
        self.u.GetRawInputData(lp, RID_INPUT, None, C.byref(size), hdr)
        if not size.value:
            return
        buf = C.create_string_buffer(size.value)
        if self.u.GetRawInputData(lp, RID_INPUT, buf, C.byref(size), hdr) != size.value:
            return
        kind, handle, data = parse_raw(buf.raw)
        if kind == "mouse":
            self.backend.on_raw_mouse(handle, *data)
        elif kind == "key":
            self.backend.on_raw_key(handle, *data)
        elif self.backend.wants_handle(handle):
            dev = self.backend.raw.get(handle)
            for rep in data:
                self._read_hid(dev, rep)

    # ---- HID parsing
    def _info(self, handle, cmd):
        size = C.c_uint(0)
        self.u.GetRawInputDeviceInfoW(handle, cmd, None, C.byref(size))
        if not size.value:
            return None
        if cmd == RIDI_DEVICENAME:
            buf = C.create_unicode_buffer(size.value + 1)
            self.u.GetRawInputDeviceInfoW(handle, cmd, buf, C.byref(size))
            return buf.value
        buf = C.create_string_buffer(size.value)
        if cmd == RIDI_DEVICEINFO:
            struct.pack_into("<I", buf, 0, size.value)
        self.u.GetRawInputDeviceInfoW(handle, cmd, buf, C.byref(size))
        return buf

    def _usages(self, pre, page, rep):
        arr = (WORD * 32)()
        n = ULONG(32)
        st = self.hid.HidP_GetUsages(0, page, 0, arr, C.byref(n), pre, rep, len(rep) - 1)
        return set(arr[:n.value]) if st == HIDP_STATUS_SUCCESS else None

    def _value(self, pre, page, usage, rep):
        v = ULONG(0)
        st = self.hid.HidP_GetUsageValue(0, page, 0, usage, C.byref(v), pre, rep, len(rep) - 1)
        return v.value if st == HIDP_STATUS_SUCCESS else None

    def _read_hid(self, dev, report: bytes):
        pre = self._preparsed.get(dev.handle) or self._info(dev.handle, RIDI_PREPARSEDDATA)
        if pre is None:
            return
        self._preparsed[dev.handle] = pre
        rep = C.create_string_buffer(report, len(report) + 1)
        if dev.kind == "consumer":
            us = self._usages(pre, 0x0C, rep)
            if us is not None:
                self.backend.on_raw_consumer(dev.handle, us)
        elif dev.kind == "touch":
            us = self._usages(pre, 0x0D, rep)
            x, y = self._value(pre, 0x01, 0x30, rep), self._value(pre, 0x01, 0x31, rep)
            if us is not None and x is not None and y is not None:
                self.backend.on_raw_touch(dev.handle, 0x42 in us, x, y)

    # ---- enumeration
    def list_devices(self) -> list[RawDevice]:
        n = C.c_uint(0)
        sz = C.sizeof(RAWINPUTDEVICELIST)
        self.u.GetRawInputDeviceList(None, C.byref(n), sz)
        arr = (RAWINPUTDEVICELIST * max(1, n.value))()
        got = self.u.GetRawInputDeviceList(arr, C.byref(n), sz)
        if got == 0xFFFFFFFF:
            return []
        out = []
        for d in arr[:got]:
            kind = {0: "mouse", 1: "keyboard"}.get(d.dwType)
            if d.dwType == 2:
                info = self._info(d.hDevice, RIDI_DEVICEINFO)
                if info is not None:
                    page, usage = struct.unpack_from("<HH", info.raw, 20)
                    kind = "consumer" if page == 0x0C else "touch" if page == 0x0D else None
            if not kind:
                continue
            path = self._info(d.hDevice, RIDI_DEVICENAME)
            if not path:
                continue
            if path not in self._names:
                self._names[path] = self._describe(instance_id(path))
            name, bat = self._names[path]
            out.append(RawDevice(d.hDevice, path, kind, name, bat))
        return out

    def _prop(self, node, key):
        typ, size = ULONG(0), ULONG(512)
        buf = C.create_string_buffer(512)
        if self.cm.CM_Get_DevNode_PropertyW(node, C.byref(key), C.byref(typ), buf, C.byref(size), 0):
            return None
        return buf.raw[:size.value]

    def _describe(self, inst):
        """Walk up the device tree to find the product name and battery level."""
        node = DWORD(0)
        if self.cm.CM_Locate_DevNodeW(C.byref(node), inst, 0):
            return "", None
        name, bat = "", None
        for _ in range(5):
            idbuf = C.create_unicode_buffer(400)
            self.cm.CM_Get_Device_IDW(node, idbuf, 400, 0)
            nid = idbuf.value.upper()
            if nid.startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_")):
                raw = self._prop(node, KEY_FRIENDLY)
                if raw:
                    name = raw.decode("utf-16-le", "ignore").rstrip("\0")
                b = self._prop(node, KEY_BATTERY)
                if b:
                    bat = b[0]
                break
            if nid.startswith("USB\\") and not name:
                raw = self._prop(node, KEY_BUSDESC)
                if raw:
                    name = raw.decode("utf-16-le", "ignore").rstrip("\0")
                break
            parent = DWORD(0)
            if self.cm.CM_Get_Parent(C.byref(parent), node, 0):
                break
            node = parent
        return name, bat

    # ---- output
    def scan_to_vk(self, code, extended):
        return self.u.MapVirtualKeyW((0xE000 if extended else 0) | code, 3)

    def _send(self, inp):
        if self.u.SendInput(1, C.byref(inp), C.sizeof(INPUT)) != 1:
            raise OSError("SendInput 被系统拒绝（目标窗口可能以管理员身份运行）")

    def send_key(self, vk, down):
        flags = (0 if down else 2) | (1 if vk in EXTENDED else 0)
        inp = INPUT(type=1)
        inp.u.ki = KEYBDINPUT(vk, self.u.MapVirtualKeyW(vk, 0), flags, 0, MARK)
        self._send(inp)

    def send_wheel(self, dx, dy):
        for amount, flag in ((dy, 0x0800), (dx, 0x1000)):
            if amount:
                inp = INPUT(type=0)
                inp.u.mi = MOUSEINPUT(0, 0, amount & 0xFFFFFFFF, flag, 0, MARK)
                self._send(inp)
