import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from remote_keys.backends.base import DeviceInfo, FakeBackend
from remote_keys.core import config as C
from remote_keys.core.decoder import Gesture
from remote_keys.core.engine import Engine
from remote_keys.core.events import InputEvent as E
from remote_keys.ui.action_editor import ActionForm, KeyRecorder
from remote_keys.ui.calibrate_dialog import CalibrateDialog
from remote_keys.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    a = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    a.processEvents()
    return a


@pytest.fixture
def win(app, tmp_path):
    be = FakeBackend(); be.available.append(DeviceInfo("d", "Beauty-R1"))
    eng = Engine(C.Config(C.default_profiles("linux"), "niri"), be)
    w = MainWindow(eng, tmp_path / "c.json")
    eng.start(threaded=False); eng.pump(); app.processEvents()
    yield w
    w.quitting = True; w.close()


def test_unavailable_long_press_is_disabled(win):
    win.remote.select("center")
    win._refresh_editor()
    assert not win.trig_btns["long"].isEnabled()
    assert not win.trig_clear["long"].isEnabled()
    assert win.trig_btns["long"].text() == "此键无法长按"
    assert not win.hold_box.isEnabled()
    assert [win.hold_box.itemData(i) for i in range(win.hold_box.count())] == ["none"]
    assert win.trig_btns["click"].isEnabled() and win.trig_btns["double"].isEnabled()
    win.remote.select("media")
    win._refresh_editor()
    assert not win.trig_btns["long"].isEnabled() and not win.hold_box.isEnabled()
    win.remote.select("up")
    win._refresh_editor()
    assert win.trig_btns["long"].isEnabled()
    assert not win.hold_box.isEnabled()
    assert win.hold_box.currentData() == "native"
    assert not win.long_spin.isEnabled()


def test_edit_and_persist(win, app, tmp_path):
    assert "已连接" in win.status.text()
    win.remote.select("up")
    win._set_action("double", {"type": "key", "keys": ["ctrl", "c"]})
    assert C.load_config(tmp_path / "c.json")[0].profile.get("up", "double")["keys"] == ["ctrl", "c"]
    win.test_box.setChecked(True)
    win.engine.backend.feed("d", [E(1, "btn", "left", 1), E(1, "syn"), E(1.1, "btn", "left", 0), E(1.1, "syn")])
    win.engine.pump(); app.processEvents()
    assert win.remote.current == "center" and "空格" in win.last_action.text()
    assert win.engine.backend.sent == []
    win.engine.switch_profile("media"); app.processEvents()
    assert win.profile_box.currentText() == "媒体控制"
    win.engine.set_paused(True); win.engine.pump(); app.processEvents()
    assert win.pause_btn.text() == "恢复接管"


def test_action_form_roundtrip(app):
    f = ActionForm({"p": "P"})
    for a in ({"type": "none"}, {"type": "key", "keys": ["ctrl", "shift", "t"]},
              {"type": "key", "keys": ["mute"]}, {"type": "key", "keys": ["meta"]},
              {"type": "scroll", "dx": 0, "dy": -4}, {"type": "launch", "target": "firefox"},
              {"type": "profile", "target": "p"},
              {"type": "alternate", "actions": [{"type": "key", "keys": ["a"]}, {"type": "key", "keys": ["b"]}]}):
        f.set_action(a)
        assert f.action() == a


def test_recorder(app):
    r = KeyRecorder(); got = []
    r.recorded.connect(got.append); r.show(); r.click()
    QTest.keyClick(r, Qt.Key_K, Qt.AltModifier)
    assert got == [["alt", "k"]]
    r.click(); QTest.keyClick(r, Qt.Key_Escape)
    assert got[-1] == ["esc"]


def test_calibration_dialog(win):
    dlg = CalibrateDialog(win.engine, win.engine.devices[0])
    assert win.engine.calibrating == "d"
    for _ in range(3):
        dlg.on_gesture("d", Gesture("rel", drag=(0, 200)))
    for _ in range(3):
        dlg.on_gesture("d", Gesture("rel", drag=(0, -200)))
    dlg._save()
    assert [b.id for b in dlg.definition.buttons] == ["up", "down"]
    assert win.engine.calibrating is None
