"""Non-activating annotation layer. All coordinates arrive in frame pixels."""

import ctypes
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget


def geometry(shape, args, fw, fh):
    a = dict(args)
    if el := a.get("element"):
        a.update(el)
        if shape == "arrow":
            a.update(x1=max(0, a["x"] - 55), y1=max(0, a["y"] - 55), x2=a["x"], y2=a["y"])
    x, y = a.get("x", fw / 2), a.get("y", fh / 2)
    points = a.get("pts", [])
    if "moves" in a:
        points = [[x, y]]
        for dx, dy in a["moves"]:
            points.append([points[-1][0] + dx, points[-1][1] + dy])
    if "x1" in a:
        points = [[a["x1"], a["y1"]], [a["x2"], a["y2"]]]
    r = a.get("r", 0)
    rect = QRectF(x - r, y - r, a.get("w", max(1, 2 * r)), a.get("h", max(1, 2 * r)))
    if points:
        xs, ys = zip(*points, strict=True)
        rect = QRectF(min(xs), min(ys), max(1, max(xs) - min(xs)), max(1, max(ys) - min(ys)))
    return rect, points


class Ink(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background: transparent")
        self.marks = []
        self.region = None
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.tick)
        ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(self.winId()), 0x11)

    def clear(self):
        self.clock.stop()
        self.marks.clear()
        self.hide()

    def tick(self):
        now = time.monotonic()
        self.marks = [m for m in self.marks if m[-1] > now]
        if self.marks:
            self.update()
        else:
            self.clear()

    def draw(self, region, shape, params, ttl=6):
        if shape == "clear":
            self.clear()
            return True
        if not region:
            return False
        x, y, w, h, fw, fh = region
        if self.region != region:
            self.clear()
            for screen in QApplication.screens():
                g = screen.geometry()
                d = screen.devicePixelRatio()
                if g.x() <= x < g.x() + g.width() * d and g.y() <= y < g.y() + g.height() * d:
                    self.setScreen(screen)
                    self.setGeometry(
                        g.x() + round((x - g.x()) / d), g.y() + round((y - g.y()) / d), round(w / d), round(h / d)
                    )
                    self.region = region
                    break
            else:
                return False
        rect, points = geometry(shape, params, fw, fh)
        if key := params.get("id"):
            self.marks = [m for m in self.marks if m[1].get("id") != key]
        if shape == "erase":
            if not params.get("id"):
                self.marks = [m for m in self.marks if not m[2].intersects(rect)]
            self.tick()
            return True
        if len(self.marks) >= 32:
            return False
        now = time.monotonic()
        self.marks.append((shape, params, rect, points, now, math.inf if params.get("keep") else now + ttl))
        self.show()
        self.clock.start(33)
        self.update()
        return True

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        fw, fh = self.region[-2:]
        painter.scale(self.width() / fw, self.height() / fh)
        now = time.monotonic()
        for shape, a, rect, points, started, end in self.marks:
            painter.save()
            painter.setOpacity(min(1, max(0, (end - now) * 3)))
            name = a.get("color", "#fc5424")
            color = QColor({"mint": "#22dbac", "blue": "#3478ff", "green": "#13b569"}.get(name, name))
            if not color.isValid():
                color = QColor("#fc5424")
            if shape == "marker":
                color.setAlpha(105)
            pen = QPen(color, a.get("width", 18 if shape == "marker" else 3), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            if shape in ("circle", "ellipse"):
                painter.drawEllipse(rect)
            elif shape in ("highlight", "rect", "box"):
                if shape == "highlight":
                    fill = QColor(color)
                    fill.setAlpha(65)
                    painter.setBrush(fill)
                painter.drawRoundedRect(rect, 7, 7)
            elif points:
                path = QPainterPath(QPointF(*points[0]))
                for q in points[1:]:
                    path.lineTo(*q)
                if shape in ("marker", "pen", "stroke") and path.length():
                    length = min(1, (now - started) * a.get("speed", 700) / path.length())
                    path = path.trimmed(0, length)
                painter.drawPath(path)
                if shape == "arrow":
                    x, y = points[-1]
                    angle = math.atan2(y - points[0][1], x - points[0][0])
                    for t in (angle + 0.52, angle - 0.52):
                        painter.drawLine(QPointF(x, y), QPointF(x - 16 * math.cos(t), y - 16 * math.sin(t)))
            elif shape == "step":
                painter.setBrush(color)
                painter.drawEllipse(rect.center(), 16, 16)
                painter.setPen(Qt.white)
                painter.drawText(rect.adjusted(-18, -18, 18, 18), Qt.AlignCenter, str(a["n"]))
            text = a.get("text") or a.get("label")
            if text:
                font = painter.font()
                font.setPixelSize(16)
                painter.setFont(font)
                text = "Freefall  ·  " + text
                box = painter.boundingRect(QRectF(0, 0, min(345, fw - 26), fh), Qt.TextWordWrap, text)
                box = QRectF(0, 0, min(fw, box.width() + 26), min(fh, box.height() + 18))
                box.moveTo(max(0, min(fw - box.width(), rect.x())), max(0, min(fh - box.height(), rect.bottom() + 9)))
                painter.setPen(QPen(color, 2))
                painter.setBrush(QColor("#202330"))
                painter.drawRoundedRect(box, 12, 12)
                painter.setPen(Qt.white)
                painter.drawText(box.adjusted(12, 8, -12, -8), Qt.TextWordWrap, text)
            painter.restore()
        painter.end()
