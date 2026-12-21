"""The companion: a kite that follows the pointer, flies to each target, and a pill that says what Kitewake does.

The Windows counterpart of app/Sources/FreefallClient/UI/BuddyModel.swift and the BuddyState of Theme.swift.
Coordinates are Qt's logical desktop points; region_point converts the brain's frame pixels.
"""

import ctypes
import math
import time
from enum import Enum

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget
from widgets import kite

EVENT_TAG = 0x05C7_D1FE  # dwExtraInfo of the worker's own SendInput records (clients/core/src/safety.rs)
CANOPY, HOLD, CUTAWAY, LANDED = "#eb481e", "#d49a00", "#d0342c", "#13b569"


class State(Enum):
    IDLE = ""
    LISTENING = "Listening"
    THINKING = "Thinking"
    WORKING = "Working"
    WAITING = "Waiting for you"
    PAUSED = "Paused"
    TAKEN_OVER = "Paused: you have control"  # the user took over; the task waits for Resume (never a label)
    RESUMING = "Resuming"
    ERROR = "Error"
    DONE = "Done"

    @classmethod
    def from_label(cls, label):
        """The brain's computer.label.updated words. Anything else is idle."""
        return next((s for s in cls if s.value == label and s not in (cls.ERROR, cls.DONE)), cls.IDLE)

    @property
    def dot(self):
        held = (State.WAITING, State.PAUSED, State.TAKEN_OVER)
        return HOLD if self in held else {State.ERROR: CUTAWAY, State.DONE: LANDED}.get(self, CANOPY)


SPEEDS = {"Slow": 0.65, "Normal": 1.0, "Fast": 1.6}  # Settings > Companion, the Mac's Theme.Buddy.Speed
REST = QPoint(24, 20)  # where the kite rests from the pointer
TRAIL = 12  # dots behind a flying kite
HOLD_AFTER = 4.0  # seconds Done or Error stays on the pill


def flight_seconds(distance, factor=1.0):
    """The Mac's Theme.Buddy.flightDuration: longer for longer flights, 0.55 to 1.2 s at Normal."""
    return min(max(distance / 900, 0.55), 1.2) / factor


def flight_point(start, end, u):
    """Where an eased flight from start to end is at u (0..1): it lifts into an arc on the way."""
    u = 4 * u**3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2  # ease in and out, as the Mac's Flight
    dx, dy = end.x() - start.x(), end.y() - start.y()
    lift = min(math.hypot(dx, dy) * 0.22, 110) * math.sin(math.pi * u)
    return QPointF(start.x() + dx * u, start.y() + dy * u - lift)


def region_point(region, target):
    """A target in the brain's frame pixels as a logical desktop point, or None off every screen."""
    if not region or not target:
        return None
    left, top, width, height, fw, fh = region
    x, y = left + target["x"] * width / fw, top + target["y"] * height / fh
    for screen in QApplication.screens():
        g, ratio = screen.geometry(), screen.devicePixelRatio()
        point = QPoint(g.x() + round((x - g.x()) / ratio), g.y() + round((y - g.y()) / ratio))
        if g.contains(point):
            return point
    return None


def injected():
    """True while the message being handled came from the worker's own input, never from the user."""
    return ctypes.windll.user32.GetMessageExtraInfo() == EVENT_TAG


