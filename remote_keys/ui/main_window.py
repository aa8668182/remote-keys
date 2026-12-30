"""Main settings window and tray icon."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QSystemTrayIcon,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import __version__, autostart
from ..core import config as C
from ..core import diagnostics
from ..core.events import dump_events
from .action_editor import ActionDialog
from .calibrate_dialog import CalibrateDialog
from .remote_view import RemoteView

TRIG_LABEL = {"click": "单击", "double": "双击", "long": "长按"}
HOLD_LABEL = {"none": "不支持", "hold": "按住不放（按键持续按下）", "repeat": "连续触发（按住时重复发送）",
              "native": "遥控器自带的长按信号"}


def app_icon(active=True) -> QIcon:
    pm = QPixmap(64, 64); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
    p.setBrush(QColor("#3b82f6" if active else "#8b93a1"))
    p.drawRoundedRect(QRectF(16, 2, 32, 60), 12, 12)
    p.setBrush(QColor("white"))
    p.drawEllipse(QRectF(23, 12, 18, 18))
    p.drawEllipse(QRectF(24, 40, 6, 6)); p.drawEllipse(QRectF(34, 40, 6, 6))
    p.end()
    return QIcon(pm)


class Bridge(QObject):
    event = Signal(str, object)


def button(text, fn):
    b = QPushButton(text); b.clicked.connect(lambda *_: fn()); return b


class MainWindow(QMainWindow):
    def __init__(self, engine, config_path: Path | None = None):
        super().__init__()
        self.engine, self.cfg, self.config_path = engine, engine.config, config_path
        self.quitting = False
        self.calib: CalibrateDialog | None = None
        self.tray = None
        self.setWindowTitle("RemoteKeys 遥控助手")
        self.setWindowIcon(app_icon())
        self.resize(860, 620)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(self._keys_page(), "按键")
        self.tabs.addTab(self._device_page(), "设备")
        self.tabs.addTab(self._settings_page(), "设置")
        self.tabs.addTab(self._diag_page(), "诊断")
        self.status = QLabel(); self.statusBar().addWidget(self.status, 1)
        self.pause_btn = button("暂停接管", lambda: self.engine.set_paused(not self.engine.paused))
        self.statusBar().addPermanentWidget(self.pause_btn)

        self.bridge = Bridge()
        self.bridge.event.connect(self._on_event, Qt.QueuedConnection)
        engine.observe(self.bridge.event.emit)
        self.battery_timer = QTimer(self, interval=60000)
        self.battery_timer.timeout.connect(self._refresh_devices)
        self.battery_timer.start()
        self._build_tray()
        self._refresh_all()

    # ---- helpers
    def save(self):
        try:
            with self.engine.lock:
                C.save_config(self.cfg, self.config_path)
        except OSError as err:
            QMessageBox.warning(self, "保存失败", str(err))

    def names(self):
        return {p.id: p.name for p in self.cfg.profiles}

    def _refresh_all(self):
        self._refresh_profiles(); self._refresh_devices(); self._refresh_checks()

    # ---- keys page
    def _keys_page(self):
        w = QWidget(); lay = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("方案"))
        self.profile_box = QComboBox(); self.profile_box.setMinimumWidth(160)
        self.profile_box.activated.connect(lambda i: self.engine.switch_profile(self.profile_box.itemData(i)))
        bar.addWidget(self.profile_box)
        for text, fn in (("新建", self._new_profile), ("复制", self._copy_profile),
                         ("重命名", self._rename_profile), ("删除", self._delete_profile),
                         ("导入", self._import_profile), ("导出", self._export_profile)):
            bar.addWidget(button(text, fn))
        bar.addStretch(); lay.addLayout(bar)

        body = QHBoxLayout(); lay.addLayout(body, 1)
        self.remote = RemoteView(); self.remote.selected.connect(lambda _: self._refresh_editor())
        body.addWidget(self.remote, 2)

        side = QVBoxLayout(); body.addLayout(side, 3)
        self.def_box = QComboBox()
        self.def_box.activated.connect(self._pick_def)
        side.addWidget(self.def_box)
        self.key_title = QLabel(); self.key_title.setStyleSheet("font-size:20px;font-weight:600")
        side.addWidget(self.key_title)
        grid = QGridLayout(); side.addLayout(grid)
        self.trig_btns, self.trig_clear, self.trig_labs = {}, {}, {}
        for row, (t, text) in enumerate(TRIG_LABEL.items()):
            lab = QLabel(text)
            grid.addWidget(lab, row, 0)
            b = button("", lambda t=t: self._edit(t)); b.setMinimumHeight(40)
            b.setStyleSheet("text-align:left; padding-left:12px")
            c = button("清除", lambda t=t: self._set_action(t, None))
            grid.addWidget(b, row, 1); grid.addWidget(c, row, 2)
            self.trig_btns[t], self.trig_clear[t], self.trig_labs[t] = b, c, lab
        grid.setColumnStretch(1, 1)
        form = QFormLayout(); side.addLayout(form)
        self.hold_box = QComboBox()
        self.hold_box.activated.connect(self._set_hold)
        self.hold_label = QLabel("长按方式")
        form.addRow(self.hold_label, self.hold_box)
        self.hint = QLabel(); self.hint.setWordWrap(True); self.hint.setStyleSheet("color:gray")
        side.addWidget(self.hint)
        side.addStretch()
        self.test_box = QCheckBox("测试模式：按下遥控器只高亮，不执行动作")
        self.test_box.toggled.connect(lambda on: setattr(self.engine, "test_mode", on))
        side.addWidget(self.test_box)
        self.last_action = QLabel("点击示意图上的按键进行设置，或直接按遥控器试试。")
        self.last_action.setWordWrap(True); side.addWidget(self.last_action)
        return w

    def _pick_def(self, i):
        with self.engine.lock:
            self.engine.current_def = self.engine.defs[i]
        self._refresh_editor()

    def _refresh_profiles(self):
        self.profile_box.clear()
        for p in self.cfg.profiles:
            self.profile_box.addItem(p.name, p.id)
        self.profile_box.setCurrentIndex(self.profile_box.findData(self.cfg.active))
        self._refresh_editor(); self._refresh_tray()

    def _current_button(self):
        return self.engine.current_def.button(self.remote.current)

    def _refresh_editor(self):
        d = self.engine.current_def
        self.def_box.clear()
        for x in self.engine.defs:
            self.def_box.addItem(f"遥控器：{x.name}" + ("（内置）" if x.builtin else "（已校准）"))
        self.def_box.setCurrentIndex(next((i for i, x in enumerate(self.engine.defs) if x.id == d.id), 0))
        self.remote.set_buttons(d.buttons)
        b = self._current_button()
        if not b:
            return
        self.key_title.setText(b.label)
        p = self.cfg.profile
        choices = C.supported_holds(d, b)
        can_long = any(mode != "none" for mode in choices)
        for t in TRIG_LABEL:
            a = p.get(b.id, t)
            enabled = t != "long" or (can_long and b.hold != "none")
            if t == "long" and not can_long:
                text = C.describe_action(a, self.names()) + "（无法触发）" if a else "此键无法长按"
            elif t == "long" and not enabled:
                text = "该键未启用长按"
            else:
                text = C.describe_action(a, self.names())
            self.trig_labs[t].setEnabled(enabled)
            self.trig_btns[t].setText(text)
            self.trig_btns[t].setEnabled(enabled)
            self.trig_clear[t].setEnabled(enabled and a is not None)
        self.hold_box.blockSignals(True)
        self.hold_box.clear()
        for mode in choices:
            self.hold_box.addItem(HOLD_LABEL[mode], mode)
        self.hold_box.setCurrentIndex(max(0, self.hold_box.findData(b.hold if b.hold in choices else "none")))
        self.hold_box.blockSignals(False)
        # A single usable mode is shown, but it cannot be changed.
        hold_editable = len(choices) > 1 and choices != ["none", "native"]
        self.hold_box.setEnabled(hold_editable)
        self.hold_label.setEnabled(can_long)
        hints = []
        if p.get(b.id, "double"):
            hints.append(f"已设置双击，单击会延迟约 {self.cfg.settings.double_ms} 毫秒。")
        if b.hold == "repeat" and p.get(b.id, "long"):
            hints.append("连续触发式长按会占用双击的判定，两者请只设置一个。")
        if b.hold == "native":
            hints.append("长按由遥控器固件识别，通常要按住 1 到 2 秒。")
            if any(r.long and r.type == "key" and r.button == b.id for r in d.rules) and p.get(b.id, "long"):
                hints.append("这个长按与功能键共用信号，启用后功能键的响应会稍有延迟。")
        if not can_long:
            hints.append("这个键没有长按信号，只能设置单击和双击。")
        elif b.hold == "none":
            hints.append("若按住此键会持续按下或连续触发，可在上方启用长按。")
        self.hint.setText("\n".join(hints) or "单击会立即响应。")
        self._refresh_long_setting()

    def _edit(self, t):
        b = self._current_button()
        if t == "long" and (b.hold == "none" or not any(m != "none" for m in C.supported_holds(self.engine.current_def, b))):
            return
        dlg = ActionDialog(f"{b.label} · {TRIG_LABEL[t]}", self.cfg.profile.get(b.id, t), self.names(), self)
        if dlg.exec():
            self._set_action(t, dlg.result_action)

    def _set_action(self, t, a):
        b = self._current_button()
        with self.engine.lock:
            self.cfg.profile.set(b.id, t, a)
            self.engine.runner.toggles.pop((self.cfg.active, b.id, t), None)
        self.save(); self._refresh_editor()

    def _set_hold(self, i):
        b = self._current_button()
        mode = self.hold_box.itemData(i)
        if mode not in C.supported_holds(self.engine.current_def, b):
            return
        with self.engine.lock:
            self.cfg.hold_overrides[f"{self.engine.current_def.id}/{b.id}"] = mode
        self.save(); self.engine.reload_devices(); self._refresh_editor()

    def _ask_name(self, title, default):
        name, ok = QInputDialog.getText(self, title, "方案名称：", text=default)
        return name.strip() if ok else ""

    def _activate_new(self, p):
        self.save(); self.engine.switch_profile(p.id); self._refresh_profiles()

    def _new_profile(self):
        if name := self._ask_name("新建方案", "新方案"):
            with self.engine.lock:
                p = self.cfg.add_profile(name)
            self._activate_new(p)

    def _copy_profile(self):
        src = self.cfg.profile
        if name := self._ask_name("复制方案", src.name + " 副本"):
            with self.engine.lock:
                p = self.cfg.add_profile(name, src)
            self._activate_new(p)

    def _rename_profile(self):
        if name := self._ask_name("重命名方案", self.cfg.profile.name):
            with self.engine.lock:
                self.cfg.profile.name = name
            self.save(); self._refresh_profiles()

    def _delete_profile(self):
        p = self.cfg.profile
        if len(self.cfg.profiles) <= 1:
            QMessageBox.information(self, "无法删除", "至少需要保留一个方案。"); return
        if QMessageBox.question(self, "删除方案", f"确定删除「{p.name}」吗？") == QMessageBox.Yes:
            with self.engine.lock:
                self.cfg.remove_profile(p.id)
            self.save(); self._refresh_profiles()

    def _export_profile(self):
        p = self.cfg.profile
        path, _ = QFileDialog.getSaveFileName(self, "导出方案", f"{p.name}.json", "JSON (*.json)")
        if path:
            try:
                C.export_profile(p, Path(path))
            except OSError as err:
                QMessageBox.warning(self, "导出失败", str(err))

    def _import_profile(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入方案", "", "JSON (*.json)")
        if not path:
            return
        try:
            p = C.read_profile(Path(path))
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, "导入失败", str(err)); return
        keep = True
        targets = C.launch_targets(p)
        if targets:
            r = QMessageBox.question(self, "导入方案", "这个方案包含打开以下程序的动作：\n\n"
                                     + "\n".join(targets[:10]) + "\n\n要保留这些动作吗？选择“否”将只导入其余动作。",
                                     QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.No)
            if r == QMessageBox.Cancel:
                return
            keep = r == QMessageBox.Yes
        with self.engine.lock:
            new = C.import_profile(self.cfg, p, keep)
        self._activate_new(new)

    # ---- device page
    def _device_page(self):
        w = QWidget(); lay = QVBoxLayout(w)
        box = QGroupBox("已识别的遥控器"); v = QVBoxLayout(box)
        self.dev_list = QListWidget(); v.addWidget(self.dev_list)
        row = QHBoxLayout()
        row.addWidget(button("校准此遥控器", self._calibrate_selected))
        row.addWidget(button("添加其他遥控器…", self._add_device))
        row.addWidget(button("删除校准数据", self._drop_calibration))
        row.addStretch(); v.addLayout(row)
        lay.addWidget(box, 1)
        self.check_box = QGroupBox("权限与驱动"); self.check_lay = QVBoxLayout(self.check_box)
        lay.addWidget(self.check_box)
        lay.addWidget(button("重新检查", self._recheck), 0, Qt.AlignLeft)
        return w

    def _recheck(self):
        self.engine.backend.refresh(); self._refresh_checks()

    def _known(self):
        return [d for d in self.engine.devices if self.engine.definition_for(d)]

    def _refresh_devices(self):
        known = self._known()
        row = max(0, self.dev_list.currentRow())
        self.dev_list.clear()
        for d in known:
            state = f"已连接 · {d.mode}" if d.captured else ("已暂停" if self.engine.paused else "未接管")
            bat = self.engine.backend.battery(d)
            text = f"{d.name}    {state}" + (f"    电量 {bat}%" if bat is not None else "")
            if d.error:
                text += f"\n{d.error}"
            it = QListWidgetItem(text); it.setData(Qt.UserRole, d.key); self.dev_list.addItem(it)
        if known:
            self.dev_list.setCurrentRow(min(row, len(known) - 1))
        else:
            self.dev_list.addItem("没有检测到遥控器。请在系统蓝牙设置中连接，或按一下遥控器唤醒它。")
        live = [d for d in known if d.captured]
        err = next((d.error for d in known if d.error), "")
        if self.engine.paused:
            self.status.setText("已暂停接管")
        elif live:
            self.status.setText(f"● {live[0].name} 已连接")
        else:
            self.status.setText(err or "○ 等待遥控器连接…")
        self.pause_btn.setText("恢复接管" if self.engine.paused else "暂停接管")
        self._refresh_tray()

    def _refresh_checks(self):
        while self.check_lay.count():
            item = self.check_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for c in self.engine.backend.checks():
            w = QWidget(); r = QHBoxLayout(w); r.setContentsMargins(0, 0, 0, 0)
            mark = QLabel("✓" if c.ok else "✗")
            mark.setStyleSheet(f"color:{'#22c55e' if c.ok else '#e5484d'};font-weight:700")
            lab = QLabel(f"{c.title}：{c.detail}"); lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            r.addWidget(mark); r.addWidget(lab, 1)
            if c.fix_url and not c.ok:
                r.addWidget(button(c.fix_label or "去处理",
                                   lambda u=c.fix_url: QDesktopServices.openUrl(QUrl(u))))
            self.check_lay.addWidget(w)

    def _selected_device(self):
        it = self.dev_list.currentItem()
        key = it.data(Qt.UserRole) if it else None
        return next((d for d in self.engine.devices if d.key == key), None)

    def _calibrate_selected(self):
        d = self._selected_device()
        if d:
            self._calibrate(d)
        else:
            QMessageBox.information(self, "校准", "请先连接遥控器。")

    def _add_device(self):
        others = [d for d in self.engine.devices if not self.engine.definition_for(d)]
        if not others:
            QMessageBox.information(self, "添加遥控器", "没有发现其他输入设备。"); return
        labels = [f"{i + 1}. {d.name}  [{d.hwid}]" for i, d in enumerate(others)]
        choice, ok = QInputDialog.getItem(self, "添加遥控器", "选择要接管的设备：", labels, 0, False)
        if not ok:
            return
        d = others[labels.index(choice)]
        if QMessageBox.warning(self, "确认接管", f"校准期间「{d.name}」的输入会被本程序接管。\n"
                               "请确认它是遥控器，而不是你正在使用的键盘或鼠标。\n30 秒没有操作会自动取消。",
                               QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Ok:
            self._calibrate(d)

    def _calibrate(self, d):
        self.calib = CalibrateDialog(self.engine, d, self)
        ok = self.calib.exec()
        new, self.calib = self.calib.definition, None
        if ok and new:
            with self.engine.lock:
                self.cfg.devices = [new] + [x for x in self.cfg.devices if not x.matches(d.name, d.hwid)]
            self.save(); self.engine.reload_devices()
            with self.engine.lock:
                self.engine.current_def = self.engine.defs[0]
            self._refresh_editor(); self._refresh_devices()

    def _drop_calibration(self):
        d = self._selected_device()
        df = self.engine.definition_for(d) if d else self.engine.current_def
        if not df or df.builtin:
            QMessageBox.information(self, "删除校准数据", "当前使用的是内置识别规则，没有可删除的校准数据。"); return
        if QMessageBox.question(self, "删除校准数据", f"删除「{df.name}」的校准数据？") == QMessageBox.Yes:
            with self.engine.lock:
                self.cfg.devices = [x for x in self.cfg.devices if x.id != df.id]
            self.save(); self.engine.reload_devices(); self._refresh_editor(); self._refresh_devices()

    # ---- settings page
    def _settings_page(self):
        w = QWidget(); form = QFormLayout(w); s = self.cfg.settings
        auto = QCheckBox("登录系统时自动启动"); auto.setChecked(autostart.is_enabled())
        auto.toggled.connect(lambda on: self._set_autostart(auto, on)); form.addRow(auto)
        for attr, text in (("close_to_tray", "关闭窗口后继续在托盘运行"), ("start_hidden", "启动时隐藏窗口")):
            cb = QCheckBox(text); cb.setChecked(getattr(s, attr))
            cb.toggled.connect(lambda on, a=attr: self._setting(a, on)); form.addRow(cb)
        for attr, text, lo, hi in (("double_ms", "双击间隔", 150, 1000), ("long_ms", "长按时长", 250, 2000)):
            sp = QSpinBox(); sp.setRange(lo, hi); sp.setSingleStep(50); sp.setSuffix(" 毫秒")
            sp.setValue(getattr(s, attr))
            sp.valueChanged.connect(lambda v, a=attr: self._setting(a, v)); form.addRow(text, sp)
            if attr == "long_ms":
                self.long_spin = sp
                self.long_label = form.labelForField(sp)
        if sys.platform == "win32":
            cb = QCheckBox("未安装驱动时使用免驱动模式（实验性，重启程序后生效）")
            cb.setChecked(s.windows_driverless)
            cb.toggled.connect(lambda on: self._setting("windows_driverless", on)); form.addRow(cb)
            row = QHBoxLayout(); self.dll = QLineEdit(s.interception_dll)
            self.dll.setPlaceholderText("interception.dll 路径（留空则自动查找）")
            self.dll.editingFinished.connect(lambda: self._setting("interception_dll", self.dll.text().strip()))
            row.addWidget(self.dll); row.addWidget(button("浏览…", self._pick_dll))
            form.addRow("Interception", row)
        form.addRow(QLabel(f"RemoteKeys {__version__}"
                           + ("（测试版）" if sys.platform in ("win32", "darwin") else "")))
        form.addRow(button("退出 RemoteKeys", self.quit))
        return w

    def _pick_dll(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 interception.dll", "", "DLL (*.dll)")
        if path:
            self.dll.setText(path); self._setting("interception_dll", path)

    def _refresh_long_setting(self):
        if not hasattr(self, "long_spin"):
            return
        usable = any("hold" in C.supported_holds(self.engine.current_def, b)
                     for b in self.engine.current_def.buttons)
        self.long_spin.setEnabled(usable)
        if self.long_label:
            self.long_label.setEnabled(usable)
        self.long_spin.setToolTip("" if usable else "当前遥控器没有需要按时长判断的长按")

    def _setting(self, attr, value):
        with self.engine.lock:
            setattr(self.cfg.settings, attr, value)
            self.engine.apply_settings()
        self.save(); self._refresh_editor()

    def _set_autostart(self, cb, on):
        try:
            autostart.set_enabled(on)
        except OSError as err:
            QMessageBox.warning(self, "设置失败", str(err))
            cb.blockSignals(True); cb.setChecked(not on); cb.blockSignals(False)

    # ---- diagnostics page
    def _diag_page(self):
        w = QWidget(); lay = QVBoxLayout(w)
        self.show_raw = QCheckBox("显示原始事件"); lay.addWidget(self.show_raw)
        self.show_raw.toggled.connect(self._set_report_raw)
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumBlockCount(2000)
        lay.addWidget(self.log, 1)
        row = QHBoxLayout()
        self.rec_btn = button("开始录制", self._toggle_record); row.addWidget(self.rec_btn)
        row.addWidget(button("导出诊断信息", self._export_diag))
        row.addWidget(button("清空", self.log.clear)); row.addStretch()
        lay.addLayout(row)
        return w

    def _save_text(self, title, name, text):
        path, _ = QFileDialog.getSaveFileName(self, title, name)
        if path:
            try:
                Path(path).write_text(text, "utf-8")
            except OSError as err:
                QMessageBox.warning(self, title, str(err))

    def _toggle_record(self):
        with self.engine.lock:
            rec = self.engine.recording
            self.engine.recording = [] if rec is None else None
        self.rec_btn.setText("停止并保存录制" if rec is None else "开始录制")
        if rec is not None:
            if rec:
                self._save_text("保存录制", "remote-recording.jsonl", dump_events(rec))
            else:
                QMessageBox.information(self, "录制", "没有录到任何事件。")

    def _export_diag(self):
        self._save_text("导出诊断信息", "remote-keys-diagnostics.txt", diagnostics.report(self.engine))

    # ---- events
    def _set_report_raw(self, on):
        self.engine.report_raw = bool(on)

    def _on_event(self, topic, data):
        if topic == "raw":
            self.log.appendPlainText("    " + data.describe())
        elif topic == "gesture":
            key, g, b = data
            self.log.appendPlainText(f"{g.describe()}  →  {b or '未识别'}")
            if self.calib:
                self.calib.on_gesture(key, g)
        elif topic == "press":
            if self.engine.test_mode:
                self.remote.select(data); self._refresh_editor()
            self.remote.flash(data)
        elif topic == "action":
            b, t, a = data
            btn = self.engine.current_def.button(b)
            self.last_action.setText(f"{btn.label if btn else b} · {TRIG_LABEL[t]} → "
                                     f"{C.describe_action(a, self.names())}")
        elif topic == "profile":
            self.save(); self._refresh_profiles()
            if self.tray and not self.isVisible():
                self.tray.showMessage("RemoteKeys", f"已切换到「{self.cfg.profile.name}」",
                                      QSystemTrayIcon.Information, 1500)
        elif topic in ("devices", "paused"):
            self._refresh_devices(); self._refresh_editor()
            if topic == "devices":
                self._refresh_checks()
        elif topic == "error":
            self.log.appendPlainText(f"错误：{data}")
            self.statusBar().showMessage(str(data), 6000)

    # ---- tray
    def _build_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.menu = QMenu(self); self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(
            lambda r: self.show_front() if r == QSystemTrayIcon.Trigger and sys.platform != "darwin" else None)
        self.tray.show()

    def _refresh_tray(self):
        if not self.tray:
            return
        self.menu.clear()
        self.menu.addAction("打开设置", self.show_front)
        self.menu.addAction("恢复接管" if self.engine.paused else "暂停接管",
                            lambda: self.engine.set_paused(not self.engine.paused))
        sub = self.menu.addMenu("切换方案")
        group = QActionGroup(sub)
        for p in self.cfg.profiles:
            a = QAction(p.name, sub, checkable=True, checked=p.id == self.cfg.active)
            a.triggered.connect(lambda _=False, pid=p.id: self.engine.switch_profile(pid))
            group.addAction(a); sub.addAction(a)
        self.menu.addSeparator()
        self.menu.addAction("退出", self.quit)
        self.tray.setIcon(app_icon(not self.engine.paused))
        self.tray.setToolTip(f"RemoteKeys · {self.cfg.profile.name}\n{self.status.text()}")

    def show_front(self):
        self.showNormal(); self.raise_(); self.activateWindow()

    def quit(self):
        self.quitting = True
        if self.tray:
            self.tray.hide()
        QApplication.quit()

    def closeEvent(self, e):
        self.test_box.setChecked(False)
        if not self.quitting and self.tray and self.cfg.settings.close_to_tray:
            e.ignore(); self.hide(); return
        e.accept(); self.quit()
