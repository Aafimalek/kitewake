"""The companion: a kite that follows the pointer, flies to each target, and a pill that says what Kitewake does.

The Windows counterpart of app/Sources/FreefallClient/UI/BuddyModel.swift and the BuddyState of Theme.swift. Its motion
follows Clicky's cursor buddy: a spring behind the pointer, curved flights that face where they go, and a Guide point's
label typed out beside the kite. Coordinates are Qt's logical desktop points; region_point converts the brain's frame
pixels.
"""

import ctypes
import math
import time
from collections import deque
from ctypes import wintypes
from enum import Enum

import motion
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSizeF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QStaticText,
)
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget
from widgets import kite, painted

EVENT_TAG = 0x05C7_D1FE  # dwExtraInfo of the worker's own SendInput records (clients/core/src/safety.rs)
CANOPY, HOLD, CUTAWAY, LANDED = "#eb481e", "#d49a00", "#d0342c", "#13b569"


class State(Enum):
    IDLE = ""
    LISTENING = "Listening"
    TRANSCRIBING = "Transcribing"  # the talk key is up: the app, not the brain, says it
    STARTING = "Starting"  # a task is on its way and its model has not been asked yet: the app says it too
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
STAY = 1.6  # seconds a kite stays on an action's target, or on the last Guide drawing
DWELL = 0.6  # seconds on a Guide drawing while more wait their turn
FRAME = 16  # ms between frames while anything moves
TYPE = 0.04  # seconds per character of a point's label
SAY = 3.0  # seconds a typed label stays before it fades
FADE = 0.5  # seconds a label takes to fade
# Clicky follows the pointer with SwiftUI's spring(response: 0.2, dampingFraction: 0.6).
STIFFNESS = (2 * math.pi / 0.2) ** 2
DAMPING = 2 * 0.6 * (2 * math.pi / 0.2)
RETURN_FLIGHT = 40  # px: a kite this far from the pointer after a hold flies back instead of springing
COUNT_AFTER = 2  # seconds of Thinking before the pill counts them: a quick answer never shows a number
NOTE_FOR = 4.0  # seconds a note (notice) stays on the pill
GOT_UPDATE = "Got your update"  # the note for an update to the running task


def flight_seconds(distance, factor=1.0):
    """Clicky's flight time: longer for longer flights, 0.6 to 1.4 s at Normal speed."""
    return min(max(distance / 800, 0.6), 1.4) / factor


def arc_height(distance):
    """How far up the screen a flight's curve is pulled: Clicky's min(0.2 d, 80). The apex is half of it."""
    return min(distance * 0.2, 80)


class Flight:
    """A curved flight: a quadratic Bezier from start to end whose control point sits arc_height(d) up the screen from
    the middle of the line between them, so even a straight-down flight curves. home: back to the pointer."""

    def __init__(self, start, end, began, seconds, home=False):
        self.start, self.end, self.began, self.seconds, self.home = QPointF(start), QPointF(end), began, seconds, home
        dx, dy = end.x() - start.x(), end.y() - start.y()
        d = max(0.001, math.hypot(dx, dy))
        nx, ny = -dy / d, dx / d  # a unit normal of the line; take the one pointing up the screen
        if ny > 0 or (ny == 0 and nx > 0):
            nx, ny = -nx, -ny
        lift = arc_height(math.hypot(dx, dy))
        self.control = QPointF((start.x() + end.x()) / 2 + nx * lift, (start.y() + end.y()) / 2 + ny * lift)

    def done(self, now):
        return now >= self.began + self.seconds

    def pose(self, now):
        """(tip, angle in degrees, scale) at `now`. Eased in and out; the kite turns its tip toward where it is going
        and grows to 1.3x mid-flight, as Clicky's buddy does."""
        u = motion.clamp((now - self.began) / self.seconds) if self.seconds > 0 else 1.0
        e = motion.smoothstep(u)
        a, b, c = (1 - e) ** 2, 2 * (1 - e) * e, e * e
        tip = self.start * a + self.control * b + self.end * c
        tangent = (self.control - self.start) * (2 * (1 - e)) + (self.end - self.control) * (2 * e)
        lift = math.sin(math.pi * u)
        if tangent.manhattanLength() < 1e-6:
            return tip, 0.0, 1 + 0.3 * lift
        # The kite's tip points up and to the left (-135 degrees) at rest.
        turn = (math.degrees(math.atan2(tangent.y(), tangent.x())) + 135 + 180) % 360 - 180
        return tip, turn * min(1.0, 1.6 * lift), 1 + 0.3 * lift  # turned for all but a fifth at each end


