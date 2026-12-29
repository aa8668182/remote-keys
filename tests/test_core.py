import json
from pathlib import Path

import pytest

from remote_keys.backends.base import DeviceInfo, FakeBackend
from remote_keys.core import config as C
from remote_keys.core import diagnostics, keys
from remote_keys.core.calibrate import CalibrationError, build_definition
from remote_keys.core.decoder import Button, Decoder, DeviceDef, Gesture, Matcher
from remote_keys.core.engine import Engine
from remote_keys.core.events import InputEvent as E, dump_events, load_events
from remote_keys.core.triggers import TriggerEngine

FIX = Path(__file__).parent / "fixtures"


def gesture(t, pre=(0, 0), drag=(0, 0)):
    return [E(t, "rel", "x", pre[0]), E(t, "rel", "y", pre[1]), E(t, "syn"),
            E(t, "btn", "left", 1), E(t, "syn"),
            E(t + .01, "rel", "x", drag[0]), E(t + .01, "rel", "y", drag[1]), E(t + .01, "syn"),
            E(t + .05, "btn", "left", 0), E(t + .05, "syn")]


def real_presses(wants_long=None):
    dec = Decoder(C.builtin_devices()[0], wants_long=wants_long)
    out = [p for e in load_events((FIX / "beauty_r1_real.jsonl").read_text()) for p in dec.feed(e)]
    out += dec.tick(1e9)
    return [(p.button, p.long) for p in out if p.down]


def test_real_recording():
    got = real_presses()
    taps = ["up", "up", "down", "down", "right", "right", "left", "left", "center", "center",
            "media", "media", "media", "center", "right", "left",
            "down", "up", "up", "right", "center", "left", "down", "up"]
    assert got[:24] == [(b, False) for b in taps]
    assert got[24:26] == [("up", True), ("down", True)]
    assert set(got[26:]) == {("media", False)}
    assert real_presses(lambda b: True)[24:] == [("up", True), ("down", True),
                                                 ("right", True), ("left", True)]


def test_deferred_media_tap():
    dec = Decoder(C.builtin_devices()[0], wants_long=lambda b: True)
    evs = [E(0, "key", "volumeup", 1), E(0, "syn"), E(0, "key", "volumeup", 0), E(0, "syn")]
    assert [p for e in evs for p in dec.feed(e)] == []
    assert dec.tick(1)[0].button == "media"


def test_recalibration_keeps_native_long():
    base = C.builtin_devices()[0]
    s = {"a": [Gesture("rel", (160, -541), (0, 320))], "b": [Gesture("rel", (160, -381))]}
    d = build_definition("x", "Beauty-R1", "", [Button("a", "A"), Button("b", "B")], s,
                         anchored=True, base=base)
    assert d.button("a").hold == "native"
    assert Matcher(d).find(Gesture("rel", (160, -541), (0, 500), step=(0, 48))).long


def make_engine(profile="niri"):
    ps = C.default_profiles("linux")
    cfg = C.Config(ps, profile)
    now = [0.0]
    be = FakeBackend()
    be.available.append(DeviceInfo("dev", "Beauty-R1", "0e05:0a00"))
    be.available.append(DeviceInfo("mouse", "MX Master 3", "046d:b023"))
    eng = Engine(cfg, be, clock=lambda: now[0], launcher=lambda t: be.sent.append(("launch", t)))
    eng.start(threaded=False)
    eng.pump()
    return eng, be, now


def test_replay_sample():
    eng, be, now = make_engine()
    eng.config.profile.set("up", "long", {"type": "key", "keys": ["f5"]})
    be.feed("dev", load_events((FIX / "beauty_r1_real.jsonl").read_text()))
    eng.pump()
    sent = [k for _, k in be.sent]
    assert sent[:2] == [("up",), ("up",)]
    assert sent[10:12] == [("meta", "left"), ("meta", "right")]
    assert sent[24] == ("f5",) and sent[25] == ("meta", "right")


def test_only_known_devices_captured_and_pause():
    eng, be, _ = make_engine()
    assert [d.captured for d in eng.devices] == [True, False]
    be.feed("mouse", gesture(0))
    eng.set_paused(True)
    be.feed("dev", gesture(1))
    eng.pump()
    assert be.sent == [] and not any(d.captured for d in eng.devices)
    eng.set_paused(False)
    be.unplug("dev")
    be.plug(DeviceInfo("dev2", "Beauty-R1"))
    be.feed("dev2", gesture(2))
    eng.pump()
    assert be.sent == [("key", ("space",))]


def test_profile_switch_and_double():
    eng, be, now = make_engine("video")
    tap = lambda t: [E(t, "key", "volumeup", 1), E(t, "syn"), E(t, "key", "volumeup", 0), E(t, "syn")]
    be.feed("dev", tap(1.0))
    now[0] = 1.1
    eng.pump()
    assert be.sent == []
    now[0] = 1.5
    eng.pump()
    assert be.sent == [("key", ("mute",))]
    be.feed("dev", tap(2.0) + tap(2.1))
    eng.pump()
    assert eng.config.active == "slides"


def run_triggers(cfg):
    out = []
    return TriggerEngine(lambda b: cfg, lambda b, t: out.append(t)), out


