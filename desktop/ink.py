"""Non-activating annotation layer. All coordinates arrive in frame pixels.

Only drawn pixels take clicks (the window is per-pixel translucent): a click dismisses that drawing, and one
Esc clears them all, as on the Mac. Neither counts when the worker posted it.

A drawing appears in a fifth of a second (outlines and arrows draw on, badges and cards pop) and fades out eased.
Frames come only while something moves; a still layer sleeps until its next fade.
"""

import ctypes
import ctypes.wintypes
import math
import time

import motion
from companion import EVENT_TAG, injected
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRegion, QTextOption
from PySide6.QtWidgets import QApplication, QWidget
from widgets import painted

WH_KEYBOARD_LL, WM_KEYDOWN, WM_SYSKEYDOWN, VK_ESCAPE = 13, 0x100, 0x104, 0x1B
INTRO = 0.22  # seconds a drawing takes to appear
FADE = 0.4  # seconds a drawing takes to fade away
FRAME = 16  # ms between frames while a drawing appears or fades
PACED = ("marker", "pen", "stroke")  # drawn on at their own speed instead


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.wintypes.DWORD),
        ("scanCode", ctypes.wintypes.DWORD),
        ("flags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


def user_escape(message, key):
    """An Esc the user pressed. The worker's own keys carry EVENT_TAG."""
    return message in (WM_KEYDOWN, WM_SYSKEYDOWN) and key.vkCode == VK_ESCAPE and key.dwExtraInfo != EVENT_TAG


class EscapeWatch:
    """A keyboard hook that exists only while drawings show. Esc still reaches the app in front."""

    PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM)

    def __init__(self, pressed):
        self.pressed = pressed
        self.hook = None
        self.proc = self.PROC(self.callback)  # kept alive while the hook may call it
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.SetWindowsHookExW.restype = ctypes.c_void_p
        self.user32.SetWindowsHookExW.argtypes = [ctypes.c_int, self.PROC, ctypes.c_void_p, ctypes.wintypes.DWORD]
        self.user32.CallNextHookEx.restype = ctypes.c_ssize_t
        self.user32.CallNextHookEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.wintypes.WPARAM,
            ctypes.wintypes.LPARAM,
        ]
        self.user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]

    def callback(self, code, message, data):
        if code == 0 and user_escape(message, KBDLLHOOKSTRUCT.from_address(data)):
            QTimer.singleShot(0, self.pressed)  # out of the hook at once: Windows drops slow hooks
        return self.user32.CallNextHookEx(None, code, message, data)

    def watch(self, on):
        if on and not self.hook:
            self.hook = self.user32.SetWindowsHookExW(WH_KEYBOARD_LL, self.proc, None, 0)
        elif not on and self.hook:
            self.user32.UnhookWindowsHookEx(self.hook)
            self.hook = None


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


def anchor(shape, args, region):
    """Where the kite points for a drawing, in frame pixels: where a line or an arrow ends, else the shape's centre.
    None for clear and erase, which draw nothing."""
    if shape in ("clear", "erase") or not region:
        return None
    rect, points = geometry(shape, args, *region[-2:])
    if points:
        return {"x": points[-1][0], "y": points[-1][1]}
    return {"x": rect.center().x(), "y": rect.center().y()}


