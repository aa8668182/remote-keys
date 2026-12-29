"""Platform-neutral key names and their native codes."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Key:
    name: str
    label: str
    linux: int
    win: int | None
    mac: int | None
    # macOS NX_KEYTYPE for media keys, which are sent as system-defined events.
    mac_media: int | None = None


_KEYS: dict[str, Key] = {}


def _add(name, label, linux, win, mac, mac_media=None):
    _KEYS[name] = Key(name, label, linux, win, mac, mac_media)


# name: (linux, mac). Windows virtual keys for letters and digits equal ord().
_LETTERS = {
    "a": (30, 0x00), "b": (48, 0x0B), "c": (46, 0x08), "d": (32, 0x02),
    "e": (18, 0x0E), "f": (33, 0x03), "g": (34, 0x05), "h": (35, 0x04),
    "i": (23, 0x22), "j": (36, 0x26), "k": (37, 0x28), "l": (38, 0x25),
    "m": (50, 0x2E), "n": (49, 0x2D), "o": (24, 0x1F), "p": (25, 0x23),
    "q": (16, 0x0C), "r": (19, 0x0F), "s": (31, 0x01), "t": (20, 0x11),
    "u": (22, 0x20), "v": (47, 0x09), "w": (17, 0x0D), "x": (45, 0x07),
    "y": (21, 0x10), "z": (44, 0x06),
}
for _n, (_l, _m) in _LETTERS.items():
    _add(_n, _n.upper(), _l, ord(_n.upper()), _m)

_MAC_DIGITS = [0x1D, 0x12, 0x13, 0x14, 0x15, 0x17, 0x16, 0x1A, 0x1C, 0x19]
for _i in range(10):
    _add(str(_i), str(_i), 11 if _i == 0 else _i + 1, 0x30 + _i, _MAC_DIGITS[_i])

_MAC_F = [0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D,
          0x67, 0x6F, 0x69, 0x6B, 0x71, 0x6A, 0x40, 0x4F, 0x50, 0x5A]
for _i in range(1, 25):
    _l = 58 + _i if _i <= 10 else (76 + _i if _i <= 12 else 170 + _i)
    _add(f"f{_i}", f"F{_i}", _l, 0x6F + _i, _MAC_F[_i - 1] if _i <= 20 else None)

for _row in [
    ("ctrl", "Ctrl", 29, 0xA2, 0x3B),
    ("shift", "Shift", 42, 0xA0, 0x38),
    ("alt", "Alt", 56, 0xA4, 0x3A),
    ("meta", "Super", 125, 0x5B, 0x37),
    ("rctrl", "右Ctrl", 97, 0xA3, 0x3E),
    ("rshift", "右Shift", 54, 0xA1, 0x3C),
    ("ralt", "右Alt", 100, 0xA5, 0x3D),
    ("rmeta", "右Super", 126, 0x5C, 0x36),
    ("up", "↑", 103, 0x26, 0x7E),
    ("down", "↓", 108, 0x28, 0x7D),
    ("left", "←", 105, 0x25, 0x7B),
    ("right", "→", 106, 0x27, 0x7C),
    ("enter", "Enter", 28, 0x0D, 0x24),
    ("esc", "Esc", 1, 0x1B, 0x35),
    ("space", "空格", 57, 0x20, 0x31),
    ("tab", "Tab", 15, 0x09, 0x30),
    ("backspace", "Backspace", 14, 0x08, 0x33),
    ("delete", "Delete", 111, 0x2E, 0x75),
    ("insert", "Insert", 110, 0x2D, None),
    ("home", "Home", 102, 0x24, 0x73),
    ("end", "End", 107, 0x23, 0x77),
    ("pageup", "PageUp", 104, 0x21, 0x74),
    ("pagedown", "PageDown", 109, 0x22, 0x79),
    ("capslock", "CapsLock", 58, 0x14, 0x39),
    ("printscreen", "PrintScreen", 99, 0x2C, None),
    ("menu", "菜单键", 127, 0x5D, 0x6E),
    ("minus", "-", 12, 0xBD, 0x1B),
    ("equal", "=", 13, 0xBB, 0x18),
    ("leftbracket", "[", 26, 0xDB, 0x21),
    ("rightbracket", "]", 27, 0xDD, 0x1E),
    ("backslash", "\\", 43, 0xDC, 0x2A),
    ("semicolon", ";", 39, 0xBA, 0x29),
    ("quote", "'", 40, 0xDE, 0x27),
    ("grave", "`", 41, 0xC0, 0x32),
    ("comma", ",", 51, 0xBC, 0x2B),
    ("period", ".", 52, 0xBE, 0x2F),
    ("slash", "/", 53, 0xBF, 0x2C),
]:
    _add(*_row)

for _row in [
    ("volumeup", "音量+", 115, 0xAF, None, 0),
    ("volumedown", "音量-", 114, 0xAE, None, 1),
    ("mute", "静音", 113, 0xAD, None, 7),
    ("playpause", "播放/暂停", 164, 0xB3, None, 16),
    ("nextsong", "下一曲", 163, 0xB0, None, 17),
    ("previoussong", "上一曲", 165, 0xB1, None, 18),
    ("stop", "停止播放", 166, 0xB2, None, None),
    ("browserback", "浏览器后退", 158, 0xA6, None, None),
    ("browserforward", "浏览器前进", 159, 0xA7, None, None),
    ("homepage", "主页", 172, 0xAC, None, None),
]:
    _add(*_row)

MODIFIERS = ("ctrl", "shift", "alt", "meta", "rctrl", "rshift", "ralt", "rmeta")
MEDIA = ("playpause", "previoussong", "nextsong", "stop", "volumedown", "volumeup", "mute")

# HID consumer page (0x0C) usages seen on remotes.
CONSUMER_USAGE = {
    0xE9: "volumeup", 0xEA: "volumedown", 0xE2: "mute", 0xCD: "playpause",
    0xB0: "playpause", 0xB1: "playpause", 0xB5: "nextsong", 0xB6: "previoussong",
    0xB7: "stop", 0x223: "homepage", 0x224: "browserback", 0x225: "browserforward",
    0x40: "menu", 0x41: "enter", 0x42: "up", 0x43: "down", 0x44: "left", 0x45: "right",
    0x30: "power",
}


def consumer_name(usage: int) -> str:
    return CONSUMER_USAGE.get(usage, f"consumer_{usage:x}")


def _build_hid_keyboard() -> dict[int, str]:
    table = {0x04 + i: chr(ord("a") + i) for i in range(26)}
    table.update({0x1E + i: str((i + 1) % 10) for i in range(10)})
    names = ["enter", "esc", "backspace", "tab", "space", "minus", "equal",
             "leftbracket", "rightbracket", "backslash", None, "semicolon", "quote",
             "grave", "comma", "period", "slash", "capslock"]
    table.update({0x28 + i: n for i, n in enumerate(names) if n})
    table.update({0x3A + i: f"f{i + 1}" for i in range(12)})
    table.update({0x46: "printscreen", 0x49: "insert", 0x4A: "home", 0x4B: "pageup",
                  0x4C: "delete", 0x4D: "end", 0x4E: "pagedown", 0x4F: "right",
                  0x50: "left", 0x51: "down", 0x52: "up", 0x65: "menu"})
    table.update({0x68 + i: f"f{13 + i}" for i in range(12)})
    mods = ["ctrl", "shift", "alt", "meta", "rctrl", "rshift", "ralt", "rmeta"]
    table.update({0xE0 + i: n for i, n in enumerate(mods)})
    return table


HID_KEYBOARD = _build_hid_keyboard()


def hid_key_name(usage: int) -> str:
    return HID_KEYBOARD.get(usage, f"hid_{usage:x}")


_BY_LINUX = {k.linux: k.name for k in _KEYS.values()}
_BY_LINUX.update({116: "power", 152: "power", 207: "playpause", 200: "playpause",
                  201: "playpause", 139: "menu", 353: "enter"})
_BY_WIN = {k.win: k.name for k in _KEYS.values() if k.win is not None}
_BY_WIN.update({0x10: "shift", 0x11: "ctrl", 0x12: "alt"})


def from_linux(code: int) -> str:
    return _BY_LINUX.get(code, f"linux_{code}")


def from_win(vk: int) -> str:
    return _BY_WIN.get(vk, f"win_{vk:x}")


def get(name: str) -> Key | None:
    return _KEYS.get(name)


def all_keys() -> list[Key]:
    return list(_KEYS.values())


def label(name: str) -> str:
    k = _KEYS.get(name)
    return k.label if k else name


def combo_label(names) -> str:
    return "+".join(label(n) for n in names)


def normalize_combo(names) -> list[str]:
    """Deduplicate and put modifiers first."""
    seen = list(dict.fromkeys(names))
    return [n for n in MODIFIERS if n in seen] + [n for n in seen if n not in MODIFIERS]
