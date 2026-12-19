"""Custom widgets: waveform editor with draggable markers, and the ARAM memory bar."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme

MARKER_COLORS = {
    "start": theme.SNES_GREEN, "end": theme.SNES_RED,
    "loop_start": theme.SNES_BLUE, "loop_end": theme.SNES_BLUE,
}
MARKER_LABELS = {"start": "S", "end": "E", "loop_start": "L", "loop_end": "L"}


class WaveformView(QWidget):
    """Shows mono audio; optional draggable trim/loop markers (in sample indices).

    Mouse wheel zooms around the cursor, Shift+wheel or right-drag pans.
    """
    markersChanged = Signal(dict)

    def __init__(self, parent=None, editable: bool = False):
        super().__init__(parent)
        self.setMinimumHeight(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.editable = editable
        self.x = np.zeros(0)
        self.rate = 32000
        self.markers: dict[str, int] = {}
        self.view = (0, 1)          # visible sample range [a, b)
        self.drag: str | None = None
        self.pan_from: tuple[float, tuple[int, int]] | None = None
        self.message = "Drop a WAV or SPC here, or use Import"
        self.cursor_x: float | None = None

    # ------------------------------------------------------------- data
    def set_audio(self, x: np.ndarray, rate: int, markers: dict[str, int] | None = None):
        self.x = np.asarray(x, dtype=np.float64)
        self.rate = rate
        self.markers = dict(markers or {})
        self.view = (0, max(len(self.x), 1))
        self.update()

    def clear(self, message: str = ""):
        self.set_audio(np.zeros(0), 32000)
        self.message = message
        self.update()

    def set_marker(self, name: str, value: int | None):
        if value is None:
            self.markers.pop(name, None)
        else:
            self.markers[name] = int(np.clip(value, 0, len(self.x)))
        self._constrain(name)
        self.update()

    def _constrain(self, moved: str):
        m = self.markers
        n = len(self.x)
        if "start" in m and "end" in m:
            if moved == "start":
                m["start"] = min(m["start"], m["end"] - 16)
            elif moved == "end":
                m["end"] = max(m["end"], m["start"] + 16)
        if "loop_start" in m and "loop_end" in m:
            if moved == "loop_start":
                m["loop_start"] = min(m["loop_start"], m["loop_end"] - 16)
            else:
                m["loop_end"] = max(m["loop_end"], m["loop_start"] + 16)
        for k in m:
            m[k] = int(np.clip(m[k], 0, n))

    # ------------------------------------------------------------- coords
    def _s2x(self, s: float) -> float:
        a, b = self.view
        return (s - a) / max(b - a, 1) * self.width()

    def _x2s(self, x: float) -> int:
        a, b = self.view
        return int(round(a + x / max(self.width(), 1) * (b - a)))

    # ------------------------------------------------------------- painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(theme.WAVE_BG))
        mid = h / 2
        p.setPen(QPen(QColor(theme.GRID), 1))
        p.drawLine(0, int(mid), w, int(mid))
        if not len(self.x):
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
            return
        m = self.markers
        # shade regions outside the trim, tint the loop
        if "start" in m:
            p.fillRect(QRectF(0, 0, max(self._s2x(m["start"]), 0), h), QColor(0, 0, 0, 110))
        if "end" in m:
            xe = self._s2x(m["end"])
            p.fillRect(QRectF(xe, 0, w - xe, h), QColor(0, 0, 0, 110))
        if "loop_start" in m and "loop_end" in m:
            c = QColor(theme.SNES_BLUE)
            c.setAlpha(40)
            x0, x1 = self._s2x(m["loop_start"]), self._s2x(m["loop_end"])
            p.fillRect(QRectF(x0, 0, x1 - x0, h), c)
        # min/max envelope per pixel column
        a, b = self.view
        a, b = max(0, a), min(len(self.x), b)
        seg = self.x[a:b]
        if len(seg):
            cols = max(1, min(w, len(seg)))
            edges = np.linspace(0, len(seg), cols + 1).astype(int)
            lo = np.minimum.reduceat(seg, edges[:-1])
            hi = np.maximum.reduceat(seg, edges[:-1])
            xs = self._s2x(a + edges[:-1].astype(float))
            path = QPainterPath()
            path.moveTo(QPointF(xs[0], mid - hi[0] * mid * 0.92))
            for xx, v in zip(xs[1:], hi[1:]):
                path.lineTo(QPointF(xx, mid - v * mid * 0.92))
            for xx, v in zip(xs[::-1], lo[::-1]):
                path.lineTo(QPointF(xx, mid - v * mid * 0.92))
            path.closeSubpath()
            p.setPen(QPen(QColor(theme.WAVE), 1))
            p.setBrush(QBrush(QColor(theme.WAVE_FILL)))
            p.drawPath(path)
        # markers
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        for name, s in m.items():
            x = self._s2x(s)
            col = QColor(MARKER_COLORS.get(name, theme.TEXT))
            p.setPen(QPen(col, 2))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
            if self.editable:
                p.setBrush(col)
                tag = QRectF(x - 9, 2 if "loop" not in name else h - 20, 18, 18)
                p.drawRoundedRect(tag, 4, 4)
                p.setPen(QColor("#111"))
                p.drawText(tag, Qt.AlignCenter, MARKER_LABELS[name])
        # time ruler
        p.setPen(QColor(theme.TEXT_DIM))
        span = (b - a) / self.rate
        p.drawText(QRectF(w - 306, 4, 300, 16), Qt.AlignRight,
                   f"{a / self.rate:.3f}s – {b / self.rate:.3f}s  ({span * 1000:.0f} ms visible)")

    # ------------------------------------------------------------- interaction
    def _hit(self, x: float) -> str | None:
        best, dist = None, 9.0
        for name, s in self.markers.items():
            d = abs(self._s2x(s) - x)
            if d < dist:
                best, dist = name, d
        return best

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton or (e.button() == Qt.LeftButton and e.modifiers() & Qt.AltModifier):
            self.pan_from = (e.position().x(), self.view)
            return
        if self.editable and e.button() == Qt.LeftButton:
            self.drag = self._hit(e.position().x())

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if self.pan_from:
            x0, (a, b) = self.pan_from
            shift = int((x0 - x) / max(self.width(), 1) * (b - a))
            shift = int(np.clip(shift, -a, len(self.x) - b))
            self.view = (a + shift, b + shift)
            self.update()
            return
        if self.drag:
            self.set_marker(self.drag, self._x2s(x))
            QToolTip.showText(e.globalPosition().toPoint(),
                              f"{self.drag.replace('_', ' ')}: {self.markers[self.drag] / self.rate:.4f}s", self)
        elif self.editable:
            self.setCursor(Qt.SizeHorCursor if self._hit(x) else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if self.drag:
            self.markersChanged.emit(dict(self.markers))
        self.drag = None
        self.pan_from = None

    def wheelEvent(self, e):
        if not len(self.x):
            return
        a, b = self.view
        delta = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ShiftModifier:
            shift = int(-delta / 120 * (b - a) * 0.1)
            shift = int(np.clip(shift, -a, len(self.x) - b))
            self.view = (a + shift, b + shift)
        else:
            self.zoom(0.8 if delta > 0 else 1.25, self._x2s(e.position().x()))
        self.update()

    def zoom(self, factor: float, around: int | None = None):
        a, b = self.view
        c = (a + b) // 2 if around is None else around
        span = int(np.clip((b - a) * factor, 64, len(self.x)))
        frac = (c - a) / max(b - a, 1)
        na = int(np.clip(c - frac * span, 0, max(len(self.x) - span, 0)))
        self.view = (na, na + span)
        self.update()

    def zoom_to(self, a: int, b: int):
        pad = max((b - a) // 10, 32)
        self.view = (max(0, a - pad), min(len(self.x), b + pad))
        self.update()

    def zoom_all(self):
        self.view = (0, max(len(self.x), 1))
        self.update()


class MemoryBar(QWidget):
    """Horizontal map of sample RAM: one coloured segment per sample."""
    slotClicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(34)
        self.setMouseTracking(True)
        self.segments: list[tuple[int, int, int, str]] = []   # (start, end, slot, name)
        self.lo, self.hi = 0x0200, 0xFFC0
        self.reserved: list[tuple[int, int, str]] = []
        self.selected: int | None = None
        self.over_by = 0

    def set_plan(self, segments, lo, hi, reserved, over_by=0):
        self.segments, self.lo, self.hi, self.reserved, self.over_by = segments, lo, hi, reserved, over_by
        self.update()

    def _x(self, addr):
        return (addr - self.lo) / max(self.hi - self.lo, 1) * self.width()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.PANEL_2))
        p.drawRoundedRect(r, 6, 6)
        for a, b, label in self.reserved:
            p.setBrush(QColor(theme.RESERVED))
            p.drawRect(QRectF(self._x(a), 0, self._x(b) - self._x(a), self.height()))
            box = QRectF(self._x(a) + 4, 0, self._x(b) - self._x(a) - 8, self.height())
            if box.width() > p.fontMetrics().horizontalAdvance(label):
                p.setPen(QColor(theme.TEXT_DIM))
                p.drawText(box, Qt.AlignVCenter | Qt.AlignLeft, label)
            p.setPen(Qt.NoPen)
        for i, (a, b, slot, _name) in enumerate(self.segments):
            col = QColor(theme.SEGMENTS[i % len(theme.SEGMENTS)])
            if self.selected is not None and slot != self.selected:
                col.setAlpha(110)
            p.setBrush(col)
            p.drawRect(QRectF(self._x(a), 3, max(self._x(b) - self._x(a) - 1, 1), self.height() - 6))
        if self.over_by:
            p.setPen(QPen(QColor(theme.SNES_RED), 3))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)

    def _seg_at(self, x):
        for a, b, slot, name in self.segments:
            if self._x(a) <= x < self._x(b):
                return slot, name, a, b
        return None

    def mouseMoveEvent(self, e):
        hit = self._seg_at(e.position().x())
        if hit:
            slot, name, a, b = hit
            QToolTip.showText(e.globalPosition().toPoint(), f"slot {slot}: {name}\n${a:04X}–${b - 1:04X}  ({b - a} bytes)", self)
        else:
            QToolTip.hideText()

    def mousePressEvent(self, e):
        hit = self._seg_at(e.position().x())
        if hit:
            self.slotClicked.emit(hit[0])
