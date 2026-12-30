"""Build a device definition from labelled gesture samples."""
from __future__ import annotations

import math
from statistics import median

from .config import supported_holds
from .decoder import Button, DeviceDef, Gesture, Matcher, Rule

# Tried in order of robustness: movement while held is independent of history.
REL_CANDIDATES = (("drag",), ("pre",), ("drag", "pre"), ("total",))
TOUCH_CANDIDATES = (("drag",), ("start",), ("start", "drag"))


class CalibrationError(ValueError):
    pass


def _center(samples: list[Gesture], name: str):
    pts = [g.feature(name) for g in samples]
    return (round(median(p[0] for p in pts)), round(median(p[1] for p in pts)))


def _fit(groups: dict[str, list[Gesture]], kind: str, feats: tuple[str, ...],
         min_tol: float) -> list[Rule] | None:
    centers = {b: {f: _center(gs, f) for f in feats} for b, gs in groups.items()}
    rules = []
    for b, gs in groups.items():
        spread = max(math.dist(centers[b][f], g.feature(f)) for g in gs for f in feats)
        # Distance to the nearest other button, measured on its most distinct feature.
        gap = min((max(math.dist(centers[b][f], c[f]) for f in feats)
                   for o, c in centers.items() if o != b), default=math.inf)
        if gap <= 2 * spread + 2:
            return None
        tol = max(min_tol, spread * 1.5 + 4)
        tol = min(tol, gap * 0.45)
        if tol < spread:
            return None
        rules.append(Rule(b, kind, features=centers[b], tol=round(tol, 1)))
    return rules


def _exact(groups: dict[str, list[Gesture]], kind: str) -> list[Rule]:
    feats = ("total",) if kind == "rel" else ("start", "drag")
    seen: dict = {}
    rules = []
    for b, gs in groups.items():
        for g in gs:
            sig = tuple(g.feature(f) for f in feats)
            if seen.get(sig, b) != b:
                raise CalibrationError(f"“{seen[sig]}”和“{b}”发出的信号相同，无法区分")
            if sig not in seen:
                seen[sig] = b
                rules.append(Rule(b, kind, features=dict(zip(feats, sig)), tol=0))
    return rules


def learn_rules(samples: dict[str, list[Gesture]], anchored: bool = False) -> list[Rule]:
    rules: list[Rule] = []
    owner: dict[str, str] = {}
    for b, gs in samples.items():
        codes = tuple(dict.fromkeys(g.code for g in gs if g.kind == "key"))
        for c in codes:
            if owner.setdefault(c, b) != b:
                raise CalibrationError(f"“{owner[c]}”和“{b}”发出相同的按键码 {c}")
        if codes:
            rules.append(Rule(b, "key", codes=codes))
    rel = (("pre",), ("drag",), ("drag", "pre")) if anchored else REL_CANDIDATES
    for kind, candidates, min_tol in (("rel", rel, 30), ("touch", TOUCH_CANDIDATES, 120)):
        groups = {b: [g for g in gs if g.kind == kind] for b, gs in samples.items()}
        groups = {b: gs for b, gs in groups.items() if gs}
        if not groups:
            continue
        for feats in candidates:
            fitted = _fit(groups, kind, feats, min_tol)
            if fitted:
                rules += fitted
                break
        else:
            rules += _exact(groups, kind)
    return rules


def build_definition(def_id: str, name: str, hwid: str, buttons: list[Button],
                     samples: dict[str, list[Gesture]], spike: int = 1000,
                     anchored: bool = False, base: DeviceDef | None = None) -> DeviceDef:
    samples = {b: gs for b, gs in samples.items() if gs}
    if not samples:
        raise CalibrationError("还没有录到任何按键")
    labels = {b.id: b.label for b in buttons}
    try:
        rules = learn_rules(samples, anchored)
    except CalibrationError as err:
        msg = str(err)
        for bid, lab in labels.items():
            msg = msg.replace(f"“{bid}”", f"“{lab}”")
        raise CalibrationError(msg) from None
    kept = []
    for b in buttons:
        if b.id in samples:
            hold = "hold" if all(g.kind == "key" for g in samples[b.id]) else b.hold
            kept.append(Button(b.id, b.label, b.slot, hold))
    # Prefer the name; fall back to the hardware id only when there is no name.
    d = DeviceDef(def_id, name or hwid, [name] if name else [],
                  [hwid.lower()] if hwid and not name else [], spike, [(0, 0)], kept, rules,
                  anchored=anchored)
    m = Matcher(d)
    for b, gs in samples.items():
        if any(m.match(g) != b for g in gs):
            raise CalibrationError(f"“{labels.get(b, b)}”的几次采样差异过大，请重新录制")
    if base is not None and anchored:
        _inherit_long(d, base, samples)
    return d


def _inherit_long(d: DeviceDef, base: DeviceDef, samples: dict[str, list[Gesture]]):
    """Carry native long-press signals over from a known definition of the same remote."""
    known = Matcher(base)
    mapping = {}
    for b, gs in samples.items():
        src = {known.match(g) for g in gs}
        if len(src) == 1 and None not in src:
            mapping[src.pop()] = b
    for r in base.rules:
        if r.long and r.button in mapping:
            target = mapping[r.button]
            d.rules.append(Rule(target, r.type, r.codes, dict(r.features), r.tol, True))
            d.button(target).hold = "native"
    for src, target in mapping.items():
        known_btn, new_btn = base.button(src), d.button(target)
        if not (known_btn and new_btn):
            continue
        holds = supported_holds(base, known_btn)
        new_btn.holds = holds
        if new_btn.hold not in holds:
            new_btn.hold = known_btn.hold if known_btn.hold in holds else "none"
