"""Interface every platform backend implements."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..core.events import InputEvent


@dataclass(frozen=True)
class DeviceInfo:
    key: str            # runtime identity of one physical device; never exported
    name: str
    hwid: str = ""      # "vvvv:pppp"
    captured: bool = False
    mode: str = ""      # human readable capture mode
    error: str = ""


@dataclass(frozen=True)
class Check:
    title: str
    ok: bool
    detail: str = ""
    fix_label: str = ""
    fix_url: str = ""


class Listener(Protocol):
    def wants(self, dev: DeviceInfo) -> bool: ...
    def on_devices(self, devices: list[DeviceInfo]) -> None: ...
    def on_event(self, key: str, event: InputEvent) -> None: ...
    def on_events(self, key: str, events: list) -> None: ...


class Backend:
    """Input capture runs on backend threads; output calls come from the engine thread."""
    name = "base"

    def __init__(self, settings=None):
        self.settings = settings
        self.listener: Listener | None = None

    def start(self, listener: Listener):
        self.listener = listener

    def stop(self):
        pass

    def refresh(self):
        """Re-evaluate `listener.wants` for all devices."""

    def checks(self) -> list[Check]:
        return []

    def battery(self, dev: DeviceInfo) -> int | None:
        return None

    def send_keys(self, names: list[str]):
        raise NotImplementedError

    def scroll(self, dx: int, dy: int):
        raise NotImplementedError


class FakeBackend(Backend):
    """In-memory backend for tests and demos."""
    name = "fake"

    def __init__(self, settings=None):
        super().__init__(settings)
        self.available: list[DeviceInfo] = []
        self.sent: list = []

    def start(self, listener):
        super().start(listener)
        self.refresh()

    def plug(self, dev: DeviceInfo):
        self.available.append(dev)
        self.refresh()

    def unplug(self, key: str):
        self.available = [d for d in self.available if d.key != key]
        self.refresh()

    def refresh(self):
        if self.listener:
            self.listener.on_devices([
                DeviceInfo(d.key, d.name, d.hwid, self.listener.wants(d), "模拟")
                for d in self.available])

    def feed(self, key: str, events):
        for e in events:
            self.listener.on_event(key, e)

    def send_keys(self, names):
        self.sent.append(("key", tuple(names)))

    def scroll(self, dx, dy):
        self.sent.append(("scroll", dx, dy))

    def checks(self):
        return [Check("模拟后端", True, "仅用于演示")]
