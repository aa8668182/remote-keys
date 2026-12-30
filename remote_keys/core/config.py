"""Profiles, actions and persisted settings."""
from __future__ import annotations

import copy
import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from . import keys
from .decoder import DeviceDef
from .triggers import TRIGGERS

VERSION = 2
ACTION_TYPES = ("none", "key", "scroll", "launch", "alternate", "profile")


def config_dir() -> Path:
    override = os.environ.get("REMOTE_KEYS_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "RemoteKeys"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RemoteKeys"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "remote-keys"


def load_data(name: str):
    return json.loads(resources.files("remote_keys").joinpath("data").joinpath(name).read_text("utf-8"))


def builtin_devices() -> list[DeviceDef]:
    return [DeviceDef.from_dict(d, builtin=True) for d in load_data("devices.json")]


def validate_action(a, nested: bool = False) -> dict:
    if not isinstance(a, dict) or a.get("type") not in ACTION_TYPES:
        raise ValueError(f"无效的动作: {a!r}")
    t = a["type"]
    if t == "key":
        ks = a.get("keys")
        if not isinstance(ks, list) or not ks or any(keys.get(k) is None for k in ks):
            raise ValueError(f"无效的按键: {ks!r}")
        return {"type": t, "keys": keys.normalize_combo(ks)}
    if t == "scroll":
        dx, dy = int(a.get("dx", 0)), int(a.get("dy", 0))
        if not (dx or dy):
            raise ValueError("滚动量不能为 0")
        return {"type": t, "dx": max(-50, min(50, dx)), "dy": max(-50, min(50, dy))}
    if t == "launch":
        target = str(a.get("target", "")).strip()
        if not target:
            raise ValueError("未指定要打开的应用")
        return {"type": t, "target": target}
    if t == "alternate":
        subs = a.get("actions")
        if nested or not isinstance(subs, list) or len(subs) != 2:
            raise ValueError("交替动作需要两个子动作")
        return {"type": t, "actions": [validate_action(s, True) for s in subs]}
    if t == "profile":
        return {"type": t, "target": str(a.get("target") or "next")}
    return {"type": "none"}


def describe_action(a: dict | None, profile_names: dict[str, str] | None = None) -> str:
    if not a or a["type"] == "none":
        return "未设置"
    t = a["type"]
    if t == "key":
        return keys.combo_label(a["keys"])
    if t == "scroll":
        parts = []
        if a.get("dy"):
            parts.append(f"向{'上' if a['dy'] > 0 else '下'}滚动 {abs(a['dy'])}")
        if a.get("dx"):
            parts.append(f"向{'右' if a['dx'] > 0 else '左'}滚动 {abs(a['dx'])}")
        return "，".join(parts)
    if t == "launch":
        return "打开 " + Path(a["target"].replace("\\", "/")).stem
    if t == "alternate":
        return " ⇄ ".join(describe_action(s, profile_names) for s in a["actions"])
    if t == "profile":
        target = a.get("target", "next")
        if target == "next":
            return "切换到下一个方案"
        return "切换到 " + (profile_names or {}).get(target, "已删除的方案")
    return t


@dataclass
class Profile:
    id: str
    name: str
    bindings: dict[str, dict[str, dict]] = field(default_factory=dict)

    def get(self, button: str, trigger: str) -> dict | None:
        a = self.bindings.get(button, {}).get(trigger)
        return a if a and a["type"] != "none" else None

    def set(self, button: str, trigger: str, action: dict | None):
        slot = self.bindings.setdefault(button, {})
        if action and action["type"] != "none":
            slot[trigger] = validate_action(action)
        else:
            slot.pop(trigger, None)
        if not slot:
            self.bindings.pop(button, None)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "bindings": self.bindings}

    @classmethod
    def from_dict(cls, d: dict) -> "Profile":
        p = cls(str(d.get("id") or new_id()), str(d["name"]).strip() or "未命名")
        for b, slot in d.get("bindings", {}).items():
            for trig, a in slot.items():
                if trig in TRIGGERS:
                    p.set(str(b), trig, a)
        return p


def new_id() -> str:
    return uuid.uuid4().hex[:10]


@dataclass
class Settings:
    double_ms: int = 400
    long_ms: int = 550
    close_to_tray: bool = True
    start_hidden: bool = False
    windows_driverless: bool = False
    interception_dll: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        s = cls()
        for k, v in d.items():
            if hasattr(s, k) and type(v) is type(getattr(s, k)):
                setattr(s, k, v)
        s.double_ms = max(150, min(1000, s.double_ms))
        s.long_ms = max(250, min(2000, s.long_ms))
        return s


def default_profiles(platform: str = sys.platform) -> list[Profile]:
    out = []
    for d in load_data("profiles.json"):
        if "platforms" in d and platform not in d["platforms"]:
            continue
        out.append(Profile.from_dict(d))
    return out


