"""Turn raw pointer gestures and key codes into logical remote buttons."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import events as ev
from .events import InputEvent

Vec = tuple[int, int]


@dataclass(frozen=True)
class Gesture:
    """One observed physical press."""
    kind: str                      # "rel" | "touch" | "key"
    pre: Vec = (0, 0)              # movement before the pointer button went down
    drag: Vec = (0, 0)             # movement while it was held
    start: Vec = (0, 0)            # absolute start (touch only)
    code: str = ""                 # key name (key only)
    duration: float = 0.0
    step: Vec = (0, 0)             # largest single movement while held

    @property
    def total(self) -> Vec:
        return (self.pre[0] + self.drag[0], self.pre[1] + self.drag[1])

    def feature(self, name: str) -> Vec:
        return getattr(self, name)

    def describe(self) -> str:
        if self.kind == "key":
            return f"按键码 {self.code}"
        if self.kind == "touch":
            return f"触控 起点{self.start} 拖动{self.drag}"
        return f"拖动{self.drag} 前置{self.pre} 合计{self.total}"


@dataclass(frozen=True)
class Press:
    button: str
    down: bool
    t: float
    gesture: Gesture | None = None
    long: bool = False             # the remote itself reported a long press
    start: float | None = None     # when the gesture began


@dataclass
class Button:
    id: str
    label: str
    slot: str = "extra"            # up down left right center side wide extra
    hold: str = "none"             # none | hold | repeat | native
    holds: list[str] = field(default_factory=list)  # modes this button can actually produce

    def to_dict(self) -> dict:
        d = {"id": self.id, "label": self.label, "slot": self.slot, "hold": self.hold}
        if self.holds:
            d["holds"] = list(self.holds)
        return d


FEATURES = ("drag", "pre", "total", "start", "step")


def _vec(v) -> Vec:
    x, y = v
    return int(x), int(y)


@dataclass
class Rule:
    button: str
    type: str                      # key | rel | touch | legacy
    codes: tuple[str, ...] = ()
    features: dict[str, Vec] = field(default_factory=dict)
    tol: float = 0.0
    long: bool = False

    def to_dict(self) -> dict:
        d: dict = {"button": self.button, "type": self.type}
        if self.type == "key":
            d["codes"] = list(self.codes)
        else:
            d.update({k: list(v) for k, v in self.features.items()})
            if self.type != "legacy":
                d["tol"] = self.tol
        if self.long:
            d["long"] = True
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Rule":
        typ = d["type"]
        if typ not in ("key", "rel", "touch", "legacy"):
            raise ValueError(f"未知规则类型: {typ}")
        feats = {k: _vec(d[k]) for k in FEATURES if k in d}
        if typ == "legacy" and "total" not in feats:
            raise ValueError("legacy 规则缺少 total")
        if typ in ("rel", "touch") and not feats:
            raise ValueError("规则缺少特征")
        return cls(str(d["button"]), typ, tuple(map(str, d.get("codes", ()))), feats,
                   float(d.get("tol", 0)), bool(d.get("long", False)))

    def score(self, g: Gesture) -> float | None:
        """Distance to the gesture, or None when it does not match."""
        if self.type != g.kind:
            return None
        worst = 0.0
        for name, ref in self.features.items():
            dist = math.dist(ref, g.feature(name))
            if dist > self.tol:
                return None
            worst = max(worst, dist)
        return worst


@dataclass
class DeviceDef:
    id: str
    name: str
    names: list[str] = field(default_factory=list)   # case-insensitive substrings
    ids: list[str] = field(default_factory=list)     # "vvvv:pppp"
    spike: int = 1000
    offsets: list[Vec] = field(default_factory=lambda: [(0, 0)])
    buttons: list[Button] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    builtin: bool = False
    # The remote parks the pointer in a corner (a spike) before each gesture and
    # then moves to a button-specific spot. `pre` is measured from that reset and
    # remembered, because a repeated press may skip repositioning.
    anchored: bool = False

    def matches(self, name: str, hwid: str = "") -> bool:
        low = (name or "").lower()
        for n in self.names:
            n = n.lower()
            # Calibrated definitions match exactly so a short name cannot capture other devices.
            if n and (n in low if self.builtin else n == low):
                return True
        return bool(hwid) and hwid.lower() in self.ids

    def button(self, bid: str) -> Button | None:
        return next((b for b in self.buttons if b.id == bid), None)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name,
            "match": {"names": self.names, "ids": self.ids},
            "spike": self.spike,
            "legacy_offsets": [list(o) for o in self.offsets],
            "buttons": [b.to_dict() for b in self.buttons],
            "rules": [r.to_dict() for r in self.rules],
            "anchored": self.anchored,
        }

    @classmethod
    def from_dict(cls, d: dict, builtin: bool = False) -> "DeviceDef":
        match = d.get("match", {})
        buttons = [Button(str(b["id"]), str(b.get("label", b["id"])),
                          b.get("slot", "extra"), b.get("hold", "none"),
                          [str(m) for m in b.get("holds", []) if m in ("none", "hold", "repeat", "native")])
                   for b in d.get("buttons", [])]
        known = {b.id for b in buttons}
        rules = [Rule.from_dict(r) for r in d.get("rules", [])]
        for r in rules:
            if r.button not in known:
                raise ValueError(f"规则引用了不存在的按键: {r.button}")
        return cls(str(d["id"]), str(d.get("name", d["id"])),
                   [str(n) for n in match.get("names", []) if n],
                   [str(i).lower() for i in match.get("ids", []) if i],
                   int(d.get("spike", 1000)),
                   [_vec(o) for o in d.get("legacy_offsets", [[0, 0]])],
                   buttons, rules, builtin, bool(d.get("anchored", False)))


class Matcher:
    def __init__(self, definition: DeviceDef):
        self.rules = [r for r in definition.rules if r.type in ("rel", "touch")]
        self.keys = {c: r.button for r in definition.rules
                     if r.type == "key" and not r.long for c in r.codes}
        # Codes that mean "long press of another button" when repeated.
        self.hold_keys = {c: r.button for r in definition.rules
                          if r.type == "key" and r.long for c in r.codes}
        self.legacy: dict[Vec, str] = {}
        for r in definition.rules:
            if r.type == "legacy":
                bx, by = r.features["total"]
                for ox, oy in definition.offsets:
                    self.legacy.setdefault((bx + ox, by + oy), r.button)

    def find(self, g: Gesture, long_only: bool = False) -> Rule | None:
        best, best_score = None, (math.inf, 0)
        for r in self.rules:
            if long_only and not r.long:
                continue
            s = r.score(g)
            if s is not None:
                score = (s, -len(r.features))   # prefer the more specific rule
                if score < best_score:
                    best, best_score = r, score
        return best

    def match(self, g: Gesture) -> str | None:
        if g.kind == "key":
            return self.keys.get(g.code)
        r = self.find(g)
        if r:
            return r.button
        return self.legacy.get(g.total) if g.kind == "rel" else None


class Segmenter:
    """Split a stream of events into gestures. Frames end with SYN."""

    def __init__(self, spike: int = 1000, anchored: bool = False, track_moves: bool = False):
        self.spike = spike
        self.anchored = anchored
        self.track_moves = track_moves
        self.reset()

    def reset(self):
        self.frame: list[InputEvent] = []
        self.pre = [0, 0]
        self.drag = [0, 0]
        self.step = (0, 0)
        self.saw_spike = False
        self.pre_fresh = False          # pre was reset by a spike for the gesture now arriving
        self.abs = [0, 0]
        self.has_abs = False
        self.start: Vec = (0, 0)
        self.down = False
        self.t_down = 0.0
        self.keys_down: dict[str, float] = {}

    def feed(self, e: InputEvent) -> list[tuple[str, Gesture, float]]:
        """Return (phase, gesture, t) tuples; phase is down, repeat or up."""
        if e.kind != ev.SYN:
            self.frame.append(e)
            return []
        frame, self.frame = self.frame, []
        out: list[tuple[str, Gesture, float]] = []
        for f in frame:
            if f.kind == ev.ABS and f.code in ("x", "y"):
                self.abs[0 if f.code == "x" else 1] = f.value
                self.has_abs = True
        if self.down and self.has_abs:
            releasing = any(f.kind == ev.BTN and not f.value for f in frame)
            # Some touch remotes zero their coordinates in the release frame.
            if not (releasing and self.abs == [0, 0]):
                self.drag = [self.abs[0] - self.start[0], self.abs[1] - self.start[1]]
        moved = [0, 0]
        for f in frame:
            if f.kind == ev.REL and f.code in ("x", "y"):
                i = 0 if f.code == "x" else 1
                if self.spike and abs(f.value) >= self.spike:
                    self.saw_spike = True
                    if self.anchored and not self.down:
                        self.pre = [0, 0]
                        self.pre_fresh = True
                    continue
                acc = self.drag if self.down else self.pre
                acc[i] += f.value
                if self.down:
                    moved[i] += f.value
                    moved_sq = moved[0] * moved[0] + moved[1] * moved[1]
                    if moved_sq > self.step[0] * self.step[0] + self.step[1] * self.step[1]:
                        self.step = (moved[0], moved[1])
            elif f.kind == ev.BTN and f.code in ("left", "touch"):
                if f.value and not self.down:
                    self.down, self.t_down = True, f.t
                    self.drag, self.step, moved = [0, 0], (0, 0), [0, 0]
                    self.start = (self.abs[0], self.abs[1])
                    out.append(("down", self._gesture(f.t), f.t))
                elif not f.value and self.down:
                    self.down = False
                    out.append(("up", self._gesture(f.t), f.t))
                    self.drag = [0, 0]
                    self.pre_fresh = False
                    if not (self.anchored and self.saw_spike):
                        self.pre = [0, 0]
            elif f.kind == ev.BTN:
                self._key(f"btn_{f.code}", f, out)
            elif f.kind == ev.KEY:
                self._key(f.code, f, out)
        if self.track_moves and self.down and any(moved):
            out.append(("move", self._gesture(frame[-1].t), frame[-1].t))
        return out

    def _gesture(self, t: float) -> Gesture:
        dur = t - self.t_down
        drag = (self.drag[0], self.drag[1])
        if self.has_abs:
            return Gesture("touch", drag=drag, start=self.start, duration=dur)
        return Gesture("rel", pre=(self.pre[0], self.pre[1]), drag=drag, duration=dur, step=self.step)

    def _key(self, code, f, out):
        if f.value == 1 and code not in self.keys_down:
            self.keys_down[code] = f.t
            out.append(("down", Gesture("key", code=code), f.t))
        elif f.value == 2 and code in self.keys_down:
            out.append(("repeat", Gesture("key", code=code,
                                          duration=f.t - self.keys_down[code]), f.t))
        elif f.value == 0 and code in self.keys_down:
            dur = f.t - self.keys_down.pop(code)
            out.append(("up", Gesture("key", code=code, duration=dur), f.t))


class Decoder:
    HOLD_GAP = 0.8   # max seconds between repeated key codes of one long press

    def __init__(self, definition: DeviceDef, on_gesture=None, wants_long=None, allow_early=None):
        self.definition = definition
        self.matcher = Matcher(definition)
        self.seg = Segmenter(definition.spike, definition.anchored,
                             any(r.long for r in self.matcher.rules))
        self.on_gesture = on_gesture   # callback(gesture, button_or_None)
        self.wants_long = wants_long or (lambda b: False)
        self.allow_early = allow_early or (lambda b: False)
        self.pointer_long = {r.button for r in self.matcher.rules if r.long}
        self.held: set[str] = set()
        self.fired = False             # click or long press already emitted for this gesture
        self.deferred: tuple[str, float] | None = None
        self.repeating: tuple[str, float] | None = None

    def feed(self, e: InputEvent) -> list[Press]:
        out = self.tick(e.t)
        for phase, g, t in self.seg.feed(e):
            if g.kind == "key":
                out += self._key(phase, g, t)
                continue
            if phase == "down":
                self.fired = False
                early = self._early_button(g)
                if early:
                    self.fired = True
                    out += [Press(early, True, t, g, start=t), Press(early, False, t, g)]
            elif phase == "move" and not self.fired:
                r = self.matcher.find(g, long_only=True)
                if r:
                    self.fired = True
                    out.append(Press(r.button, True, t, g, long=True))
            elif phase == "up":
                r = self.matcher.find(g)
                b = r.button if r else self.matcher.match(g)
                if self.on_gesture:
                    self.on_gesture(g, b)
                if b and not self.fired:
                    if r and r.long:
                        out.append(Press(b, True, t, g, long=True))
                    else:
                        out += [Press(b, True, t, g, start=t - g.duration), Press(b, False, t, g)]
                self.fired = False
        return out

    def _early_button(self, g: Gesture) -> str | None:
        """Button known from the pre-press position, before the drag finishes.

        Only used after a fresh corner reset, and only when that position belongs
        to one button which has no pointer long-press to wait for.
        """
        if g.kind != "rel" or not self.seg.pre_fresh:
            return None
        found = set()
        for r in self.matcher.rules:
            if r.long or "pre" not in r.features:
                continue
            if math.dist(r.features["pre"], g.pre) <= r.tol:
                found.add(r.button)
        if len(found) != 1:
            return None
        button = next(iter(found))
        if button in self.pointer_long:
            return None
        btn = self.definition.button(button)
        if btn and btn.hold in ("hold", "repeat"):
            return None
        if not self.allow_early(button):
            return None
        return button

    def _key(self, phase, g, t) -> list[Press]:
        b = self.matcher.match(g)
        hold = self.matcher.hold_keys.get(g.code)
        if phase == "down" and self.deferred and self.deferred[0] != g.code:
            # A different code arrived: the waiting press was a normal tap.
            out = self._flush(self.deferred[1])
        else:
            out = []
        if hold and self.wants_long(hold):
            if phase != "down":
                if phase == "up" and self.on_gesture:
                    self.on_gesture(g, hold if self.repeating else b)
                return out
            if self.repeating and self.repeating[0] == g.code:
                self.repeating = (g.code, t)
                return out
            if self.deferred and self.deferred[0] == g.code:
                self.deferred, self.repeating = None, (g.code, t)
                return out + [Press(hold, True, t, g, long=True)]
            self.repeating = None
            self.deferred = (g.code, t)
            return out
        if phase == "down" and b:
            self.held.add(b)
            return out + [Press(b, True, t, g)]
        if phase == "up":
            if self.on_gesture:
                self.on_gesture(g, b)
            if b and b in self.held:
                self.held.discard(b)
                return out + [Press(b, False, t, g)]
        return out

    def _flush(self, t) -> list[Press]:
        if not self.deferred:
            return []
        code, when = self.deferred
        self.deferred = None
        b = self.matcher.keys.get(code)
        g = Gesture("key", code=code)
        # Keep the original press time so a later flush still falls inside the double-click window.
        return [Press(b, True, when, g, start=when), Press(b, False, when, g)] if b else []

    def busy_since(self, now: float) -> float | None:
        """Start time of input that may still become a second click."""
        starts = []
        if self.seg.down and not self.fired and now - self.seg.t_down < 1.0:
            starts.append(self.seg.t_down)
        if self.deferred:
            # A deferred volume code is not classified until HOLD_GAP later.
            starts.append(self.deferred[1] - 1e-4)
        return min(starts) if starts else None

    def deadline(self) -> float | None:
        return self.deferred[1] + self.HOLD_GAP if self.deferred else None

    def tick(self, t) -> list[Press]:
        if self.repeating and t - self.repeating[1] > self.HOLD_GAP:
            self.repeating = None
        if self.deferred and t - self.deferred[1] >= self.HOLD_GAP:
            return self._flush(t)
        return []

    def reset(self, t: float = 0.0) -> list[Press]:
        out = [Press(b, False, t) for b in self.held]
        self.held.clear()
        self.deferred = self.repeating = None
        self.fired = False
        self.seg.reset()
        return out