def region_point(region, target):
    """A target in the brain's frame pixels as a logical desktop point, or None off every screen."""
    if not region or not target:
        return None
    left, top, width, height, fw, fh = region
    x, y = left + target["x"] * width / fw, top + target["y"] * height / fh
    for screen in QApplication.screens():
        g, ratio = screen.geometry(), screen.devicePixelRatio()
        # Choose the screen before rounding: its last pixel can round past the edge or onto a neighbour.
        dx, dy = x - g.x(), y - g.y()
        if 0 <= dx < g.width() * ratio and 0 <= dy < g.height() * ratio:
            return QPoint(min(g.right(), g.x() + round(dx / ratio)), min(g.bottom(), g.y() + round(dy / ratio)))
    return None


def screen_near(point):
    """The screen `point` is on, or the nearest one: between screens of different scale, Qt's desktop has gaps."""
    point = point.toPoint()

    def away(screen):
        g = screen.geometry()
        dx = max(g.left() - point.x(), 0, point.x() - g.right())
        dy = max(g.top() - point.y(), 0, point.y() - g.bottom())
        return dx * dx + dy * dy

    return QApplication.screenAt(point) or min(QApplication.screens(), key=away, default=None)


def injected():
    """True while the message being handled came from the worker's own input, never from the user."""
    return ctypes.windll.user32.GetMessageExtraInfo() == EVENT_TAG


WM_INPUT, RIDEV_REMOVE, RIDEV_INPUTSINK = 0x00FF, 0x1, 0x100


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT),
        ("usUsage", wintypes.USHORT),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


def watch_pointer(hwnd):
    """Have Windows post WM_INPUT to hwnd for each mouse move, even while another app is in front; None stops it.

    Posted messages, not a hook: the user's pointer never waits for Kitewake. True when Windows agreed."""
    device = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK if hwnd else RIDEV_REMOVE, hwnd)  # the generic mouse
    return bool(ctypes.windll.user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device)))


