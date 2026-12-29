"""Normalized input events shared by every backend."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Iterator

REL = "rel"    # code: x | y | wheel | hwheel ; value: delta (y grows downward)
ABS = "abs"    # code: x | y ; value: absolute position
BTN = "btn"    # code: left | right | middle | touch ; value: 1 down, 0 up
KEY = "key"    # code: key name ; value: 1 down, 0 up, 2 autorepeat
SYN = "syn"    # end of one report frame

KINDS = (REL, ABS, BTN, KEY, SYN)


@dataclass(frozen=True, slots=True)
class InputEvent:
    t: float
    kind: str
    code: str = ""
    value: int = 0

    def to_list(self) -> list:
        return [round(self.t, 4), self.kind, self.code, self.value]

    @classmethod
    def from_list(cls, row) -> "InputEvent":
        t, kind, code, value = row
        if kind not in KINDS:
            raise ValueError(f"unknown event kind: {kind}")
        return cls(float(t), kind, str(code), int(value))

    def describe(self) -> str:
        if self.kind in (BTN, KEY):
            state = {0: "松开", 1: "按下", 2: "重复"}.get(self.value, str(self.value))
            return f"{self.kind.upper()} {self.code} {state}"
        return f"{self.kind.upper()} {self.code}={self.value}"


def dump_events(events: Iterable[InputEvent]) -> str:
    events = list(events)
    t0 = events[0].t if events else 0.0
    return "".join(
        json.dumps(InputEvent(e.t - t0, e.kind, e.code, e.value).to_list()) + "\n"
        for e in events
    )


def load_events(text: str) -> Iterator[InputEvent]:
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            yield InputEvent.from_list(json.loads(line))