class Kite(QWidget):
    """The kite and its trail. Never takes a click or focus."""

    SIZE = 160  # the trail is drawn inside this square around the tip

    def __init__(self):
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput
        super().__init__(None, flags | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(self.SIZE, self.SIZE)
        self.picture = kite(56)
        self.paused = False  # amber while the user has control of a paused task
        self.amber = QPixmap(self.picture)
        tint = QPainter(self.amber)
        tint.setCompositionMode(QPainter.CompositionMode_SourceAtop)  # only over the kite
        amber = QColor(HOLD)
        amber.setAlphaF(0.75)  # its facets still show through
        tint.fillRect(self.amber.rect(), amber)
        tint.end()
        self.tip = QPointF()
        self.trail = []

    def place(self, tip, trail):
        self.tip, self.trail = QPointF(tip), list(trail)
        self.move(round(tip.x()) - self.SIZE // 2, round(tip.y()) - self.SIZE // 2)
        self.update()

    def set_paused(self, paused):
        if paused != self.paused:
            self.paused = paused
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        origin = self.tip - QPointF(self.SIZE / 2, self.SIZE / 2)
        for i, dot in enumerate(self.trail):
            share = (i + 1) / (len(self.trail) + 1)
            color = QColor(HOLD if self.paused else CANOPY)
            color.setAlphaF(0.45 * share)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(dot - origin, 2 + 3 * share, 2 + 3 * share)
        picture = self.amber if self.paused else self.picture
        painter.drawPixmap(QRect(self.SIZE // 2, self.SIZE // 2, 28, 28), picture)
        painter.end()


class UserButton(QPushButton):
    """Stop or Resume on the pill. A press the worker posted (its Drive pointer) is never the user's."""

    def mousePressEvent(self, event):
        if injected():
            event.ignore()
            return
        super().mousePressEvent(event)


class Pill(QWidget):
    """What Kitewake is doing, next to the kite, with Stop while a task runs and Resume while it is paused."""

    def __init__(self, on_stop, on_resume):
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("pill")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 4, 4)
        layout.setSpacing(6)
        self.dot = QLabel("●")
        self.text = QLabel("")
        self.text.setTextFormat(Qt.PlainText)  # it can show an element's name, which the app chose
        self.resume = UserButton("Resume")
        self.stop = UserButton("Stop")
        for button, act in ((self.resume, on_resume), (self.stop, on_stop)):
            button.setObjectName("run")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(act)
        self.resume.hide()
        for w in (self.dot, self.text, self.resume, self.stop):
            layout.addWidget(w)
        self.setStyleSheet(
            "QWidget#pill {background:transparent} QLabel {color:white; font-size:12px; font-weight:600}"
            " QPushButton#run {padding:2px 9px; border-radius:9px; font-size:12px}"
        )

    def show_state(self, state, text, stoppable, resumable=False):
        self.dot.setStyleSheet(f"color:{state.dot}")
        self.text.setText(text)
        self.resume.setVisible(resumable)
        self.stop.setVisible(stoppable)
        self.adjustSize()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(32, 35, 48, 235))
        painter.drawRoundedRect(self.rect(), self.height() / 2, self.height() / 2)
        painter.end()


class Companion:
    """The kite and the pill, moved together at 60 Hz while either shows.

    follow: rest next to the pointer when no task runs. speed: a SPEEDS name. While a task runs the kite
    rests next to the pointer between flights. stoppable: the task's Stop is offered on the pill; Drive
    offers "Esc twice to stop" instead, because the agent's own pointer could land on the pill. A task the
    user took over offers Resume and Stop in every mode: the agent does not move the pointer then.
    """

    def __init__(self, on_stop, on_resume=lambda: None, cursor=QCursor.pos, clock=time.monotonic):
        self.kite = Kite()
        self.pill = Pill(on_stop, on_resume)
        self.cursor, self.clock = cursor, clock
        self.enabled = True  # Settings: Show the companion
        self.follow = True
        self.factor = 1.0
        self.state = State.IDLE
        self.text = ""
        self.task = False
        self.stoppable = False
        self.reset_at = None
        self.tip = QPointF(self.cursor() + REST)
        self.flight = None  # (start, end, began, seconds)
        self.hold_until = 0.0  # a landed kite stays on its target this long
        self.trail = []
        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)

    def configure(self, enabled, follow, speed):
        self.enabled, self.follow, self.factor = enabled, follow, SPEEDS.get(speed, 1.0)
        self.refresh()

    def begin(self, state, stoppable):
        """A task or a recording starts."""
        self.task, self.stoppable = True, stoppable
        self.set_state(state)

    def end(self, result):
        """The task ended: Done or Error stays on the pill for a few seconds."""
        self.task = False
        state = {"Done": State.DONE, "Failed": State.ERROR}.get(result, State.IDLE)
        self.set_state(state, "Stopped" if result == "Stopped" else None)
        self.reset_at = self.clock() + HOLD_AFTER if state != State.IDLE else None
        if state == State.IDLE:
            self.state = State.IDLE
            self.refresh()

    def set_label(self, label, paused=False):
        """paused: the user took over and the task waits for Resume. A stop's "Paused" is not that."""
        self.set_state(State.TAKEN_OVER if paused else State.from_label(label))

    def set_state(self, state, text=None):
        self.state, self.text = state, text if text is not None else state.value
        self.reset_at = None
        yours = self.task and state == State.TAKEN_OVER
        self.pill.show_state(state, self.text, self.task and (self.stoppable or yours), yours)
        self.kite.set_paused(yours)
        self.refresh()

    def fly(self, point):
        """Fly the kite's tip to a logical desktop point, then stay there a moment."""
        if point is None or not self.enabled:
            return
        start = QPointF(self.tip)
        end = QPointF(point)
        seconds = flight_seconds(math.hypot(end.x() - start.x(), end.y() - start.y()), self.factor)
        self.flight = (start, end, self.clock(), seconds)
        self.hold_until = self.clock() + seconds + 1.6
        self.refresh()

    @property
    def showing(self):
        return self.enabled and (self.task or self.follow or self.state != State.IDLE or self.flight is not None)

    def refresh(self):
        if self.showing:
            self.timer.start(16)
            self.tick()
        else:
            self.timer.stop()
            self.flight = None
            self.trail = []
            self.kite.hide()
            self.pill.hide()

    def tick(self):
        now = self.clock()
        if self.reset_at is not None and now >= self.reset_at:
            self.reset_at = None
            self.state, self.text = State.IDLE, ""
            if not self.showing:
                return self.refresh()
        moved = bool(self.trail) or not self.kite.isVisible()
        if self.flight:
            start, end, began, seconds = self.flight
            u = min(1.0, (now - began) / seconds)
            self.tip = flight_point(start, end, u)
            self.trail = (self.trail + [QPointF(self.tip)])[-TRAIL:]
            moved = True
            if u >= 1:
                self.flight = None
        elif now >= self.hold_until and self.state != State.TAKEN_OVER:  # paused: it stays put, Resume within reach
            step = (QPointF(self.cursor() + REST) - self.tip) * 0.35  # catch up with the pointer, smoothly
            moved |= abs(step.x()) + abs(step.y()) >= 0.25
            self.tip += step
            self.trail = self.trail[1:]
        else:
            self.trail = self.trail[1:]
        if moved:  # at rest, nothing is redrawn
            self.kite.place(self.tip, self.trail)
            self.kite.show()
        if self.state == State.IDLE:
            self.pill.hide()
        else:
            x = round(self.tip.x()) + 34
            screen = QApplication.screenAt(self.tip.toPoint())
            if screen and x + self.pill.width() > screen.geometry().right():
                x = round(self.tip.x()) - 6 - self.pill.width()  # no room on the right: show it on the kite's left
            self.pill.move(x, round(self.tip.y()) + 22)
            self.pill.show()
        return None

    def hide(self):
        self.task = False
        self.state = State.IDLE
        self.flight = None
        self.refresh()