@dataclass
class Config:
    profiles: list[Profile]
    active: str
    settings: Settings = field(default_factory=Settings)
    devices: list[DeviceDef] = field(default_factory=list)
    hold_overrides: dict[str, str] = field(default_factory=dict)  # "device/button" -> mode

    @classmethod
    def default(cls) -> "Config":
        ps = default_profiles()
        return cls(ps, ps[0].id)

    @property
    def profile(self) -> Profile:
        return self.find(self.active) or self.profiles[0]

    def find(self, pid: str) -> Profile | None:
        return next((p for p in self.profiles if p.id == pid), None)

    def add_profile(self, name: str, source: Profile | None = None) -> Profile:
        p = Profile(new_id(), self._unique(name), copy.deepcopy(source.bindings) if source else {})
        self.profiles.append(p)
        return p

    def remove_profile(self, pid: str):
        if len(self.profiles) <= 1:
            raise ValueError("至少需要保留一个方案")
        self.profiles = [p for p in self.profiles if p.id != pid]
        if self.active == pid:
            self.active = self.profiles[0].id

    def _unique(self, name: str) -> str:
        names = {p.name for p in self.profiles}
        cand, i = name, 2
        while cand in names:
            cand, i = f"{name} {i}", i + 1
        return cand

    def all_devices(self) -> list[DeviceDef]:
        """Calibrated definitions take precedence over built-in ones."""
        defs = self.devices + builtin_devices()
        for d in defs:
            for b in d.buttons:
                choices = supported_holds(d, b)
                key = f"{d.id}/{b.id}"
                mode = self.hold_overrides.get(key, b.hold)
                if mode not in choices:
                    mode = b.hold if b.hold in choices else "none"
                    self.hold_overrides.pop(key, None)
                b.hold = mode
        return defs

    def to_dict(self) -> dict:
        return {"version": VERSION, "active": self.active,
                "settings": vars(self.settings).copy(),
                "profiles": [p.to_dict() for p in self.profiles],
                "devices": [d.to_dict() for d in self.devices],
                "hold_overrides": self.hold_overrides}

    @classmethod
    def from_dict(cls, d: dict) -> "Config":
        ps = [Profile.from_dict(p) for p in d["profiles"]]
        if not ps:
            raise ValueError("配置中没有方案")
        active = d.get("active")
        if active not in {p.id for p in ps}:
            active = ps[0].id
        settings = Settings.from_dict(d.get("settings", {}))
        if d.get("version", 1) < 2:
            if settings.double_ms == 300:
                settings.double_ms = 400
        return cls(ps, active, settings,
                   [DeviceDef.from_dict(x) for x in d.get("devices", [])],
                   {k: v for k, v in d.get("hold_overrides", {}).items()
                    if v in ("none", "hold", "repeat")})


def supported_holds(definition: DeviceDef, button) -> list[str]:
    """Long-press modes this button can produce. Unknown remotes may still try hold or repeat."""
    if button.holds:
        modes = [m for m in button.holds if m in ("none", "hold", "repeat", "native")]
        return modes if "none" in modes else ["none", *modes]
    modes = ["none"]
    native = any(r.long and r.button == button.id for r in definition.rules)
    if native:
        modes.append("native")
    if button.hold in ("hold", "repeat"):
        modes.append(button.hold)
    elif not definition.builtin and not native:
        modes.extend(("hold", "repeat"))
    button.holds = modes
    return modes


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, path)


def load_config(path: Path | None = None) -> tuple[Config, str | None]:
    """Return the config and a warning if a broken file had to be set aside."""
    path = path or config_dir() / "config.json"
    if not path.exists():
        return Config.default(), None
    try:
        return Config.from_dict(json.loads(path.read_text("utf-8"))), None
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        backup = path.with_suffix(".broken.json")
        os.replace(path, backup)
        return Config.default(), f"配置文件无法读取（{err}），已备份为 {backup.name} 并恢复默认设置"


def save_config(cfg: Config, path: Path | None = None):
    write_json(path or config_dir() / "config.json", cfg.to_dict())


def _strip_launch(a: dict) -> dict:
    if a["type"] == "launch":
        return {"type": "none"}
    if a["type"] == "alternate":
        subs = [_strip_launch(s) for s in a["actions"]]
        return {"type": "none"} if all(s["type"] == "none" for s in subs) else {**a, "actions": subs}
    return a


def export_profile(p: Profile, path: Path):
    write_json(path, {"format": "remote-keys-profile", "version": VERSION, "profile": p.to_dict()})


def read_profile(path: Path) -> Profile:
    try:
        d = json.loads(Path(path).read_text("utf-8"))
        if d.get("format") != "remote-keys-profile":
            raise ValueError("这不是 RemoteKeys 方案文件")
        return Profile.from_dict(d["profile"])
    except (KeyError, TypeError, AttributeError) as err:
        raise ValueError(f"方案文件格式错误: {err}") from None


def launch_targets(p: Profile) -> list[str]:
    out = []
    for slot in p.bindings.values():
        for a in slot.values():
            for s in a.get("actions", [a]):
                if s["type"] == "launch":
                    out.append(s["target"])
    return out


def import_profile(cfg: Config, p: Profile, keep_launch: bool = True) -> Profile:
    if not keep_launch:
        clean = Profile(p.id, p.name)
        for b, slot in p.bindings.items():
            for trig, a in slot.items():
                clean.set(b, trig, _strip_launch(a))
        p = clean
    return cfg.add_profile(p.name, p)