class Ink(QWidget):
    """cleared(): the user cleared or dismissed every drawing (one Esc, or a click on the last one)."""

    def __init__(self, cleared=lambda: None):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background: transparent")
        self.marks = []
        self.boxes = {}  # id(mark) -> its answer card, in frame pixels, as last painted
        self.region = None
        self.cleared = cleared
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.tick)
        self.escape = EscapeWatch(self.user_cleared)

    def clear(self):
        self.clock.stop()
        self.marks.clear()
        self.boxes.clear()
        self.escape.watch(False)
        self.hide()

    def user_cleared(self):
        if self.marks:
            self.clear()
            self.cleared()

    def set_clickable(self, on):
        """Off while Drive runs: the agent's pointer must reach the app under a drawing."""
        if self.testAttribute(Qt.WA_TransparentForMouseEvents) == on:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowTransparentForInput, not on)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, not on)
            if visible:
                self.show()

    def mark_at(self, point):
        """Prefer direct hits over a nearby box’s padding, newest first within each group."""
        fw, fh = self.region[-2:]
        at = QPointF(point.x() * fw / self.width(), point.y() * fh / self.height())
        padded = None
        for mark in reversed(self.marks):
            if (box := self.boxes.get(id(mark))) is not None and box.contains(at):
                return mark
            rect = mark[2]
            if not rect.adjusted(-12, -12, 12, 12).contains(at):
                continue
            if mark[0] not in ("box", "rect", "highlight"):
                return padded or mark
            # The pen straddles the rectangle. Keep its outer half clickable too.
            radius = mark[1].get("width", 3) / 2
            if rect.adjusted(-radius, -radius, radius, radius).contains(at):
                return mark
            if padded is None:
                padded = mark
        return padded

    def mousePressEvent(self, event):
        if injected() or not self.marks:
            return event.ignore()
        if (mark := self.mark_at(event.position())) is not None:
            self.marks.remove(mark)
            self.boxes.pop(id(mark), None)
            if not self.marks:
                self.clear()
                self.cleared()
                return None
            self.update()
        return None

    def keep_marks(self, remaining):
        """Drop removed cards before another drawing can reuse a mark's identity."""
        if len(remaining) != len(self.marks) and self.boxes:
            live = {id(mark) for mark in remaining}
            self.boxes = {key: box for key, box in self.boxes.items() if key in live}
        self.marks = remaining

    def tick(self):
        now = time.monotonic()
        self.keep_marks([m for m in self.marks if m[-1] > now])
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
        now = time.monotonic()
        started = -math.inf if motion.reduced() else now  # less motion: whole at once
        if key := params.get("id"):
            for m in self.marks:
                if m[1].get("id") == key and shape not in PACED:
                    started = min(started, m[4])  # redrawn in place: it does not appear again
            self.keep_marks([m for m in self.marks if m[1].get("id") != key])
        if shape == "erase":
            if not params.get("id"):
                self.keep_marks([m for m in self.marks if not m[2].intersects(rect)])
            self.tick()
            return True
        if len(self.marks) >= 32:
            return False
        self.marks.append((shape, params, rect, points, started, math.inf if params.get("keep") else now + ttl))
        self.escape.watch(True)
        self.clock.setTimerType(Qt.CoarseTimer)
        self.clock.start(33)
        self.show()
        self.update()
        return True

    @painted
    def paintEvent(self, event):
        if not self.region:  # nothing drawn yet
            return
        now = time.monotonic()
        try:
            with QPainter(self) as painter:
                moving, pacing, next_fade = self.paint(painter, now)
        except Exception:
            # It would fail again on every frame: no more until a drawing ends, or the next one starts the clock.
            self.sleep_until(min((mark[-1] for mark in self.marks), default=math.inf))
            raise  # to the log (painted)
        if moving:
            delay = FRAME
        elif pacing:
            delay = 33
        else:
            return self.sleep_until(next_fade)
        self.wake_in(delay)
        return None

    def sleep_until(self, moment):
        if math.isinf(moment):
            self.clock.stop()
        else:
            self.wake_in(max(FRAME, math.ceil((moment - time.monotonic()) * 1000)))

    def wake_in(self, delay):
        if delay != self.clock.interval() or not self.clock.isActive():
            # A coarse multi-second timer can miss most of the fade.
            self.clock.setTimerType(Qt.PreciseTimer if delay > 33 else Qt.CoarseTimer)
            self.clock.start(delay)

    def paint(self, painter, now):
        """Paint every drawing as it is at `now`. (Anything appearing or fading, a stroke still drawing, the earliest
        time a drawing starts to fade)."""
        painter.setRenderHint(QPainter.Antialiasing)
        fw, fh = self.region[-2:]
        painter.scale(self.width() / fw, self.height() / fh)
        next_fade = math.inf
        # Reserve every box target before placing cards, regardless of drawing order.
        occupied = QRegion()
        for mark in self.marks:
            if mark[0] in ("box", "rect", "highlight"):
                occupied += mark[2].toAlignedRect()
        moving = pacing = False
        for mark in self.marks:
            shape, a, rect, points, started, end = mark
            next_fade = min(next_fade, end - FADE)  # Opacity starts changing here.
            grow = 1.0 if shape in PACED or now >= started + INTRO else motion.clamp((now - started) / INTRO)
            fade = motion.clamp((end - now) / FADE) if now > end - FADE else 1.0
            moving |= grow < 1 or fade < 1
            shown = motion.ease_out(grow)  # 0 to 1 as it appears; exactly 1 once it has
            painter.save()
            painter.setOpacity(motion.smoothstep(fade) if shown else 0)  # not even a pen's dot before it starts
            name = a.get("color", "#fc5424")
            color = QColor({"mint": "#22dbac", "blue": "#3478ff", "green": "#13b569"}.get(name, name))
            if not color.isValid():
                color = QColor("#fc5424")
            if shape == "marker":
                color.setAlpha(105)
            pen = QPen(color, a.get("width", 18 if shape == "marker" else 3), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            if shape in ("circle", "ellipse"):
                if shown < 1:  # drawn on, round from three o'clock
                    path = QPainterPath()
                    path.addEllipse(rect)
                    painter.drawPath(path.trimmed(0, shown))
                else:
                    painter.drawEllipse(rect)
            elif shape in ("highlight", "rect", "box"):
                if shape == "highlight":
                    fill = QColor(color)
                    fill.setAlpha(round(65 * shown))
                    painter.setBrush(fill)
                if shown < 1:  # drawn on around its outline, the fill coming up with it
                    path = QPainterPath()
                    path.addRoundedRect(rect, 7, 7)
                    painter.fillPath(path, painter.brush())
                    painter.setBrush(Qt.NoBrush)  # the outline drawn so far is open: never fill it
                    painter.drawPath(path.trimmed(0, shown))
                else:
                    painter.drawRoundedRect(rect, 7, 7)
            elif points:
                path = QPainterPath(QPointF(*points[0]))
                for q in points[1:]:
                    path.lineTo(*q)
                head = QPointF(*points[-1])
                if shape in PACED and path.length():
                    length = min(1, (now - started) * a.get("speed", 700) / path.length())
                    pacing |= length < 1
                    path = path.trimmed(0, length)
                elif shown < 1:  # an arrow's head rides out along its shaft
                    head = path.pointAtPercent(path.percentAtLength(path.length() * shown))
                    path = path.trimmed(0, shown)
                painter.drawPath(path)
                if shape == "arrow":
                    angle = math.atan2(points[-1][1] - points[0][1], points[-1][0] - points[0][0])
                    size = 16 * shown
                    for t in (angle + 0.52, angle - 0.52):
                        painter.drawLine(head, head - QPointF(size * math.cos(t), size * math.sin(t)))
            elif shape == "step":
                painter.save()
                if shown < 1:  # pops up from its centre
                    painter.setOpacity(painter.opacity() * shown)
                    painter.translate(rect.center())
                    painter.scale(0.6 + 0.4 * shown, 0.6 + 0.4 * shown)
                    painter.translate(-rect.center())
                painter.setBrush(color)
                painter.drawEllipse(rect.center(), 16, 16)
                painter.setPen(Qt.white)
                painter.drawText(rect.adjusted(-18, -18, 18, 18), Qt.AlignCenter, str(a["n"]))
                painter.restore()
            text = a.get("text") or a.get("label")
            if text:
                font = painter.font()
                font.setPixelSize(16)
                painter.setFont(font)
                text = "Kitewake  ·  " + text
                wrap = QTextOption()
                wrap.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
                box = painter.boundingRect(QRectF(0, 0, min(345, fw - 26), fh), text, wrap)
                box = QRectF(0, 0, min(fw, box.width() + 26), min(fh, box.height() + 18))
                below = rect.bottom() + 9
                above = rect.top() - 9 - box.height()
                top = above if below + box.height() > fh and above >= 0 else below
                box.moveTo(max(0, min(fw - box.width(), rect.x())), max(0, min(fh - box.height(), top)))
                if above >= 0 and below + box.height() <= fh and occupied.intersects(box.toAlignedRect()):
                    alternate = box.translated(0, above - box.top())
                    if not occupied.intersects(alternate.toAlignedRect()):
                        box = alternate
                occupied += box.toAlignedRect()
                self.boxes[id(mark)] = QRectF(box)  # where it settles: clicks find it there at once
                if shown < 1:  # pops up from its centre, never past where it settles
                    painter.setOpacity(painter.opacity() * shown)
                    painter.translate(box.center())
                    painter.scale(0.92 + 0.08 * shown, 0.92 + 0.08 * shown)
                    painter.translate(-box.center())
                painter.setPen(QPen(color, 2))
                painter.setBrush(QColor("#202330"))
                painter.drawRoundedRect(box, 12, 12)
                painter.setPen(Qt.white)
                painter.drawText(box.adjusted(12, 8, -12, -8), text, wrap)
            painter.restore()
        return moving, pacing, next_fade