class Kite(QWidget):
    """The kite and its trail. Never takes a click or focus. moved(): a mouse moved, while the companion asked."""

    SIZE = 160  # the trail is drawn inside this square around the tip

    def __init__(self, moved=lambda: None):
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
        self.moved = moved
        self.tip = QPointF()
        self.trail = []
        self.angle, self.scale = 0.0, 1.0

    def place(self, tip, trail, angle=0.0, scale=1.0):
        if self.isVisible() and (tip, trail, angle, scale) == (self.tip, self.trail, self.angle, self.scale):
            return
        self.tip, self.trail, self.angle, self.scale = QPointF(tip), list(trail), angle, scale
        self.move(round(tip.x()) - self.SIZE // 2, round(tip.y()) - self.SIZE // 2)
        self.update()

    def set_paused(self, paused):
        if paused != self.paused:
            self.paused = paused
            self.update()

    def nativeEvent(self, kind, message):
        if wintypes.MSG.from_address(int(message)).message == WM_INPUT:
            self.moved()
        return super().nativeEvent(kind, message)  # unhandled, so Windows frees the raw input

    @painted
    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            origin = self.tip - QPointF(self.SIZE / 2, self.SIZE / 2)
            painter.setPen(Qt.NoPen)
            hue = HOLD if self.paused else CANOPY
            for i, dot in enumerate(self.trail):
                share = (i + 1) / (len(self.trail) + 1)
                color = QColor(hue)
                color.setAlphaF(0.45 * share)
                painter.setBrush(color)
                painter.drawEllipse(dot - origin, 2 + 3 * share, 2 + 3 * share)
            painter.translate(self.SIZE // 2, self.SIZE // 2)  # the tip: the kite turns and grows around it
            if self.angle or self.scale != 1:
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.rotate(self.angle)
                painter.scale(self.scale, self.scale)
            if self.scale > 1:  # in flight: a glow that swells as the kite does
                glow = QColor(hue)
                glow.setAlphaF(min(1.0, (self.scale - 1) / 0.3) * 0.35)
                halo = QRadialGradient(QPointF(14, 14), 30)
                halo.setColorAt(0, glow)
                halo.setColorAt(1, Qt.transparent)
                painter.setBrush(halo)
                painter.drawEllipse(QPointF(14, 14), 30, 30)
            painter.drawPixmap(QRect(0, 0, 28, 28), self.amber if self.paused else self.picture)


class Bubble(QWidget):
    """A Guide point's label beside the kite: it springs up from half size with a glow and types out. Plain text only:
    the model wrote it. Never takes a click or focus, since Drive's pointer can land on it."""

    GLOW = 16  # room around the box for its glow
    PAD = QSizeF(10, 6)

    def __init__(self):
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput
        super().__init__(None, flags | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.font = QFont(self.font())
        self.font.setPixelSize(13)
        self.font.setWeight(QFont.DemiBold)
        self.metrics = QFontMetricsF(self.font)
        self.text = QStaticText()
        self.text.setTextFormat(Qt.PlainText)
        self.full = ""
        self.chars, self.grow, self.opacity = 0, 1.0, 1.0
        self.left = False  # the box opens to the kite's left

    def say(self, text):
        self.full = text
        self.chars = -1
        box = self.box_size(text)
        self.resize(round(box.width()) + 2 * self.GLOW, round(box.height()) + 2 * self.GLOW)

    def box_size(self, text):
        return QSizeF(
            self.metrics.horizontalAdvance(text) + 2 * self.PAD.width(), self.metrics.height() + 2 * self.PAD.height()
        )

    def pose(self, chars, grow, opacity, left):
        if (chars, grow, opacity, left) == (self.chars, self.grow, self.opacity, self.left):
            return
        if chars != self.chars:
            self.text.setText(self.full[:chars])
        self.chars, self.grow, self.opacity, self.left = chars, grow, opacity, left
        self.update()

    @painted
    def paintEvent(self, event):
        shown = self.full[: self.chars]
        box = QRectF(self.GLOW, self.GLOW, *self.box_size(shown).toTuple())
        if self.left:
            box.moveRight(self.width() - self.GLOW)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setOpacity(self.opacity)
            if self.grow != 1:  # spring out of the side next to the kite
                anchor = QPointF(box.right() if self.left else box.left(), box.center().y())
                painter.translate(anchor)
                painter.scale(self.grow, self.grow)
                painter.translate(-anchor)
            outline = QPainterPath()
            outline.addRoundedRect(box, 8, 8)
            # Clicky's glow: brighter and wider while the label is still small.
            bloom = motion.clamp(1 - self.grow)
            radius = 6 + 16 * bloom
            for share in (1.0, 0.6, 0.3):
                glow = QColor(CANOPY)
                glow.setAlphaF(min(1.0, 0.25 + 0.5 * bloom) * 0.35)
                painter.strokePath(outline, QPen(glow, radius * share, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.fillPath(outline, QColor(32, 35, 48, 240))
            painter.strokePath(outline, QPen(QColor(CANOPY), 1.5))
            painter.setPen(Qt.white)
            painter.setFont(self.font)
            painter.drawStaticText(box.topLeft() + QPointF(self.PAD.width(), self.PAD.height()), self.text)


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

    def show_state(self, state, text, stoppable, resumable=False, name=None, counting=""):
        self.dot.setStyleSheet(f"color:{state.dot}")
        self.say(text, name or text, counting)
        self.resume.setVisible(resumable)
        self.stop.setVisible(stoppable)
        self.layout().setContentsMargins(10, 4, 4 if stoppable or resumable else 12, 4)  # words need more room
        self.adjustSize()

    def say(self, text, name, counting=""):
        """name: what a screen reader hears, when the text counts seconds it should not read out each time.
        counting: the words that seconds follow while the task thinks. The text keeps room for both from the start,
        under a note too, so Stop never moves from under the pointer."""
        if name != self.text.accessibleName():  # an unchanged name is not announced again
            self.text.setAccessibleName(name)
        room = 0
        if counting:
            self.text.ensurePolished()  # with the style sheet's font
            advance = self.text.fontMetrics().horizontalAdvance
            room = max(advance(GOT_UPDATE), *(advance(f"{counting} · {str(digit) * 3} s") for digit in range(10))) + 1
        if text != self.text.text() or room != self.text.minimumWidth():
            self.text.setMinimumWidth(room)
            self.text.setText(text)
            self.adjustSize()

    @painted
    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(32, 35, 48, 235))
            painter.drawRoundedRect(self.rect(), self.height() / 2, self.height() / 2)


class Companion:
    """The kite, its label and the pill. Frames come 60 times a second only while something moves; otherwise the timer
    waits for the next deadline (a hold ends, a label fades, Done clears) or stops, and a mouse move wakes the kite.

    follow: rest next to the pointer when no task runs. speed: a SPEEDS name. While a task runs the kite
    rests next to the pointer between flights. stoppable: the task's Stop is offered on the pill; Drive
    offers "Esc twice to stop" instead, because the agent's own pointer could land on the pill. A task the
    user took over offers Resume and Stop in every mode: the agent does not move the pointer then, and the amber kite
    stays where it is so Resume can be clicked.
    """

    def __init__(self, on_stop, on_resume=lambda: None, cursor=QCursor.pos, clock=time.monotonic):
        self.kite = Kite(self.pointer_moved)
        self.bubble = Bubble()
        self.pill = Pill(on_stop, on_resume)
        self.cursor, self.clock = cursor, clock
        self.enabled = True  # Settings: Show the companion
        self.follow = True
        self.factor = 1.0
        self.state = State.IDLE
        self.text = ""
        self.since = 0.0  # when the pill began to show this state
        self.step = 0  # while a task thinks: the number of the step the model plans, from 2 on
        self.note, self.note_until = "", 0.0  # a few words the pill says over the task's state for a moment
        self.task = False
        self.stoppable = False
        self.reset_at = None
        self.tip = QPointF(self.cursor() + REST)
        self.velocity = QPointF()
        self.angle, self.scale = 0.0, 1.0
        self.flight = None
        self.visits = deque(maxlen=8)  # Guide drawings and points still to fly to, with their labels
        self.label = ""  # the label of the place the kite flies to or rests on
        self.said_at = None  # when the kite landed with that label
        self.landed_at = 0.0
        self.hold_until = 0.0  # a landed kite stays on its target until then
        self.away = False  # on a target, not beside the pointer
        self.trail = []
        self.last = None  # the clock at the last frame
        self.watching = False  # Windows posts the kite each mouse move
        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)

    def configure(self, enabled, follow, speed):
        self.enabled, self.follow, self.factor = enabled, follow, SPEEDS.get(speed, 1.0)
        self.refresh()

    def begin(self, state, stoppable):
        """A task or a recording starts, with the last one's drawings gone: nothing of its tour or labels stays."""
        self.task, self.stoppable = True, stoppable
        self.recall()
        self.set_state(state)

    def end(self, result):
        """The task ended: Done or Error stays on the pill for a few seconds. A task that did not finish takes back
        the places it sent the kite to, and their labels, at once."""
        self.task = False
        if result != "Done":
            self.recall()
        state = {"Done": State.DONE, "Failed": State.ERROR}.get(result, State.IDLE)
        self.set_state(state, "Stopped" if result == "Stopped" else None)
        self.reset_at = self.clock() + HOLD_AFTER if state != State.IDLE else None
        self.refresh()  # again, now that there is a time to clear the pill at

    def set_label(self, label, paused=False, step=0):
        """paused: the user took over and the task waits for Resume. A stop's "Paused" is not that. step: the
        number of the step the task is on."""
        self.set_state(State.TAKEN_OVER if paused else State.from_label(label), step=step)

    def set_state(self, state, text=None, step=0):
        if state != self.state:
            self.since = self.clock()
        if state not in (State.THINKING, State.WORKING):  # the user is needed, or the task ended: no more note
            self.note_until = 0.0
        self.state, self.text, self.step = state, text if text is not None else state.value, step
        self.reset_at = None
        if self.still:
            self.halt()
        yours = self.task and state == State.TAKEN_OVER
        stoppable = self.task and (self.stoppable or yours)
        self.pill.show_state(state, self.words(), stoppable, yours, self.words(counted=False), self.counting)
        self.kite.set_paused(yours)
        self.refresh()

    def notice(self, text):
        """Say `text` on the pill for a few seconds over what the task does, which it says again after. A state
        that needs the user, or the task's end, takes the pill back at once, and never gives it to a note."""
        if self.task and self.state in (State.THINKING, State.WORKING):
            self.note, self.note_until = text, self.clock() + NOTE_FOR
            self.set_state(self.state, self.text, self.step)

    @property
    def thinking(self):
        """A task waits for its model: the pill counts the seconds."""
        return self.task and self.state == State.THINKING and self.text == State.THINKING.value

    @property
    def counting(self):
        """While a task thinks, the words its seconds follow, whatever note is over them. Empty otherwise."""
        if not self.thinking:
            return ""
        return " · ".join([self.text] + ([f"step {self.step}"] if self.step > 1 else []))

    def words(self, now=None, counted=True):
        """What the pill says. While a task thinks, which step it plans and, after a moment, for how long: never
        anything the task types or reads. counted=False: without the seconds."""
        if (self.clock() if now is None else now) < self.note_until:
            return self.note
        if not self.thinking:
            return self.text
        seconds = int((self.clock() if now is None else now) - self.since)
        return self.counting + (f" · {seconds} s" if counted and seconds >= COUNT_AFTER else "")

    @property
    def still(self):
        """Paused for the user: the kite starts no flight and leaves the pointer be, so Resume stays put."""
        return self.state == State.TAKEN_OVER

    def fly(self, point):
        """An action's target: fly the kite's tip there now, ahead of any Guide places waiting, then stay a moment."""
        if point is None or not self.enabled:
            return
        self.visits.clear()
        self.start(QPointF(point), "", self.clock())
        self.refresh()

    def visit(self, point, label=""):
        """A Guide drawing or point: fly there after the places before it, and type the label beside the kite."""
        if point is None or not self.enabled:
            return
        now = self.clock()
        if (self.flight and not self.flight.home) or now < self.hold_until:
            self.visits.append((QPointF(point), label))
            if not self.flight and not self.label:  # resting on a drawing: the next one need not wait the whole stay
                self.hold_until = min(self.hold_until, self.landed_at + DWELL)
        else:
            self.start(QPointF(point), label, now)
        self.refresh()

    def start(self, point, label, now):
        self.label, self.said_at = label, None
        distance = math.hypot(point.x() - self.tip.x(), point.y() - self.tip.y())
        seconds = 0.0 if motion.reduced() else flight_seconds(distance, self.factor)
        self.flight = Flight(self.tip, point, now, seconds)
        self.hold_until = 0.0
        self.away = False

    def land(self, now):
        flight, self.flight = self.flight, None
        self.tip, self.angle, self.scale = QPointF(flight.end), 0.0, 1.0
        if flight.home:
            return
        self.away, self.landed_at = True, now
        if self.label:
            self.said_at = now
            self.bubble.say(self.label)
            self.hold_until = now + self.said_for(self.label)
        else:
            self.hold_until = now + (DWELL if self.visits else STAY)

    @staticmethod
    def said_for(label):
        """Seconds from landing until a label has typed out, stayed and faded."""
        return (len(label) - 1) * TYPE + SAY + FADE

    @property
    def showing(self):
        """Whether the kite belongs on screen: while a task runs, while its result stays on the pill, and whenever it
        follows the pointer. Every frame asks, so a flight or a Guide visit never outlasts it."""
        return self.enabled and (self.task or self.follow or self.state != State.IDLE)

    def refresh(self):
        if self.showing:
            self.tick()
        else:  # hidden, and as a new kite: upright, going nowhere, deaf to the mouse
            self.timer.stop()
            self.watch(False)
            self.flight = None
            self.visits.clear()
            self.label, self.said_at = "", None
            self.hold_until = 0.0
            self.away = False
            self.angle, self.scale = 0.0, 1.0
            self.trail = []
            self.velocity = QPointF()
            self.last = None
            self.kite.hide()
            self.bubble.hide()
            self.pill.hide()

    def pointer_moved(self):
        """Windows posted a mouse report while the kite rested beside the pointer, where a frame leaves it exactly. A
        report that left the pointer where it was (held at a screen edge, or by a game) changes nothing."""
        if self.watching and QPointF(self.cursor() + REST) != self.tip:
            self.tick()

    def forget(self):
        """The drawings are gone: no Guide places left to visit."""
        self.visits.clear()

    def recall(self):
        """Leave every place now, its label too, and go back beside the pointer."""
        self.visits.clear()
        self.label, self.said_at = "", None
        self.hold_until = 0.0
        if self.flight and not self.flight.home:  # cut short: the next frame flies home from where the kite is
            self.flight, self.away = None, True
            self.angle, self.scale = 0.0, 1.0

    def halt(self):
        """The user took over: stop dead, so Resume does not move from under the pointer. A Guide place it was on its
        way to waits first in line until Resume."""
        if self.flight:
            if self.label:
                self.visits.appendleft((self.flight.end, self.label))
            self.flight, self.away = None, True
            self.label, self.said_at = "", None
        self.angle, self.scale = 0.0, 1.0
        self.velocity, self.trail = QPointF(), []

    def tick(self):
        now = self.clock()
        dt = 0.0 if self.last is None else min(0.05, max(0.0, now - self.last))
        self.last = now
        if self.reset_at is not None and now >= self.reset_at:
            self.reset_at = None
            self.state, self.text = State.IDLE, ""
        if not self.showing:
            return self.refresh()
        if not self.kite.isVisible():  # appearing: beside the pointer, not where it was last hidden
            self.tip = QPointF(self.cursor() + REST)
        moving = self.advance(now, dt)
        talking, word_at = self.speak(now)
        self.kite.place(self.tip, self.trail, self.angle, self.scale)
        self.kite.show()
        if self.state == State.IDLE:
            self.pill.hide()
        else:
            self.pill.say(self.words(now), self.words(now, counted=False), self.counting)
            self.pill.move(self.pill_place())
            self.pill.show()
        if moving or talking:
            self.watch(False)
            self.wake_in(FRAME)
            return None
        # While a task thinks, the pill's count goes up once a second: the only wake it needs then.
        count_at = self.since + max(COUNT_AFTER, math.floor(now - self.since) + 1) if self.thinking else None
        moments = (self.reset_at, self.hold_until, word_at, count_at, self.note_until)
        deadlines = [t for t in moments if t is not None and t > now]
        # Resting beside the pointer, a mouse move wakes it; on a target or paused, the pointer does not matter.
        beside = now >= self.hold_until and not self.still
        if not self.watch(beside) and beside:
            deadlines.append(now + 0.1)  # no word from Windows on mouse moves: look for the pointer ten times a second
        if deadlines:
            self.wake_in(max(FRAME, math.ceil((min(deadlines) - now) * 1000)))
        else:
            self.timer.stop()
            self.last = None
        return None

    def pill_place(self):
        """Where the pill goes: below the kite and to its right, or to its left with no room there, and always whole
        on the kite's screen clear of the taskbar, so Resume and Stop can be clicked."""
        x, y = round(self.tip.x()) + 34, round(self.tip.y()) + 22
        if screen := screen_near(self.tip):
            room, width, height = screen.availableGeometry(), self.pill.width(), self.pill.height()
            if x + width > room.right():
                x = round(self.tip.x()) - 6 - width
            x = max(room.left(), min(x, room.right() + 1 - width))
            y = max(room.top(), min(y, room.bottom() + 1 - height))
        return QPoint(x, y)

    def wake_in(self, ms):
        if ms != self.timer.interval() or not self.timer.isActive():
            self.timer.setTimerType(Qt.CoarseTimer if ms <= FRAME else Qt.PreciseTimer)  # a coarse long wait drifts
            self.timer.start(ms)

    def watch(self, on):
        """Whether Windows wakes the kite when the mouse moves. True while it does."""
        on = on and self.kite.isVisible()
        if on != self.watching:
            self.watching = watch_pointer(int(self.kite.winId()) if on else None) and on
        return self.watching

    def advance(self, now, dt):
        """Move the kite one frame. True while it moves."""
        if self.flight is None and now >= self.hold_until and not self.still:
            if self.said_at is not None:  # its label has had its time
                self.label, self.said_at = "", None
            if self.visits:
                self.start(*self.visits.popleft(), now)
            elif self.away:
                self.away = False
                home = QPointF(self.cursor() + REST)
                if (home - self.tip).manhattanLength() > RETURN_FLIGHT and not motion.reduced():
                    distance = math.hypot(home.x() - self.tip.x(), home.y() - self.tip.y())
                    self.flight = Flight(self.tip, home, now, flight_seconds(distance, self.factor), home=True)
        if self.flight:
            if self.flight.done(now):
                self.land(now)
            else:
                self.tip, self.angle, self.scale = self.flight.pose(now)
                self.trail = (self.trail + [QPointF(self.tip)])[-TRAIL:]
            return True
        self.trail = self.trail[1:]
        if now < self.hold_until or self.still:
            return bool(self.trail)
        return self.follow_pointer(dt) or bool(self.trail)

    def follow_pointer(self, dt):
        """Spring toward the pointer. True until the kite comes to rest."""
        target = QPointF(self.cursor() + REST)
        if not motion.reduced():
            steps = max(1, math.ceil(dt * 240))
            for _ in range(steps):
                pull = (target - self.tip) * STIFFNESS - self.velocity * DAMPING
                self.velocity += pull * (dt / steps)
                self.tip += self.velocity * (dt / steps)
            if (target - self.tip).manhattanLength() > 0.5 or self.velocity.manhattanLength() > 5:
                return True
        self.tip, self.velocity = target, QPointF()
        return False

    def speak(self, now):
        """Show the label typed out beside the kite. (True while it changes, when it next changes)."""
        if not self.label or self.said_at is None:
            self.bubble.hide()
            return False, None
        t = now - self.said_at
        fade_at = (len(self.label) - 1) * TYPE + SAY
        if t >= fade_at + FADE:
            self.label, self.said_at = "", None
            self.bubble.hide()
            return False, None
        still = motion.reduced()
        chars = len(self.label) if still else min(len(self.label), 1 + int(t / TYPE))
        grow = 1.0 if still else motion.pop(t)
        opacity = 1.0 if t < fade_at else 1 - motion.ease_out((t - fade_at) / FADE)
        box = self.bubble.box_size(self.label)
        x = round(self.tip.x()) + 34
        screen = screen_near(self.tip)
        left = bool(screen and x + box.width() > screen.geometry().right())
        if left:
            x = round(self.tip.x()) - 8 - round(box.width())  # no room on the right: on the kite's left
        pill_y = self.pill_place().y()
        height = round(box.height())
        top = pill_y - 4 - height  # just above the pill
        if screen:
            room = screen.geometry()
            if left and x < room.left() and box.width() <= room.width():
                # Neither side fits. Centre above the point, or below the pill near the top edge.
                x = room.left() + (room.width() - round(box.width())) // 2
                top = min(top, round(self.tip.y()) - 12 - height)
                if top < room.top():
                    top = pill_y + self.pill.height() + 4
            top = max(top, room.top())
        self.bubble.pose(chars, grow, opacity, left)
        self.bubble.move(x - Bubble.GLOW, top - Bubble.GLOW)
        self.bubble.show()
        changing = chars < len(self.label) or grow != 1 or t >= fade_at
        return changing, self.said_at + fade_at

    def hide(self):
        self.task = False
        self.state = State.IDLE
        self.flight = None
        self.refresh()
