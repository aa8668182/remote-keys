"""Dialog for editing one action."""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from ..core import keys
from ..core.config import validate_action

K = Qt.Key
QT_KEYS = {
    K.Key_Up: "up", K.Key_Down: "down", K.Key_Left: "left", K.Key_Right: "right",
    K.Key_Return: "enter", K.Key_Enter: "enter", K.Key_Escape: "esc", K.Key_Space: "space",
    K.Key_Tab: "tab", K.Key_Backtab: "tab", K.Key_Backspace: "backspace", K.Key_Delete: "delete",
    K.Key_Insert: "insert", K.Key_Home: "home", K.Key_End: "end", K.Key_PageUp: "pageup",
    K.Key_PageDown: "pagedown", K.Key_CapsLock: "capslock", K.Key_Print: "printscreen",
    K.Key_Menu: "menu", K.Key_Minus: "minus", K.Key_Equal: "equal", K.Key_BracketLeft: "leftbracket",
    K.Key_BracketRight: "rightbracket", K.Key_Backslash: "backslash", K.Key_Semicolon: "semicolon",
    K.Key_Apostrophe: "quote", K.Key_QuoteLeft: "grave", K.Key_Comma: "comma",
    K.Key_Period: "period", K.Key_Slash: "slash", K.Key_VolumeUp: "volumeup",
    K.Key_VolumeDown: "volumedown", K.Key_VolumeMute: "mute", K.Key_MediaTogglePlayPause: "playpause",
    K.Key_MediaPlay: "playpause", K.Key_MediaNext: "nextsong", K.Key_MediaPrevious: "previoussong",
    K.Key_MediaStop: "stop",
}
QT_KEYS = {int(k): v for k, v in QT_KEYS.items()}
QT_KEYS.update({int(K.Key_A) + i: chr(97 + i) for i in range(26)})
QT_KEYS.update({int(K.Key_0) + i: str(i) for i in range(10)})
QT_KEYS.update({int(K.Key_F1) + i: f"f{i + 1}" for i in range(24)})
# Shifted symbols on a US layout.
for _sym, _name in zip("!@#$%^&*()_+{}|:\"~<>?", ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0",
                       "minus", "equal", "leftbracket", "rightbracket", "backslash", "semicolon",
                       "quote", "grave", "comma", "period", "slash"]):
    QT_KEYS[ord(_sym)] = _name

M = Qt.KeyboardModifier
if sys.platform == "darwin":  # Qt swaps Ctrl and Meta on macOS
    MOD_FLAGS = [("ctrl", M.MetaModifier), ("shift", M.ShiftModifier),
                 ("alt", M.AltModifier), ("meta", M.ControlModifier)]
    MOD_KEYS = {int(K.Key_Control): "meta", int(K.Key_Meta): "ctrl"}
    META_LABEL = "⌘"
else:
    MOD_FLAGS = [("ctrl", M.ControlModifier), ("shift", M.ShiftModifier),
                 ("alt", M.AltModifier), ("meta", M.MetaModifier)]
    MOD_KEYS = {int(K.Key_Control): "ctrl", int(K.Key_Meta): "meta", int(K.Key_Super_L): "meta"}
    META_LABEL = "Win" if sys.platform == "win32" else "Super"
MOD_KEYS.update({int(K.Key_Shift): "shift", int(K.Key_Alt): "alt"})


class KeyRecorder(QPushButton):
    recorded = Signal(list)

    def __init__(self):
        super().__init__("点击后按下快捷键")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.toggled.connect(self._toggled)
        self._mods: list[str] = []

    def _toggled(self, on):
        self._mods = []
        self.setText("请按下按键…" if on else "点击后按下快捷键")
        if on:
            self.setFocus()
            self.grabKeyboard()
        else:
            self.releaseKeyboard()

    def event(self, e):
        if self.isChecked() and e.type() in (e.Type.KeyPress, e.Type.ShortcutOverride):
            e.accept()
            if e.type() == e.Type.KeyPress:
                self._press(e)
            return True
        return super().event(e)

    def _press(self, e):
        code = int(e.key())
        mods = [n for n, f in MOD_FLAGS if e.modifiers() & f]
        if code in MOD_KEYS:
            self._mods = keys.normalize_combo(mods + [MOD_KEYS[code]])
            self.setText(keys.combo_label(self._mods) + "+…")
        elif code in QT_KEYS:
            self._finish(mods + [QT_KEYS[code]])

    def keyReleaseEvent(self, e):
        if self.isChecked() and int(e.key()) in MOD_KEYS and self._mods:
            self._finish(self._mods)
        else:
            super().keyReleaseEvent(e)

    def _finish(self, combo):
        self.setChecked(False)
        self.recorded.emit(keys.normalize_combo(combo))

    def hideEvent(self, e):
        self.setChecked(False)
        super().hideEvent(e)


