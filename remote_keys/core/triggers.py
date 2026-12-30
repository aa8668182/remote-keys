"""Distinguish click, double click and long press."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

CLICK, DOUBLE, LONG = "click", "double", "long"
TRIGGERS = (CLICK, DOUBLE, LONG)


@dataclass
class Timing:
    double: float = 0.40     # max gap between two clicks
    long: float = 0.55       # hold duration
    repeat_gap: float = 0.6  # max gap between repeated gestures of one long press


@dataclass
class _State:
    pending_until: float | None = None   # waiting for a second press
    long_at: float | None = None         # hold deadline
    is_down: bool = False
    consumed: bool = False               # long already fired for this hold
    second: bool = False                 # current press is the second of a pair
    repeat_until: float | None = None    # swallowing repeats after a long press


class TriggerEngine:
    """`config(button) -> (has_double, has_long, hold_mode)`; `emit(button, trigger)`."""

    def __init__(self, config: Callable[[str], tuple[bool, bool, str]],
                 emit: Callable[[str, str], None], timing: Timing | None = None):
        self.config, self.emit = config, emit
        self.timing = timing or Timing()
        self.states: dict[str, _State] = {}

    def reset(self):
        self.states.clear()

    def next_deadline(self) -> float | None:
        ds = [d for s in self.states.values()
              for d in (s.pending_until, s.long_at, s.repeat_until) if d is not None]
        return min(ds) if ds else None

    def tick(self, now: float):
        for b, s in list(self.states.items()):
            if s.long_at is not None and now >= s.long_at:
                s.long_at, s.consumed, s.second = None, True, False
                self.emit(b, LONG)
            if s.pending_until is not None and now >= s.pending_until:
                s.pending_until = None
                self.emit(b, CLICK)
            if s.repeat_until is not None and now >= s.repeat_until:
                s.repeat_until = None

    def press(self, b: str, t: float, start: float | None = None):
        """`start` is when a gesture began; the double-click gap is measured up to it."""
        self.tick((t if start is None else min(start, t)) - 1e-4)
        # Another button ends any pending click so actions keep their order.
        for other, o in self.states.items():
            if other != b and o.pending_until is not None:
                o.pending_until = None
                self.emit(other, CLICK)
        s = self.states.setdefault(b, _State())
        has_double, has_long, mode = self.config(b)
        s.is_down, s.consumed = True, False

        if has_long and mode == "repeat":
            if s.repeat_until is not None:
                s.repeat_until = t + self.timing.repeat_gap
            elif s.pending_until is not None:
                s.pending_until = None
                s.repeat_until = t + self.timing.repeat_gap
                self.emit(b, LONG)
            else:
                s.pending_until = t + self.timing.repeat_gap
            return

        if s.pending_until is not None:
            s.pending_until, s.second = None, True
        if has_long and mode == "hold":
            s.long_at = t + self.timing.long
            return
        self._click(b, s, t, has_double)

    def release(self, b: str, t: float):
        self.tick(t)
        s = self.states.get(b)
        if not s or not s.is_down:
            return
        s.is_down = False
        if s.long_at is not None:
            s.long_at = None
            self._click(b, s, t, self.config(b)[0])

    def _click(self, b, s, t, has_double):
        if s.second:
            s.second = False
            self.emit(b, DOUBLE)
        elif has_double:
            s.pending_until = t + self.timing.double
        else:
            self.emit(b, CLICK)