def test_trigger_hold():
    te, out = run_triggers((False, True, "hold"))
    te.press("a", 0); te.release("a", 0.1)
    te.press("a", 1); te.tick(1.6); te.release("a", 2)
    assert out == ["click", "long"]
    te, out = run_triggers((True, True, "hold"))
    te.press("a", 0); te.release("a", .05); te.press("a", .1); te.release("a", .15)
    assert out == ["double"]


def test_trigger_repeat():
    te, out = run_triggers((False, True, "repeat"))
    for t in (0, .3, .6, .9):
        te.press("a", t); te.release("a", t)
    te.tick(3)
    te.press("a", 4); te.release("a", 4); te.tick(5)
    assert out == ["long", "click"]


def test_calibration_prefers_drag():
    btns = [Button("up", "上"), Button("down", "下"), Button("m", "M")]
    s = {"up": [Gesture("rel", (100, 5), (0, 300)), Gesture("rel", (-400, 80), (0, 300))],
         "down": [Gesture("rel", (7, 7), (0, -300)), Gesture("rel", (300, 0), (0, -290))],
         "m": [Gesture("key", code="homepage")]}
    d = DeviceDef.from_dict(build_definition("x", "Foo", "1234:5678", btns, s).to_dict())
    assert set(d.rules[1].features) == {"drag"}
    assert d.button("m").hold == "hold"
    assert d.matches("foo") and not d.matches("foobar")
    dec = Decoder(d)
    assert dec.feed(gesture(0)[0]) == []
    out = [p for e in gesture(1, (55, 66), (3, 295)) for p in dec.feed(e)]
    assert out[0].button == "up"


def test_calibration_uses_pre_and_rejects_conflicts():
    btns = [Button("a", "甲"), Button("b", "乙")]
    d = build_definition("x", "R", "", btns, {"a": [Gesture("rel", (0, -30))], "b": [Gesture("rel", (0, -350))]})
    assert set(d.rules[0].features) == {"pre"}
    with pytest.raises(CalibrationError, match="甲"):
        build_definition("x", "R", "", btns, {"a": [Gesture("rel")], "b": [Gesture("rel")]})


def test_touch_calibration():
    btns = [Button("up", "上"), Button("down", "下")]
    d = build_definition("x", "T", "", btns, {"up": [Gesture("touch", start=(500, 500))],
                                              "down": [Gesture("touch", start=(500, 2000))]})
    dec = Decoder(d)
    evs = [E(0, "btn", "touch", 1), E(0, "abs", "x", 510), E(0, "abs", "y", 1990), E(0, "syn"),
           E(.1, "btn", "touch", 0), E(.1, "abs", "x", 0), E(.1, "abs", "y", 0), E(.1, "syn")]
    assert [p for e in evs for p in dec.feed(e)][0].button == "down"


def test_config_roundtrip_and_recovery(tmp_path):
    path = tmp_path / "c.json"
    cfg = C.Config.default()
    p = cfg.add_profile("我的", cfg.profiles[0])
    p.set("up", "double", {"type": "launch", "target": "/usr/bin/foo"})
    cfg.active = p.id
    C.save_config(cfg, path)
    again, warn = C.load_config(path)
    assert warn is None and again.to_dict() == cfg.to_dict()
    C.export_profile(p, tmp_path / "p.json")
    imp = C.read_profile(tmp_path / "p.json")
    assert C.launch_targets(imp) == ["/usr/bin/foo"]
    assert C.import_profile(cfg, imp, keep_launch=False).get("up", "double") is None
    path.write_text("{oops")
    _, warn = C.load_config(path)
    assert warn and (tmp_path / "c.broken.json").exists()


def test_invalid_actions():
    for a in ({"type": "key", "keys": ["nope"]}, {"type": "shell"}, {"type": "scroll"},
              {"type": "alternate", "actions": []}):
        with pytest.raises(ValueError):
            C.validate_action(a)


def test_key_codes_unique():
    ks = keys.all_keys()
    for attr in ("linux", "win", "mac"):
        codes = [getattr(k, attr) for k in ks if getattr(k, attr) is not None]
        assert len(codes) == len(set(codes)), attr


def test_redact_and_roundtrip():
    s = diagnostics.redact("dev AA:BB:CC:DD:EE:FF and _aabbccddeeff&col01")
    assert "EE:FF" not in s and "aabbccddeeff" not in s
    evs = gesture(5, (1, 2), (3, 4))
    assert [e.value for e in load_events(dump_events(evs))] == [e.value for e in evs]


def test_real_double_presses():
    eng, be, now = make_engine()
    eng.config.settings.double_ms = 300
    eng.apply_settings()
    for b in ("up", "down", "center"):
        eng.config.profile.set(b, "double", {"type": "key", "keys": ["f6"]})
    fired = []
    eng.observe(lambda topic, d: fired.append(d[:2]) if topic == "action" else None)
    for e in load_events((FIX / "beauty_r1_double.jsonl").read_text()):
        while now[0] + 0.02 < e.t:
            now[0] += 0.02
            eng.pump()
        now[0] = e.t
        be.feed("dev", [e])
        eng.pump()
    now[0] += 2
    eng.pump()
    assert fired == [("back", "click")] * 3 + [("up", "double")] * 2 + [("up", "click")] + \
        [("down", "double")] * 2 + [("center", "double")] * 2 + [("back", "click")]


def test_migrate_v1():
    d = C.Config(C.default_profiles("linux"), "niri").to_dict()
    d["version"], d["settings"]["double_ms"] = 1, 300
    cfg = C.Config.from_dict(d)
    assert cfg.settings.double_ms == 400
