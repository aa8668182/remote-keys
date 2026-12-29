"""Clickable drawing of the remote."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

ACCENT = QColor("#3b82f6")
FLASH = QColor("#22c55e")
GLYPH = {"up": "▲", "down": "▼", "left": "◀", "right": "▶"}


class RemoteView(QWidget):
    selected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 440)
        self.setCursor(Qt.PointingHandCursor)
        self.buttons = []
        self.current = None
        self.flashing = None
        self.rects: dict[str, QRectF] = {}
        self.timer = QTimer(self, singleShot=True, interval=350)
        self.timer.timeout.connect(self._clear)

    def set_buttons(self, buttons):
        self.buttons = list(buttons)
        if self.current not in {b.id for b in self.buttons}:
            self.current = self.buttons[0].id if self.buttons else None
        self.update()

    def select(self, bid):
        self.current = bid
        self.update()

    def flash(self, bid):
        self.flashing = bid
        self.timer.start()
        self.update()

    def _clear(self):
        self.flashing = None
        self.update()

    def _layout(self):
        fixed = (*GLYPH, "center", "side", "wide")
        extras = [b for b in self.buttons if b.slot not in fixed]
        wides = [b for b in self.buttons if b.slot == "wide"]
        sides = [b for b in self.buttons if b.slot == "side"]
        rows = (len(extras) + 1) // 2
        top = 250.0
        w, h = 200.0, max(400.0, top + len(wides) * 130 + rows * 56 + 30)
        margin = 60.0 if sides else 0.0
        s = min(self.width() / (w + 2 * margin + 20), self.height() / (h + 20), 1.3)
        ox, oy = (self.width() - w * s) / 2, (self.height() - h * s) / 2
        R = lambda x, y, a, b: QRectF(ox + x * s, oy + y * s, a * s, b * s)
        pos = {"up": (76, 50), "down": (76, 170), "left": (16, 110), "right": (136, 110),
               "center": (72, 106)}
        self.rects = {}
        for b in self.buttons:
            if b.slot in pos:
                size = 56 if b.slot == "center" else 48
                self.rects[b.id] = R(*pos[b.slot], size, size)
        for i, b in enumerate(sides):
            self.rects[b.id] = R(w - 4, 100 + i * 80, 22, 68)
        for b in wides:
            self.rects[b.id] = R(30, top, 140, 116)
            top += 130
        for i, b in enumerate(extras):
            self.rects[b.id] = R(22 + (i % 2) * 82, top + (i // 2) * 56, 74, 40)
        return R(0, 0, w, h), R(10, 44, 180, 180), s

    def _fill(self, b):
        if b.id == self.flashing:
            return FLASH
        return ACCENT if b.id == self.current else QColor("#3a4254")

    def paintEvent(self, _):
        body, pad, s = self._layout()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font()); f.setPixelSize(max(10, int(13 * s))); p.setFont(f)
        outline = lambda b: QPen(QColor("white"), 2) if b.id == self.current else Qt.NoPen
        for b in self.buttons:
            if b.slot == "side":
                r = self.rects[b.id]
                p.setPen(outline(b)); p.setBrush(self._fill(b))
                p.drawRoundedRect(r, 6 * s, 6 * s)
                p.setPen(self.palette().windowText().color())
                p.drawText(QRectF(r.right() + 5, r.top(), 60 * s, r.height()),
                           Qt.AlignLeft | Qt.AlignVCenter, b.label)
        p.setPen(QPen(QColor("#4b5563"), 1.5)); p.setBrush(QColor("#1f2430"))
        p.drawRoundedRect(body, 40 * s, 40 * s)
        p.setPen(Qt.NoPen); p.setBrush(QColor("#2c3342"))
        p.drawEllipse(pad)
        for b in self.buttons:
            if b.slot == "side":
                continue
            r = self.rects[b.id]
            p.setPen(outline(b)); p.setBrush(self._fill(b))
            if b.slot in GLYPH or b.slot == "center":
                p.drawEllipse(r)
            elif b.slot == "wide":
                p.drawRoundedRect(r, 24 * s, 24 * s)
            else:
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            p.setPen(QColor("white"))
            text = GLYPH.get(b.slot) or p.fontMetrics().elidedText(b.label, Qt.ElideRight, int(r.width() - 6))
            p.drawText(r, Qt.AlignCenter, text)

    def mousePressEvent(self, e):
        for b in self.buttons:
            r = self.rects.get(b.id)
            if r is None:
                continue
            hit = r.adjusted(0, -6, 50, 6) if b.slot == "side" else r
            if hit.contains(e.position()):
                self.select(b.id)
                self.selected.emit(b.id)
                return