class KeyPicker(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.recorder = KeyRecorder()
        self.recorder.recorded.connect(self.set_keys)
        lay.addWidget(self.recorder)
        row = QHBoxLayout()
        self.mods = {}
        for m in ("ctrl", "shift", "alt", "meta"):
            cb = QCheckBox(META_LABEL if m == "meta" else keys.label(m))
            self.mods[m] = cb
            row.addWidget(cb)
        self.combo = QComboBox()
        self.combo.addItem("（仅修饰键）", "")
        for k in keys.all_keys():
            if k.name not in self.mods:
                self.combo.addItem(k.label, k.name)
        row.addWidget(self.combo, 1)
        lay.addLayout(row)

    def set_keys(self, names):
        for m, cb in self.mods.items():
            cb.setChecked(m in names)
        main = next((n for n in names if n not in self.mods), "")
        self.combo.setCurrentIndex(max(0, self.combo.findData(main)))

    def get_keys(self):
        out = [m for m, cb in self.mods.items() if cb.isChecked()]
        if self.combo.currentData():
            out.append(self.combo.currentData())
        return out


TYPES = [("none", "不执行任何动作"), ("key", "按键 / 快捷键"), ("media", "媒体控制"),
         ("scroll", "鼠标滚轮"), ("launch", "打开应用"), ("profile", "切换方案"),
         ("alternate", "两个动作交替执行")]
DIRS = [("向上", 0, 1), ("向下", 0, -1), ("向左", -1, 0), ("向右", 1, 0)]


class ActionForm(QWidget):
    def __init__(self, profiles: dict[str, str], allow_alternate=True):
        super().__init__()
        self.profiles = profiles
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.type = QComboBox()
        self.stack = QStackedWidget()
        lay.addWidget(self.type)
        lay.addWidget(self.stack)

        self.picker = KeyPicker()
        self.media = QComboBox()
        for m in keys.MEDIA:
            self.media.addItem(keys.label(m), m)

        scroll = QWidget()
        r = QHBoxLayout(scroll); r.setContentsMargins(0, 0, 0, 0)
        self.sdir = QComboBox(); self.sdir.addItems([d[0] for d in DIRS])
        self.samount = QSpinBox(); self.samount.setRange(1, 50); self.samount.setValue(3)
        self.samount.setSuffix(" 格")
        r.addWidget(self.sdir); r.addWidget(self.samount)

        launch = QWidget()
        r = QHBoxLayout(launch); r.setContentsMargins(0, 0, 0, 0)
        self.target = QLineEdit(); self.target.setPlaceholderText("应用路径、命令名或网址")
        browse = QPushButton("浏览…"); browse.clicked.connect(self._browse)
        r.addWidget(self.target); r.addWidget(browse)

        self.profile = QComboBox()
        self.profile.addItem("下一个方案", "next")
        for pid, name in profiles.items():
            self.profile.addItem(name, pid)

        pages = {"none": QLabel("按下时不做任何事。"), "key": self.picker, "media": self.media,
                 "scroll": scroll, "launch": launch, "profile": self.profile}
        self.subs = []
        if allow_alternate:
            alt = QWidget()
            v = QVBoxLayout(alt); v.setContentsMargins(0, 0, 0, 0)
            for title in ("第一次", "第二次"):
                f = ActionForm(profiles, False)
                f.type.setCurrentIndex(f.type.findData("key"))
                self.subs.append(f)
                v.addWidget(QLabel(title)); v.addWidget(f)
            pages["alternate"] = alt
        for t, text in TYPES:
            if t in pages:
                self.type.addItem(text, t)
                holder = QWidget()
                h = QVBoxLayout(holder); h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(pages[t]); h.addStretch()
                self.stack.addWidget(holder)
        self.type.currentIndexChanged.connect(self.stack.setCurrentIndex)

    def _browse(self):
        start, flt = "", ""
        if sys.platform.startswith("linux"):
            start, flt = "/usr/share/applications", "应用 (*.desktop);;所有文件 (*)"
        elif sys.platform == "darwin":
            start, flt = "/Applications", "应用 (*.app)"
        elif sys.platform == "win32":
            flt = "应用 (*.exe *.lnk);;所有文件 (*)"
        path, _ = QFileDialog.getOpenFileName(self, "选择应用", start, flt)
        if path:
            self.target.setText(path)

    def set_action(self, a):
        a = a or {"type": "none"}
        t = a["type"]
        if t == "key":
            if len(a["keys"]) == 1 and a["keys"][0] in keys.MEDIA:
                t = "media"
                self.media.setCurrentIndex(self.media.findData(a["keys"][0]))
            else:
                self.picker.set_keys(a["keys"])
        elif t == "scroll":
            dx, dy = a.get("dx", 0), a.get("dy", 0)
            self.sdir.setCurrentIndex((0 if dy > 0 else 1) if dy else (3 if dx > 0 else 2))
            self.samount.setValue(abs(dy or dx))
        elif t == "launch":
            self.target.setText(a["target"])
        elif t == "profile":
            self.profile.setCurrentIndex(max(0, self.profile.findData(a["target"])))
        elif t == "alternate":
            for f, s in zip(self.subs, a["actions"]):
                f.set_action(s)
        self.type.setCurrentIndex(self.type.findData(t))

    def action(self) -> dict:
        t = self.type.currentData()
        a = {"type": t}
        if t == "key":
            a["keys"] = self.picker.get_keys()
            if not a["keys"]:
                raise ValueError("请先录制或选择一个按键")
        elif t == "media":
            a = {"type": "key", "keys": [self.media.currentData()]}
        elif t == "scroll":
            _, x, y = DIRS[self.sdir.currentIndex()]
            n = self.samount.value()
            a.update(dx=x * n, dy=y * n)
        elif t == "launch":
            a["target"] = self.target.text()
        elif t == "profile":
            a["target"] = self.profile.currentData()
        elif t == "alternate":
            a["actions"] = [f.action() for f in self.subs]
        return validate_action(a)


class ActionDialog(QDialog):
    def __init__(self, title, action, profiles, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        self.form = ActionForm(profiles)
        self.form.set_action(action)
        lay.addWidget(self.form)
        self.error = QLabel(); self.error.setStyleSheet("color:#e5484d")
        lay.addWidget(self.error)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("确定")
        box.button(QDialogButtonBox.Ok).setAutoDefault(False)
        box.button(QDialogButtonBox.Cancel).setText("取消")
        box.accepted.connect(self._ok); box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.result_action = None

    def _ok(self):
        try:
            self.result_action = self.form.action()
        except ValueError as err:
            self.error.setText(str(err))
            return
        self.accept()
