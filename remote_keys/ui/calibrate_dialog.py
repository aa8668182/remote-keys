"""Guided per-button calibration."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                               QPushButton, QVBoxLayout)

from ..core.calibrate import CalibrationError, build_definition
from ..core.config import new_id
from ..core.decoder import Button

SAMPLES = 3
IDLE_SECONDS = 30
DEFAULT_BUTTONS = [("up", "上", "up"), ("down", "下", "down"), ("left", "左", "left"),
                   ("right", "右", "right"), ("center", "确认", "center"),
                   ("back", "返回", "extra"), ("media", "功能键", "extra")]


class CalibrateDialog(QDialog):
    def __init__(self, engine, device, parent=None):
        super().__init__(parent)
        self.engine, self.device = engine, device
        self.definition = None
        existing = self.existing = engine.definition_for(device)
        self.buttons = ([Button(b.id, b.label, b.slot, b.hold if b.hold == "repeat" else "none")
                         for b in existing.buttons] if existing
                        else [Button(*b) for b in DEFAULT_BUTTONS])
        self.samples: dict[str, list] = {b.id: [] for b in self.buttons}
        self.setWindowTitle(f"校准 {device.name}")
        self.resize(480, 520)
        lay = QVBoxLayout(self)
        self.prompt = QLabel(); self.prompt.setWordWrap(True)
        self.prompt.setStyleSheet("font-size:16px; font-weight:600")
        lay.addWidget(self.prompt)
        extra = "" if existing else f"连续 {IDLE_SECONDS} 秒没有操作会自动取消。"
        tip = QLabel(f"每个键按 {SAMPLES} 次。没有的键可以跳过。校准期间不会执行任何动作。{extra}")
        # Safety net in case the user captured their only keyboard or mouse.
        self.idle = QTimer(self, singleShot=True, interval=IDLE_SECONDS * 1000)
        self.idle.timeout.connect(self.reject)
        if not existing:
            self.idle.start()
        tip.setWordWrap(True); lay.addWidget(tip)
        self.list = QListWidget(); lay.addWidget(self.list, 1)
        self.list.currentRowChanged.connect(self._update_prompt)
        self.last = QLabel("等待按键…"); self.last.setWordWrap(True); lay.addWidget(self.last)

        row = QHBoxLayout()
        for text, fn in (("跳过", self._next), ("重录此键", self._redo), ("添加按键", self._add)):
            b = QPushButton(text); b.clicked.connect(fn); b.setAutoDefault(False); row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout(); row.addStretch()
        cancel = QPushButton("取消"); cancel.clicked.connect(self.reject); cancel.setAutoDefault(False)
        self.save = QPushButton("完成并保存"); self.save.clicked.connect(self._save)
        self.save.setAutoDefault(False)
        row.addWidget(cancel); row.addWidget(self.save)
        lay.addLayout(row)
        self.list.addItems([""] * len(self.buttons))
        self.list.setCurrentRow(0)
        self._refresh()
        engine.set_calibrating(device.key)

    def done(self, r):
        self.idle.stop()
        self.engine.set_calibrating(None)
        super().done(r)

    def _current(self):
        i = self.list.currentRow()
        return self.buttons[i] if 0 <= i < len(self.buttons) else None

    def _refresh(self):
        for i, b in enumerate(self.buttons):
            n = len(self.samples[b.id])
            mark = "✓" if n >= SAMPLES else "○"
            self.list.item(i).setText(f"{mark}  {b.label}    {n}/{SAMPLES}")
        self.save.setEnabled(any(self.samples.values()))
        self._update_prompt()

    def _update_prompt(self, *_):
        b = self._current()
        if b:
            self.prompt.setText(f"请按遥控器上的「{b.label}」键")
        else:
            self.prompt.setText("全部录制完成，点击「完成并保存」")

    def on_gesture(self, key, g):
        b = self._current()
        if key != self.device.key or not b:
            return
        if self.idle.isActive():
            self.idle.start()
        self.last.setText(f"收到：{g.describe()}")
        self.samples[b.id].append(g)
        if len(self.samples[b.id]) >= SAMPLES:
            self._next()
        self._refresh()

    def _next(self):
        i = self.list.currentRow() + 1
        self.list.setCurrentRow(i if i < len(self.buttons) else -1)

    def _redo(self):
        b = self._current()
        if b:
            self.samples[b.id] = []
            self._refresh()

    def _add(self):
        name, ok = QInputDialog.getText(self, "添加按键", "按键名称：")
        if ok and name.strip():
            b = Button("k" + new_id(), name.strip())
            self.buttons.append(b); self.samples[b.id] = []
            self.list.addItem("")
            self.list.setCurrentRow(len(self.buttons) - 1)
            self._refresh()

    def _save(self):
        try:
            self.definition = build_definition("custom-" + new_id(), self.device.name,
                                               self.device.hwid, self.buttons, self.samples,
                                               anchored=self.engine.saw_anchor(self.device.key),
                                               base=self.existing)
        except CalibrationError as err:
            self.last.setText(f"无法保存：{err}")
            return
        self.accept()
