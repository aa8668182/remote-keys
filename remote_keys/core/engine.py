"""Wires backend input through decoding and triggers to actions."""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque

from ..backends.base import Backend, DeviceInfo
from . import events as ev
from .actions import ActionRunner, launch
from .config import Config
from .decoder import Decoder, DeviceDef, Gesture
from .events import InputEvent
from .triggers import DOUBLE, LONG, Timing, TriggerEngine

log = logging.getLogger(__name__)


class Engine:
    """Observers receive (topic, payload) on the engine thread.

    Topics: devices, raw, gesture, press, action, profile, error, paused.
    Hold `lock` while mutating `config` from another thread.
    """

    def __init__(self, config: Config, backend: Backend, clock=time.monotonic, launcher=launch):
        self.config = config
        self.backend = backend
        self.clock = clock
        self.lock = threading.RLock()
        self.observers: list = []
        self.devices: list[DeviceInfo] = []
        self.defs: list[DeviceDef] = config.all_devices()
        self.decoders: dict[str, Decoder] = {}
        self.paused = False
        self.test_mode = False               # decode but do not execute
        self.calibrating: str | None = None  # device key being calibrated
        self.recording: list[InputEvent] | None = None
        self.report_raw = False
        self.recent: deque[str] = deque(maxlen=200)
        self.current_def: DeviceDef = self.defs[0]
        self.runner = ActionRunner(backend, self.switch_profile, launcher)
        self.triggers = TriggerEngine(self._trigger_config, self._fire)
        self.apply_settings()
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._running = False

    # ---- lifecycle -------------------------------------------------
    def start(self, threaded: bool = True):
        self._running = True
        if threaded:
            self._thread = threading.Thread(target=self._loop, name="engine", daemon=True)
            self._thread.start()
        self.backend.start(self)

    def stop(self):
        self.backend.stop()
        self._running = False
        self._q.put(None)
        if self._thread:
            self._thread.join(2)
            self._thread = None

    def _loop(self):
        while self._running:
            with self.lock:
                ds = [self._trigger_clock(self.clock(), peek=True)] + [d.deadline() for d in self.decoders.values()]
                deadline = min((d for d in ds if d is not None), default=None)
            timeout = 0.5 if deadline is None else max(0.0, min(0.5, deadline - self.clock()))
            try:
                item = self._q.get(timeout=timeout)
            except queue.Empty:
                item = ("tick",)
            if item is not None:
                self._handle(item)

    def pump(self):
        """Process queued work synchronously (unthreaded use)."""
        while not self._q.empty():
            item = self._q.get_nowait()
            if item is not None:
                self._handle(item)
        self._handle(("tick",))

    # ---- backend listener -----------------------------------------
    def definition_for(self, dev: DeviceInfo) -> DeviceDef | None:
        return next((d for d in self.defs if d.matches(dev.name, dev.hwid)), None)

    def wants(self, dev: DeviceInfo) -> bool:
        if self.calibrating == dev.key:
            return True
        return not self.paused and self.definition_for(dev) is not None

    def on_devices(self, devices):
        self._q.put(("devices", list(devices)))

    def on_event(self, key, event):
        self._q.put(("event", key, event))

    def on_events(self, key, events):
        self._q.put(("events", key, events))

    # ---- controls --------------------------------------------------
    def observe(self, fn):
        self.observers.append(fn)

    def _notify(self, topic, payload=None):
        for fn in self.observers:
            try:
                fn(topic, payload)
            except Exception:
                log.exception("observer failed")

    def saw_anchor(self, key: str) -> bool:
        dec = self.decoders.get(key)
        return bool(dec and dec.seg.saw_spike)

    def apply_settings(self):
        s = self.config.settings
        self.triggers.timing = Timing(double=s.double_ms / 1000, long=s.long_ms / 1000,
                                      repeat_gap=max(0.45, s.long_ms / 1000))

    def set_paused(self, paused: bool):
        with self.lock:
            self.paused = paused
            self.triggers.reset()
        self.backend.refresh()
        self._notify("paused", paused)

    def set_calibrating(self, key: str | None):
        with self.lock:
            self.calibrating = key
            self.triggers.reset()
            self.decoders.clear()
            self._sync_decoders()
        self.backend.refresh()

    def reload_devices(self):
        with self.lock:
            self.defs = self.config.all_devices()
            self.decoders.clear()
            self.current_def = next((d for d in self.defs if d.id == self.current_def.id), self.defs[0])
            self._sync_decoders()
        self.backend.refresh()

    def switch_profile(self, target: str = "next"):
        with self.lock:
            ps = self.config.profiles
            if target == "next":
                idx = next((i for i, p in enumerate(ps) if p.id == self.config.active), 0)
                target = ps[(idx + 1) % len(ps)].id
            if not self.config.find(target):
                self._notify("error", "要切换的方案已被删除")
                return
            self.config.active = target
        self._notify("profile", target)

    # ---- processing ------------------------------------------------
    def _handle(self, item):
        try:
            with self.lock:
                kind = item[0]
                if kind == "event":
                    self._event(item[1], item[2])
                elif kind == "events":
                    for event in item[2]:
                        self._event(item[1], event)
                elif kind == "devices":
                    self.devices = item[1]
                    self._sync_decoders()
                    self._notify("devices", self.devices)
                else:
                    now = self.clock()
                    for dec in list(self.decoders.values()):
                        self._dispatch(dec, dec.tick(now))
                    self.triggers.tick(self._trigger_clock(now))
        except Exception as err:
            log.exception("engine error")
            self._notify("error", str(err))

    def _trigger_clock(self, now, peek=False):
        # Hold pending clicks while a possible second press is still arriving.
        busy = [s for d in self.decoders.values() if (s := d.busy_since(now)) is not None]
        if peek:
            return None if busy else self.triggers.next_deadline()
        return min([now, *busy])

    def _sync_decoders(self):
        live = {d.key: d for d in self.devices if d.captured}
        for key in list(self.decoders):
            if key not in live:
                self.decoders.pop(key)
                self.triggers.reset()
        for key, dev in live.items():
            if key not in self.decoders:
                d = self.definition_for(dev) or DeviceDef("unknown", dev.name)
                if key == self.calibrating:
                    # Record anchored offsets; harmless when the remote never resets.
                    d = DeviceDef(d.id, d.name, spike=d.spike, buttons=d.buttons,
                                  rules=d.rules, offsets=d.offsets, anchored=True)
                early = None if key == self.calibrating else (
                    lambda b: self.config.profile.get(b, DOUBLE) is None)
                self.decoders[key] = Decoder(d, lambda g, b, k=key: self._gesture(k, g, b),
                                             lambda b: self.config.profile.get(b, LONG) is not None,
                                             early)
                if d.id != "unknown":
                    self.current_def = d

    def _event(self, key: str, e: InputEvent):
        dec = self.decoders.get(key)
        if dec is None:
            return
        if self.recording is not None:
            self.recording.append(e)
        if e.kind != ev.SYN and self.report_raw:
            self._notify("raw", e)
        self._dispatch(dec, dec.feed(e))

    def _dispatch(self, dec, presses):
        if self.calibrating is not None or self.paused:
            return
        if presses:
            self.current_def = dec.definition
        for p in presses:
            if p.long:
                self._notify("press", p.button)
                if self.config.profile.get(p.button, LONG):
                    self.triggers.reset()
                    self._fire(p.button, LONG)
            elif p.down:
                self._notify("press", p.button)
                self.triggers.press(p.button, p.t, p.start)
            else:
                self.triggers.release(p.button, p.t)

    def _gesture(self, key: str, g: Gesture, button: str | None):
        self.recent.append(f"{g.describe()} {g.duration * 1000:.0f}ms -> {button or '未识别'}")
        self._notify("gesture", (key, g, button))

    def _trigger_config(self, b: str):
        p = self.config.profile
        btn = self.current_def.button(b)
        mode = btn.hold if btn else "none"
        return bool(p.get(b, DOUBLE)), bool(p.get(b, LONG)) and mode != "none", mode

    def _fire(self, b: str, trig: str):
        p = self.config.profile
        action = p.get(b, trig)
        self._notify("action", (b, trig, action))
        if action and not self.test_mode:
            try:
                self.runner.run(action, (p.id, b, trig))
            except Exception as err:
                log.warning("action failed: %s", err)
                self._notify("error", f"执行动作失败：{err}")
