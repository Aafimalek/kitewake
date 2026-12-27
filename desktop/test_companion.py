"""The companion and its pill, drawings a click or one Esc dismisses, and what of Kitewake the model may see."""

import ctypes
import sys
import threading
from types import SimpleNamespace

import pytest
from companion import FADE, HOLD_AFTER, REST, SAY, STAY, TRAIL, TYPE, Companion, Flight, State, flight_seconds
from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

REGION = (0, 0, 480, 300, 480, 300)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def watched(monkeypatch):
    """Each window Windows was asked to post mouse moves to (None: stop), instead of asking it."""
    asked = []
    monkeypatch.setattr("companion.watch_pointer", lambda hwnd: asked.append(hwnd) or True)
    return asked


@pytest.fixture
def kite(app, watched):
    """A companion with a fixed pointer and a clock the test moves."""
    pointer, clock, stops, resumes = [QPoint(400, 300)], Clock(), [], []
    c = Companion(lambda: stops.append(True), lambda: resumes.append(True), cursor=lambda: pointer[0], clock=clock)
    c.pointer, c.time, c.stops, c.resumes, c.watched = pointer, clock, stops, resumes, watched
    yield c
    c.configure(False, False, "Normal")


def settle(c, seconds=2.0):
    """Run the companion's frames for `seconds`, 60 a second."""
    for _ in range(round(seconds * 60)):
        c.time.t += 1 / 60
        c.tick()


def until(c, seconds):
    """Run frames until `seconds` have passed, then one more frame exactly then."""
    end = c.time.t + seconds
    while c.time.t + 1 / 60 < end:
        c.time.t += 1 / 60
        c.tick()
    c.time.t = end
    c.tick()


def run(c, seconds=60.0, frame=lambda: None):
    """Let the companion's own timer drive it, as the event loop does: wake when it asks, for `seconds` or until it
    stops. Unlike settle(), nothing ticks a kite that has stopped its timer. frame() runs after each wake."""
    end = c.time.t + seconds
    while c.timer.isActive() and c.time.t < end:
        c.time.t = min(c.time.t + c.timer.interval() / 1000, end)
        c.timer.timeout.emit()
        frame()


def finish(c, result):
    """End the task as Panel.complete does: one that did not finish clears its drawings first."""
    if result != "Done":
        c.forget()
    c.end(result)


def test_the_pill_names_what_the_brain_says():
    assert [State.from_label(w) for w in ("Listening", "Thinking", "Working", "Waiting for you", "Paused")] == [
        State.LISTENING,
        State.THINKING,
        State.WORKING,
        State.WAITING,
        State.PAUSED,
    ]
    assert State.from_label("Done") == State.from_label("Nonsense") == State.IDLE  # only the app says Done
    assert State.WAITING.dot == State.PAUSED.dot != State.WORKING.dot
    assert len({State.ERROR.dot, State.DONE.dot, State.WORKING.dot}) == 3


def test_a_flight_takes_clickys_time_and_curves_up_the_screen():
    assert flight_seconds(100) == 0.6 and flight_seconds(800) == 1.0 and flight_seconds(5000) == 1.4
    assert flight_seconds(800, factor=1.6) < flight_seconds(800) < flight_seconds(800, factor=0.65)
    flight = Flight(QPointF(0, 500), QPointF(800, 500), began=10.0, seconds=1.0)
    assert flight.pose(10.0) == (QPointF(0, 500), 0.0, 1.0)
    tip, angle, scale = flight.pose(10.5)
    # The control point rises min(0.2 d, 80) = 80 px, so the curve's middle is 40 px up.
    assert (tip - QPointF(400, 460)).manhattanLength() < 1e-6
    assert angle == pytest.approx(135) and scale == pytest.approx(1.3)  # tip turned to face right, grown 1.3x
    assert flight.pose(10.25)[0].x() < 200  # eased in: a quarter of the time covers less than a quarter of the way
    end, angle, scale = flight.pose(11.0)
    assert end == QPointF(800, 500) and abs(angle) < 1e-9 and scale == pytest.approx(1)
    short = Flight(QPointF(0, 100), QPointF(100, 100), began=0.0, seconds=0.6)
    assert short.pose(0.3)[0].y() == pytest.approx(100 - 0.2 * 100 / 2)  # a short hop arcs less
    down = Flight(QPointF(400, 0), QPointF(400, 800), began=0.0, seconds=1.0)
    tip, angle, _ = down.pose(0.5)
    assert tip.x() != pytest.approx(400) and angle == pytest.approx(-135, abs=20)  # curves, tip pointing down


def test_the_kite_follows_the_pointer_on_a_spring_and_hides_when_told_not_to(kite):
    kite.configure(True, True, "Normal")
    settle(kite)
    assert kite.kite.isVisible() and not kite.pill.isVisible()
    assert kite.tip == QPointF(kite.pointer[0] + REST)
    kite.pointer[0] = QPoint(600, 300)  # 200 px to the right
    target = QPointF(kite.pointer[0] + REST)
    kite.tick()
    xs = []
    for _ in range(60):
        kite.time.t += 1 / 60
        kite.tick()
        xs.append(kite.tip.x())
    assert 400 + REST.x() < xs[0] < target.x() - 100  # it chases the pointer, not jumps to it
    assert max(xs) > target.x() + 2  # and swings a little past it, as a spring does
    assert kite.tip == target and not kite.timer.isActive()  # then comes to rest, and its frames stop
    kite.configure(True, False, "Normal")  # no task and no following: nothing on screen
    assert not kite.kite.isVisible() and not kite.timer.isActive()


def test_an_idle_kite_sleeps_until_the_mouse_moves(kite):
    from companion import WM_INPUT

    kite.configure(True, True, "Normal")
    settle(kite)
    assert not kite.timer.isActive() and kite.watched == [int(kite.kite.winId())]
    kite.pointer[0] = QPoint(300, 200)
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(int(kite.kite.winId())), WM_INPUT, 0, 0)  # a mouse moved
    QApplication.processEvents()
    assert kite.timer.isActive() and kite.timer.interval() == 16 and kite.watched[-1] is None
    settle(kite, 1)
    assert kite.tip == QPointF(QPoint(300, 200) + REST) and not kite.timer.isActive()
    assert kite.watched[-1] == int(kite.kite.winId())
    kite.configure(True, False, "Normal")
    assert kite.watched[-1] is None


def test_the_kite_flies_to_a_target_turning_and_growing_then_returns(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=True)  # a flight is an action's: Thinking would count its seconds
    settle(kite)
    kite.fly(QPoint(800, 300))  # 376 px: a 0.6 s flight
    kite.time.t += 0.3
    kite.tick()
    assert 0 < len(kite.trail) <= TRAIL
    assert kite.kite.scale == pytest.approx(1.3) and kite.kite.angle == pytest.approx(135, abs=25)
    kite.time.t += 0.31
    kite.tick()
    assert kite.tip == QPointF(800, 300) and kite.flight is None and (kite.kite.angle, kite.kite.scale) == (0, 1)
    settle(kite, STAY - 0.1)  # it stays on the target a moment
    assert kite.tip == QPointF(800, 300) and not kite.trail
    assert kite.timer.isActive() and kite.timer.interval() > 16  # asleep until the stay ends
    settle(kite, 0.2)
    assert kite.flight is not None and kite.flight.home  # then flies home
    settle(kite, 2)
    assert kite.tip == QPointF(kite.pointer[0] + REST) and not kite.trail and not kite.timer.isActive()


def test_guide_places_wait_their_turn_and_an_action_goes_first(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=True)
    settle(kite)
    kite.visit(QPoint(100, 100))
    kite.visit(QPoint(700, 100))
    until(kite, kite.flight.seconds)
    assert kite.tip == QPointF(100, 100)
    settle(kite, 0.5)
    assert kite.tip == QPointF(100, 100)  # a moment on the first drawing
    until(kite, 0.2 + flight_seconds(600))
    assert kite.tip == QPointF(700, 100)  # then the next
    kite.visit(QPoint(100, 500))
    kite.fly(QPoint(400, 400))  # what the agent does now goes ahead of what it showed
    until(kite, kite.flight.seconds)
    assert kite.tip == QPointF(400, 400) and not kite.visits


def test_a_point_types_its_label_beside_the_kite_then_fades(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=True)
    settle(kite)
    kite.visit(QPoint(800, 300), "Click Save")
    kite.time.t += 0.3
    kite.tick()
    assert not kite.bubble.isVisible()  # not before it lands
    until(kite, kite.flight.seconds - 0.3)
    shown = []
    for t in (0.01, 0.13, 0.21, 0.37, 1.0):
        until(kite, kite.said_at + t - kite.time.t)
        shown.append(kite.bubble.full[: kite.bubble.chars])
    assert shown == ["C", "Clic", "Click ", "Click Save", "Click Save"]  # 40 ms a character
    assert kite.bubble.isVisible() and kite.bubble.text.textFormat() == Qt.PlainText
    assert kite.bubble.x() > kite.tip.x() and kite.bubble.geometry().bottom() < kite.pill.geometry().bottom()
    assert kite.bubble.grow == 1 and kite.bubble.opacity == 1
    assert kite.timer.interval() > 2000  # it sleeps while the label stays
    fade_at = kite.said_at + 9 * TYPE + SAY
    kite.time.t = fade_at + FADE / 2
    kite.tick()
    assert 0 < kite.bubble.opacity < 0.5 and kite.tip == QPointF(800, 300)  # eased out, the kite still there
    kite.time.t = fade_at + FADE
    kite.tick()
    assert not kite.bubble.isVisible() and kite.flight is not None and kite.flight.home


@pytest.mark.parametrize("y", [2, 180, 395])
def test_a_guide_label_that_fits_neither_side_stays_clear_of_the_target_and_pill(kite, monkeypatch, y):
    label = "Select Continue to review your changes before saving"
    bubble = kite.bubble
    # Make the screen narrow enough for this font that the label fits only across the middle.
    x = round(bubble.box_size(label).width()) - 40
    room = QRect(0, 0, 2 * x, 400)
    screen = SimpleNamespace(geometry=lambda: room, availableGeometry=lambda: room)
    monkeypatch.setattr("companion.screen_near", lambda point: screen)
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=True)
    kite.visit(QPoint(x, y), label)
    until(kite, kite.flight.seconds + len(label) * TYPE + 0.1)
    assert bubble.isVisible() and bubble.chars == len(label)
    glow = bubble.GLOW
    body = bubble.geometry().adjusted(glow, glow, -glow, -glow)
    assert room.contains(body)
    assert not body.intersects(QRect(x - 8, y - 8, 16, 16))
    assert not body.intersects(kite.pill.geometry())


def test_a_label_springs_up_from_half_size():
    from motion import pop

    sizes = [pop(t / 100) for t in range(0, 100)]
    settled = pop(0.9)
    assert sizes[0] == 0.5 and max(sizes) > 1.02 and settled == 1  # overshoots, then settles exactly


def test_a_resting_kite_wakes_to_clear_done_and_still_follows_the_pointer(kite):
    from companion import WM_INPUT

    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=True)
    settle(kite)
    assert not kite.timer.isActive()  # at rest beside the pointer: no frames
    kite.end("Done")
    assert kite.timer.isActive() and kite.timer.interval() == round(HOLD_AFTER * 1000)  # it wakes to clear Done
    assert kite.watched[-1] == int(kite.kite.winId())  # and a mouse move wakes it before then
    kite.pointer[0] = QPoint(250, 250)
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(int(kite.kite.winId())), WM_INPUT, 0, 0)
    QApplication.processEvents()
    assert kite.timer.interval() == 16
    kite.time.t += HOLD_AFTER
    kite.timer.timeout.emit()  # the timer's wake
    assert kite.state == State.IDLE and not kite.pill.isVisible() and not kite.kite.isVisible()


def assert_at_rest(kite, follow):
    """Follow on: resting beside the pointer, which wakes it. Off: hidden, no frames, the mouse not watched."""
    assert not kite.timer.isActive() and not kite.bubble.isVisible() and not kite.pill.isVisible()
    if follow:
        assert kite.kite.isVisible() and kite.tip == QPointF(kite.pointer[0] + REST)
        assert kite.watching and kite.watched[-1] == int(kite.kite.winId())
    else:
        assert not kite.kite.isVisible() and not kite.watching and kite.watched[-1:] in ([], [None])
        kite.pointer[0] = QPoint(250, 250)
        kite.pointer_moved()
        assert not kite.kite.isVisible() and not kite.timer.isActive()


GUIDE_PLACES = [(QPoint(100, 100), "Open the File menu"), (QPoint(900, 150), ""), (QPoint(150, 600), "Click Save")]


@pytest.mark.parametrize("follow", [False, True], ids=["follow-off", "follow-on"])
@pytest.mark.parametrize("ending", ["Done", "Failed", "Stopped"])
@pytest.mark.parametrize(
    "work, lead",
    [("guide", 0.0), ("guide", 1.2), ("guide", 3.0), ("guide", 5.0)]  # Guide: three places, then the end
    + [("drive", 0.0), ("drive", 0.3), ("drive", 1.0), ("drive", 2.0)],  # Drive: one far action, then the end
)
def test_once_a_task_ends_the_kite_hides_or_rests_beside_the_pointer(kite, follow, ending, work, lead):
    # Each `lead` ends the task at a different point of the flights; some used to leave a follow-off kite on screen.
    kite.configure(True, follow, "Normal")
    kite.begin(State.WORKING, stoppable=work == "guide")
    run(kite)
    if work == "guide":
        for point, label in GUIDE_PLACES:
            kite.visit(point, label)
    else:
        kite.fly(QPoint(1900, 1050))  # 1.4 s there, 1.6 s on it and 1.4 s back: longer than Done stays
    run(kite, lead)
    finish(kite, ending)
    run(kite)
    assert_at_rest(kite, follow)
    kite.begin(State.THINKING, stoppable=True)  # the next task finds it upright beside the pointer
    assert kite.kite.isVisible() and kite.tip == QPointF(kite.pointer[0] + REST) and kite.flight is None
    assert (kite.kite.angle, kite.kite.scale) == (0, 1)


@pytest.mark.parametrize("follow", [False, True], ids=["follow-off", "follow-on"])
@pytest.mark.parametrize("ending", ["Failed", "Stopped"])
@pytest.mark.parametrize("landed", [True, False], ids=["typing", "flying"])
def test_a_task_that_fails_or_stops_takes_its_label_away_at_once(kite, follow, ending, landed):
    kite.configure(True, follow, "Normal")
    kite.begin(State.WORKING, stoppable=True)
    run(kite)
    kite.visit(QPoint(900, 300), "Type the quarterly totals in column C, then press Save")
    run(kite, kite.flight.seconds + 0.5 if landed else 0.3)
    assert kite.bubble.isVisible() == landed
    finish(kite, ending)
    shown = [kite.bubble.isVisible()]
    run(kite, frame=lambda: shown.append(kite.bubble.isVisible()))
    assert not any(shown)  # gone at once, and it never comes back
    assert_at_rest(kite, follow)


def test_a_new_task_starts_without_the_last_ones_label(kite):
    kite.configure(True, True, "Normal")
    kite.begin(State.WORKING, stoppable=True)
    run(kite)
    kite.visit(QPoint(900, 300), "Type the quarterly totals in column C, then press Save")
    run(kite, kite.flight.seconds + 0.5)
    finish(kite, "Done")  # Done keeps the label while its drawings stay
    assert kite.bubble.isVisible()
    kite.begin(State.THINKING, stoppable=True)  # Panel.start clears the drawings, then begins
    assert not kite.bubble.isVisible()
    run(kite, 5)
    assert kite.tip == QPointF(kite.pointer[0] + REST) and not kite.bubble.isVisible()
    assert kite.timer.interval() >= 1000 - 16  # asleep but for the pill's count of the seconds Thinking


def test_with_follow_off_the_kite_leaves_with_the_done_pill_even_in_flight(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=False)
    run(kite)
    kite.fly(QPoint(1900, 1050))  # 1.4 s there and 1.6 s on it: Done clears 1 s into the flight home
    finish(kite, "Done")
    run(kite, HOLD_AFTER)
    assert not kite.kite.isVisible() and not kite.timer.isActive()


def test_a_mouse_report_that_leaves_the_pointer_still_wakes_nothing(kite, monkeypatch):
    from companion import WM_INPUT

    kite.configure(True, True, "Normal")
    run(kite)
    ticks, tick = [], kite.tick
    monkeypatch.setattr(kite, "tick", lambda: ticks.append(kite.time.t) or tick())
    hwnd = ctypes.c_void_p(int(kite.kite.winId()))
    for _ in range(3):  # a mouse held at a screen edge, or by a game, still reports
        ctypes.windll.user32.PostMessageW(hwnd, WM_INPUT, 0, 0)
    QApplication.processEvents()
    assert ticks == [] and not kite.timer.isActive()
    kite.pointer[0] = QPoint(300, 200)
    ctypes.windll.user32.PostMessageW(hwnd, WM_INPUT, 0, 0)
    QApplication.processEvents()
    assert len(ticks) == 1 and kite.timer.isActive()


def test_with_less_motion_the_kite_jumps_and_the_label_shows_whole(kite, full_motion):
    full_motion[0] = True
    kite.configure(True, True, "Normal")
    kite.tick()
    kite.pointer[0] = QPoint(100, 100)
    kite.tick()
    assert kite.tip == QPointF(QPoint(100, 100) + REST)  # no spring
    kite.visit(QPoint(700, 500), "Open the menu")
    assert kite.tip == QPointF(700, 500) and kite.flight is None  # no flight
    assert kite.bubble.full[: kite.bubble.chars] == "Open the menu" and kite.bubble.grow == 1


def test_the_pill_offers_stop_except_in_drive_and_holds_the_result(kite, monkeypatch):
    monkeypatch.setattr("companion.injected", lambda: False)
    kite.configure(True, False, "Normal")
    kite.begin(State.THINKING, stoppable=True)
    kite.set_label("Working")
    assert kite.pill.isVisible() and kite.pill.text.text() == "Working" and kite.pill.stop.isVisibleTo(kite.pill)
    QTest.mouseClick(kite.pill.stop, Qt.LeftButton)
    assert kite.stops == [True]
    kite.begin(State.THINKING, stoppable=False)  # Drive: the agent's pointer could land on the pill
    assert not kite.pill.stop.isVisibleTo(kite.pill)
    kite.end("Done")
    assert kite.pill.text.text() == "Done" and not kite.pill.stop.isVisibleTo(kite.pill)
    kite.time.t += HOLD_AFTER + 0.1
    kite.tick()
    assert kite.state == State.IDLE and not kite.kite.isVisible()
    kite.end("Stopped")
    assert kite.state == State.IDLE


def test_a_long_pill_near_the_right_edge_stays_on_screen(kite):
    edge = QApplication.primaryScreen().geometry().right()
    kite.pointer[0] = QPoint(edge - 40, 300)
    kite.configure(True, False, "Normal")
    kite.begin(State.THINKING, stoppable=True)
    kite.set_state(State.WORKING, "Clicking Save and close the quarterly report")
    settle(kite)
    assert kite.pill.isVisible() and kite.pill.geometry().right() <= edge
    assert kite.pill.geometry().right() < kite.tip.x()  # beside the kite, not over it


def test_region_point_keeps_the_last_physical_pixel_on_its_screen(monkeypatch):
    from companion import region_point

    right = SimpleNamespace(geometry=lambda: QRect(0, 0, 960, 540), devicePixelRatio=lambda: 2)
    left = SimpleNamespace(geometry=lambda: QRect(-1920, 0, 960, 540), devicePixelRatio=lambda: 2)
    monkeypatch.setattr("companion.QApplication", SimpleNamespace(screens=lambda: [right, left]))

    def at(x, y):
        return region_point((-1920, 0, 3840, 1080, 3840, 1080), dict(x=x + 1920, y=y))

    assert at(1918, 100) == at(1919, 100) == QPoint(959, 50)
    assert at(100, 1079) == QPoint(50, 539)
    assert at(-1, 100) == QPoint(-961, 50)
    assert at(0, 100) == QPoint(0, 50)
    assert at(1920, 100) is None and at(100, 1080) is None


# Qt's desktop with a 100% screen (its taskbar at the bottom) and a 150% one to its right, whose tops line up. Qt's
# logical points leave a gap under the smaller one.
SCREENS = [
    SimpleNamespace(geometry=lambda: QRect(0, 0, 1920, 1080), availableGeometry=lambda: QRect(0, 0, 1920, 1040)),
    SimpleNamespace(geometry=lambda: QRect(1920, 0, 1280, 720), availableGeometry=lambda: QRect(1920, 0, 1280, 680)),
]


@pytest.mark.parametrize(
    ("at", "screen"),
    [
        (QPoint(400, 1075), 0),
        (QPoint(1915, 1075), 0),
        (QPoint(1925, 715), 1),
        (QPoint(3195, 715), 1),
        (QPoint(2500, 740), 1),  # in the gap: the nearest screen
    ],
)
def test_the_whole_pill_stays_on_the_kites_screen(kite, monkeypatch, at, screen):
    on = lambda point: next((s for s in SCREENS if s.geometry().contains(point)), None)  # noqa: E731
    monkeypatch.setattr("companion.QApplication", SimpleNamespace(screens=lambda: SCREENS, screenAt=on))
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=False)
    kite.tip = QPointF(at)
    kite.label, kite.said_at = "Open the menu", kite.time.t
    kite.bubble.say("Open the menu")
    kite.set_label("Paused", paused=True)
    pill = kite.pill
    assert pill.resume.isVisibleTo(pill) and pill.stop.isVisibleTo(pill)
    assert SCREENS[screen].availableGeometry().contains(pill.geometry())
    assert not pill.geometry().intersects(QRect(at, QSize(28, 28)))  # beside the kite, not over it
    settle(kite, 1)
    assert kite.bubble.isVisible()
    box = kite.bubble.geometry().adjusted(*[kite.bubble.GLOW] * 2, *[-kite.bubble.GLOW] * 2)
    assert not box.intersects(pill.geometry())  # nor its label


def test_words_with_no_button_after_them_keep_clear_of_the_pills_round_end(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=False)
    kite.set_state(State.WORKING, "Clicking Save and close")
    assert kite.pill.width() - kite.pill.text.geometry().right() > 10
    kite.begin(State.WORKING, stoppable=True)
    assert kite.pill.width() - kite.pill.stop.geometry().right() <= 5  # a button fits the end itself


def test_stop_ignores_a_press_the_worker_posted(kite, monkeypatch):
    monkeypatch.setattr("companion.injected", lambda: True)
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=True)
    QTest.mouseClick(kite.pill.stop, Qt.LeftButton)
    assert kite.stops == []
    kite.set_label("Paused", paused=True)
    QTest.mouseClick(kite.pill.resume, Qt.LeftButton)
    assert kite.resumes == [] and kite.stops == []


def test_a_task_the_user_took_over_turns_the_kite_amber_and_offers_resume_and_stop_even_in_drive(kite, monkeypatch):
    monkeypatch.setattr("companion.injected", lambda: False)
    kite.configure(True, False, "Normal")
    kite.begin(State.THINKING, stoppable=False)  # Drive: no Stop while the agent's pointer moves
    kite.set_label("Working")
    pill = kite.pill
    assert not pill.stop.isVisibleTo(pill) and not pill.resume.isVisibleTo(pill) and not kite.kite.paused
    kite.set_label("Paused", paused=True)
    assert kite.state == State.TAKEN_OVER and pill.text.text() == "Paused: you have control"
    assert pill.resume.isVisibleTo(pill) and pill.stop.isVisibleTo(pill)
    assert kite.kite.paused and State.TAKEN_OVER.dot == State.PAUSED.dot != State.WORKING.dot
    assert kite.kite.amber.toImage() != kite.kite.picture.toImage()  # the kite itself is drawn amber
    QTest.mouseClick(pill.resume, Qt.LeftButton)
    assert kite.resumes == [True]
    QTest.mouseClick(pill.stop, Qt.LeftButton)
    assert kite.stops == [True]
    kite.set_label("Resuming")
    assert pill.text.text() == "Resuming" and not kite.kite.paused
    assert not pill.resume.isVisibleTo(pill) and not pill.stop.isVisibleTo(pill)  # Drive again
    kite.set_label("Paused")  # what a stop says: nothing to resume
    assert kite.state == State.PAUSED and not pill.resume.isVisibleTo(pill) and not kite.kite.paused


@pytest.fixture
def ink(app):
    from ink import Ink

    cleared = []
    ink = Ink(lambda: cleared.append(True))
    ink.resize(480, 300)
    ink.cleared_calls = cleared
    yield ink
    ink.clear()


def test_ink_shown_before_its_first_drawing_paints_nothing(ink, paint_errors):
    # It used to raise, and freeing that exception later crashed the process. Now a raise would be logged.
    ink.show()
    assert ink.grab().toImage().pixelColor(10, 10).alpha() == 0 and paint_errors == []


BROKEN_PAINT = """
import gc, logging, sys
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv[:1])
import companion, ink

logged, raised = [], []
handler = logging.Handler()
handler.emit = lambda record: logged.append(record.getMessage().split()[1])
logging.getLogger("kitewake").addHandler(handler)
kite, bubble, pill, drawings = companion.Kite(), companion.Bubble(), companion.Pill(print, print), ink.Ink()
kite.trail = bubble.full = pill.rect = drawings.paint = None  # each window's paint code fails
drawings.draw((0, 0, 200, 200, 200, 200), "box", dict(x=10, y=10, w=40, h=40, keep=True))
for w in (kite, bubble, pill, drawings):
    try:
        w.show()
        w.grab()
        app.processEvents()
    except Exception as e:
        raised.append(type(w).__name__)
    w.hide()
    w.deleteLater()
del kite, bubble, pill, drawings, w
app.sendPostedEvents(None, QEvent.DeferredDelete)
gc.collect()  # where an escaped paint error crashed the process
print(*sorted(set(logged)))  # the windows whose failure was logged
print(*raised)  # and those whose failure escaped into Qt
"""


def test_a_window_whose_paint_fails_logs_it_and_never_raises_into_qt():
    # In a process of its own, since an error that escapes a paintEvent can crash the one it happens in.
    import os
    import subprocess

    done = subprocess.run(
        [sys.executable, "-c", BROKEN_PAINT],
        cwd=os.path.dirname(__file__),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.splitlines() == ["Bubble Ink Kite Pill", ""], done.stdout + done.stderr[-2000:]


REPEATED_PAINT_ERROR = """
import logging, sys
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv[:1])
import ink

logged = []
handler = logging.Handler()
handler.emit = lambda record: logged.append(record.getMessage())
logging.getLogger("kitewake").addHandler(handler)


def broken(*args):
    raise ValueError("text a model wrote")


drawings = ink.Ink()
drawings.paint = broken
drawings.draw((0, 0, 200, 200, 200, 200), "box", dict(x=10, y=10, w=40, h=40, keep=True))
for _ in range(5):
    drawings.grab()
print(len(logged))
print(logged[0])
"""


def test_a_paint_that_keeps_failing_logs_once_and_never_its_message():
    import os
    import subprocess

    done = subprocess.run(
        [sys.executable, "-c", REPEATED_PAINT_ERROR],
        cwd=os.path.dirname(__file__),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    count, line = done.stdout.splitlines()
    assert count == "1" and line.startswith("Painting Ink failed: ValueError at ") and "model wrote" not in line


def test_a_drawing_that_cannot_be_painted_is_not_painted_again_until_one_ends(ink, monkeypatch, paint_errors):
    clock, painted = Clock(), []
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))

    def broken(*args):
        painted.append(clock.t)
        raise ValueError

    monkeypatch.setattr(ink, "paint", broken)
    ink.draw(REGION, "box", dict(x=20, y=20, w=40, h=40), ttl=5)
    ink.grab()
    assert painted and 4990 <= ink.clock.interval() <= 5010  # until it ends, not 30 times a second
    clock.t += 5.1
    ink.tick()
    assert not ink.marks and not ink.isVisible() and not ink.clock.isActive()
    ink.draw(REGION, "box", dict(x=20, y=20, w=40, h=40, keep=True))
    ink.grab()
    assert not ink.clock.isActive()  # one that stays never wakes it
    assert len(paint_errors) == 1
    paint_errors.clear()  # the failure this test caused


@pytest.mark.parametrize("operation", ["expire", "replace", "erase", "erase_id"])
def test_removed_drawings_leave_no_card_bounds(ink, monkeypatch, operation):
    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    ink.draw(REGION, "label", dict(x=20, y=20, text="First", keep=True))
    ink.draw(REGION, "label", dict(x=270, y=170, text="Last", id="temp"), ttl=1)
    ink.resize(480, 300)
    clock.t += 0.3
    ink.grab()
    first, old = ink.marks  # keep the old object alive so its id cannot be reused
    survivor = ink.boxes[id(first)]
    centre = ink.boxes[id(old)].center()
    assert ink.mark_at(centre) is old

    if operation == "expire":
        clock.t += 1
        ink.tick()
    elif operation == "replace":
        ink.draw(REGION, "label", dict(x=30, y=205, text="New", id="temp", keep=True))
    elif operation == "erase":
        ink.draw(REGION, "erase", dict(x=260, y=160, w=30, h=30))
    else:
        ink.draw(REGION, "erase", dict(id="temp"))

    assert ink.boxes == {id(first): survivor}  # the next paint will add any new card
    ink.grab()
    assert set(ink.boxes) == {id(mark) for mark in ink.marks}
    assert ink.mark_at(centre) is None and ink.mark_at(survivor.center()) is first
    assert not ink.clock.isActive()


def test_stationary_ink_waits_for_the_earliest_fade(ink, monkeypatch):
    from ink import FADE, INTRO

    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    ink.draw(REGION, "label", dict(x=20, y=20, text="First"))  # fades from 105.6
    ink.grab()
    assert ink.clock.interval() == 16  # appearing
    clock.t += INTRO
    ink.tick()
    first = ink.grab().toImage()
    assert ink.clock.isActive() and 5370 <= ink.clock.interval() <= 5390

    clock.t += 1
    ink.draw(REGION, "box", dict(x=240, y=150, w=60, h=40), ttl=1)  # fades from 101.82
    clock.t += INTRO
    ink.tick()
    both = ink.grab().toImage()
    assert both != first and 370 <= ink.clock.interval() <= 390
    clock.t += 0.5
    ink.tick()
    assert ink.grab().toImage() != both and ink.clock.interval() == 16  # fading
    clock.t += FADE
    ink.tick()
    assert ink.grab().toImage() == first and 3250 <= ink.clock.interval() <= 3270

    ink.draw(REGION, "stroke", dict(pts=[[0, 200], [200, 200]], speed=200, keep=True))
    ink.grab()
    assert ink.clock.interval() == 33  # a stroke draws on at its own pace
    clock.t += 1.1
    ink.tick()
    ink.grab()
    assert 2150 <= ink.clock.interval() <= 2170
    ink.clear()
    assert not ink.clock.isActive() and not ink.isVisible()


def test_idle_ink_wakes_for_fades_and_strokes(ink, monkeypatch):
    from ink import INTRO

    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    ink.draw(REGION, "label", dict(x=10, y=10, text="Keep", keep=True))
    ink.grab()
    clock.t += INTRO
    ink.tick()
    still = ink.grab().toImage()
    assert not ink.clock.isActive()

    ink.draw(REGION, "box", dict(x=200, y=100, w=50, h=50), ttl=1)
    clock.t += INTRO
    ink.tick()
    full = ink.grab().toImage()
    assert ink.clock.isActive()
    clock.t += 0.55
    ink.tick()
    fading = ink.grab().toImage()
    assert full != fading and fading != still and ink.clock.isActive()
    clock.t += 0.25
    ink.tick()
    assert ink.grab().toImage() == still and not ink.clock.isActive()

    ink.draw(REGION, "stroke", dict(pts=[[50, 220], [250, 220]], speed=100, keep=True))
    clock.t += 1
    partial = ink.grab().toImage()
    assert partial != still and ink.clock.isActive()
    clock.t += 1
    assert ink.grab().toImage() != partial and not ink.clock.isActive()


@pytest.mark.parametrize(
    "shape, params",
    [
        ("box", dict(x=200, y=100, w=80, h=50)),
        ("highlight", dict(x=200, y=100, w=80, h=50)),
        ("circle", dict(x=240, y=150, r=40)),
        ("arrow", dict(x1=100, y1=250, x2=300, y2=150)),
        ("step", dict(n=2, x=240, y=150)),
        ("card", dict(x=150, y=120, text="Save here")),
    ],
)
def test_a_drawing_appears_in_a_fifth_of_a_second_then_sleeps(ink, monkeypatch, full_motion, shape, params):
    from ink import FADE, INTRO, Ink

    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    assert ink.draw(REGION, shape, dict(params))
    frames = []
    for t in (0.0, 0.07, 0.14):
        clock.t = 100 + t
        ink.tick()
        frames.append(ink.grab().toImage())
        assert ink.clock.interval() == 16
    clock.t = 100 + INTRO
    ink.tick()
    frames.append(ink.grab().toImage())
    assert all(a != b for a, b in zip(frames, frames[1:]))  # each frame shows a little more
    if shape == "highlight":  # its fill comes up once, never darker than where it settles
        inside = [frame.pixelColor(240, 125).alpha() for frame in frames]
        assert inside == sorted(inside) and inside[-1] > 0
    assert ink.clock.isActive() and ink.clock.interval() == round((6 - FADE - INTRO) * 1000)  # then it sleeps
    full_motion[0] = True  # with less motion the same drawing shows whole at once
    still = Ink()
    still.resize(480, 300)
    try:
        still.draw(REGION, shape, dict(params))
        assert still.grab().toImage() == frames[-1]
    finally:
        still.clear()


def test_a_drawing_fades_out_eased(ink, monkeypatch):
    from ink import FADE, INTRO

    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    ink.draw(REGION, "box", dict(x=200, y=100, w=80, h=50), ttl=2)

    def alpha():
        ink.tick()
        return ink.grab().toImage().pixelColor(200, 125).alphaF()  # on the box's left side, one frame pixel a dot

    clock.t += INTRO
    full = alpha()
    clock.t = 102 - FADE * 0.75  # a quarter of the way into the fade
    early = alpha() / full
    clock.t = 102 - FADE * 0.25  # three quarters of the way
    late = alpha() / full
    assert early > 0.8 and late < 0.2  # a straight fade would show 0.75 and 0.25


def test_a_redrawn_drawing_does_not_appear_again(ink, monkeypatch):
    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    ink.draw(REGION, "card", dict(x=100, y=100, text="One", id="answer", keep=True))
    clock.t += 1
    ink.tick()
    ink.grab()
    ink.draw(REGION, "card", dict(x=100, y=100, text="Two", id="answer", keep=True))
    ink.grab()
    assert not ink.clock.isActive()


@pytest.mark.parametrize("order", [(100, 120), (120, 100)])
@pytest.mark.parametrize(
    "x, y, target", [(220, 116, 100), (220, 122, 120), (220, 110, 100), (220, 128, 120), (211, 119, None)]
)
def test_box_click_prefers_an_outline_over_padding(ink, monkeypatch, order, x, y, target):
    monkeypatch.setattr("ink.injected", lambda: False)
    for top in order:
        assert ink.draw(REGION, "box", dict(x=220, y=top, w=40, h=18, keep=True))
    ink.resize(480, 300)
    ink.grab()
    QTest.mouseClick(ink, Qt.LeftButton, pos=QPoint(x, y))
    removed = target if target is not None else order[-1]
    assert [m[1]["y"] for m in ink.marks] == [top for top in order if top != removed]


def test_a_click_dismisses_one_drawing_and_the_last_clears_them(ink, monkeypatch):
    monkeypatch.setattr("ink.injected", lambda: False)
    assert ink.draw(REGION, "circle", dict(x=100, y=100, r=20, keep=True))
    assert ink.draw(REGION, "box", dict(x=300, y=150, w=60, h=40, keep=True))
    ink.resize(480, 300)
    assert ink.escape.hook  # one Esc is watched only while drawings show
    QTest.mouseClick(ink, Qt.LeftButton, pos=QPoint(10, 10))  # on no drawing
    assert len(ink.marks) == 2
    QTest.mouseClick(ink, Qt.LeftButton, pos=QPoint(100, 81))
    assert [m[0] for m in ink.marks] == ["box"] and ink.cleared_calls == []
    QTest.mouseClick(ink, Qt.LeftButton, pos=QPoint(330, 170))
    assert ink.marks == [] and ink.cleared_calls == [True]
    assert not ink.isVisible() and ink.escape.hook is None


@pytest.mark.parametrize("y, height, placement", [(278, 18, "above"), (128, 18, "below"), (12, 280, "bounded")])
def test_card_keeps_its_target_visible_when_space_allows(ink, monkeypatch, full_motion, y, height, placement):
    full_motion[0] = True  # the pixels checked are the settled card's
    monkeypatch.setattr("ink.injected", lambda: False)
    assert ink.draw(REGION, "box", dict(x=220, y=y, w=40, h=height, label="Continue", keep=True))
    ink.resize(480, 300)
    image = ink.grab().toImage()
    box = ink.boxes[id(ink.marks[0])]
    if placement == "above":
        assert box.bottom() == y - 9
    elif placement == "below":
        assert box.top() == y + height + 9
    else:
        assert box.top() >= 0 and box.bottom() == 300
    if placement != "bounded":
        scale = image.devicePixelRatio()
        for x in (240, 330):
            assert image.pixelColor(round(x * scale), round((y + height / 2) * scale)).alpha() == 0
    QTest.mouseClick(ink, Qt.LeftButton, pos=box.center().toPoint())
    assert not ink.isVisible() and ink.cleared_calls == [True]


def test_the_workers_own_click_dismisses_nothing(ink, monkeypatch):
    monkeypatch.setattr("ink.injected", lambda: True)
    ink.draw(REGION, "circle", dict(x=100, y=100, r=20, keep=True))
    ink.resize(480, 300)
    QTest.mouseClick(ink, Qt.LeftButton, pos=QPoint(100, 81))
    assert len(ink.marks) == 1


def test_drawings_let_clicks_through_while_drive_runs(ink):
    ink.draw(REGION, "circle", dict(x=100, y=100, r=20, keep=True))
    ink.set_clickable(False)
    assert ink.testAttribute(Qt.WA_TransparentForMouseEvents) and ink.isVisible()
    ink.set_clickable(True)
    assert not ink.testAttribute(Qt.WA_TransparentForMouseEvents)


def test_one_user_esc_clears_and_the_workers_esc_does_not():
    from ink import EVENT_TAG, KBDLLHOOKSTRUCT, WM_KEYDOWN, WM_SYSKEYDOWN, user_escape

    def key(vk, extra=0):
        return KBDLLHOOKSTRUCT(vkCode=vk, dwExtraInfo=extra)

    assert user_escape(WM_KEYDOWN, key(0x1B)) and user_escape(WM_SYSKEYDOWN, key(0x1B))
    assert not user_escape(WM_KEYDOWN, key(0x1B, EVENT_TAG))
    assert not user_escape(WM_KEYDOWN, key(0x41))
    assert not user_escape(0x101, key(0x1B))  # the key going up


def test_an_esc_clears_the_drawings_and_tells_the_brain(app, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    events = []
    session = SimpleNamespace(draw_event=lambda e: events.append(e))
    panel.job = SimpleNamespace(engine=SimpleNamespace(session=session), post=lambda fn, *a: fn(*a))
    try:
        panel.ink.draw(REGION, "circle", dict(x=100, y=100, r=20, keep=True))
        panel.clear_ink.show()
        panel.ink.escape.pressed()  # what the hook calls for the user's Esc
        assert panel.ink.marks == [] and not panel.clear_ink.isVisibleTo(panel)
        assert events == [{"kind": "cleared", "by": "user"}]
    finally:
        panel.job = None
        panel.deleteLater()


def test_the_model_sees_drawings_or_kitewake_only_when_allowed(app, tmp_path, monkeypatch):
    from main import Panel
    from PySide6.QtCore import QEvent

    app.sendPostedEvents(None, QEvent.DeferredDelete)  # earlier panels' app-wide filters cloak by their own prefs
    affinity = {}
    monkeypatch.setattr(
        ctypes.windll.user32, "SetWindowDisplayAffinity", lambda hwnd, a: affinity.__setitem__(hwnd.value, a) or 1
    )
    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    c = panel.companion
    windows = {"ink": panel.ink, "kite": c.kite, "bubble": c.bubble, "pill": c.pill, "panel": panel}
    try:

        def seen():
            for w in windows.values():
                w.show()
            return {name: affinity[int(w.winId())] == 0 for name, w in windows.items()}

        assert seen() == dict(ink=False, kite=False, bubble=False, pill=False, panel=False)
        panel.prefs["ink_seen"] = True
        panel.load()
        assert seen() == dict(ink=True, kite=False, bubble=False, pill=False, panel=False)
        panel.prefs["self_seen"] = True
        panel.prefs["ink_seen"] = False
        panel.load()
        assert affinity[int(panel.winId())] == 0  # a window already open changes at once
        assert seen() == dict(ink=False, kite=True, bubble=True, pill=True, panel=True)
    finally:
        for w in windows.values():
            w.hide()
        panel.deleteLater()


def test_a_task_drives_the_pill_from_start_to_done(app, tmp_path):
    from engine import Request
    from job import Job
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    c = panel.companion
    c.configure(True, False, "Normal")  # tests keep it off unless they ask
    job = Job(Request("scroll down", "anthropic:claude-sonnet-4-6", "drive"))
    job.run = lambda: None
    try:
        panel.prefs["drive"] = True
        panel.start(job, "Permission")
        assert c.state == State.STARTING and not c.pill.stop.isVisibleTo(c.pill)  # Drive: Esc twice
        assert panel.ink.testAttribute(Qt.WA_TransparentForMouseEvents)
        panel.event_received("computer.label.updated", {"label": "Working"})
        assert c.pill.text.text() == "Working"
        job.result = "Done"
        job.wait()
        panel.complete()
        assert c.state == State.DONE and not panel.ink.testAttribute(Qt.WA_TransparentForMouseEvents)
    finally:
        c.configure(False, False, "Normal")
        panel.deleteLater()


def test_a_paused_pill_stays_put_so_resume_can_be_clicked(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.THINKING, stoppable=False)
    settle(kite)
    kite.set_label("Paused", paused=True)
    settle(kite)
    button = kite.pill.resume
    target = button.mapToGlobal(button.rect().center())
    kite.pointer[0] = target  # the user heads for Resume: the pill must not run ahead of the pointer
    settle(kite)
    assert button.rect().contains(button.mapFromGlobal(target))
    kite.set_label("Resuming")
    settle(kite)
    assert (kite.tip - QPointF(target + REST)).manhattanLength() < 1  # it follows the pointer again


def test_a_paused_kite_starts_no_flight_until_resume(kite):
    kite.configure(True, True, "Normal")
    kite.begin(State.WORKING, stoppable=False)
    run(kite)
    kite.visit(QPoint(800, 300))
    kite.visit(QPoint(200, 500), "Then here")
    run(kite, kite.flight.seconds)  # on the first drawing, the next one waiting
    kite.set_label("Paused", paused=True)
    at = QPointF(kite.tip)
    kite.pointer[0] = QPoint(100, 100)
    run(kite)
    assert kite.tip == at and kite.flight is None  # no next drawing, no flight home, no following
    assert not kite.timer.isActive() and not kite.watching  # and no frames while the user has control
    kite.set_label("Resuming")
    assert kite.flight is not None and kite.flight.end == QPointF(200, 500)  # then the tour goes on


@pytest.mark.parametrize("label", ["", "Open the menu"])
def test_a_takeover_stops_a_flying_kite_at_once_so_resume_never_moves(kite, label):
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=False)
    settle(kite)
    kite.visit(QPoint(900, 400), label)
    settle(kite, kite.flight.seconds / 2)
    kite.set_label("Paused", paused=True)
    resume = kite.pill.resume.mapToGlobal(QPoint(0, 0))
    assert kite.flight is None and (kite.kite.angle, kite.kite.scale, kite.trail) == (0, 1, [])
    run(kite, 5)
    assert kite.pill.resume.mapToGlobal(QPoint(0, 0)) == resume and not kite.timer.isActive()
    kite.set_label("Resuming")
    assert kite.flight.home != bool(label)  # home, or on to the Guide place it was on its way to
    settle(kite, 3)
    assert kite.bubble.isVisible() == bool(label) and kite.label == label


def test_with_the_companion_off_a_pause_says_so_from_the_tray(task_panel):
    shown = []
    task_panel.companion.configure(False, False, "Normal")
    task_panel.tray.showMessage = lambda *args: shown.append(args)
    task_panel.testing = False
    try:
        task_panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
    finally:
        task_panel.testing = True
    assert len(shown) == 1 and shown[0][1].startswith("Paused: you have control")


def test_a_paused_task_offers_resume_on_the_panel_and_its_history_says_paused_and_resumed(app, tmp_path):
    from engine import Request
    from job import Job
    from main import PAUSED_NOTE, Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    c = panel.companion
    c.configure(True, False, "Normal")
    job = Job(Request("rename the file", "anthropic:claude-sonnet-4-6", "drive"))
    job.run = lambda: None
    posted = []
    job.post = lambda fn, *args: posted.append(fn)
    try:
        panel.prefs["drive"] = True
        panel.start(job, "Permission")
        panel.event_received("computer.label.updated", {"label": "Working", "paused": False})
        assert panel.resume.isHidden() and not panel.open_shortcut()  # Drive keeps the panel away
        panel.summon = lambda: None
        panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
        assert not panel.resume.isHidden() and panel.status.text() == "●  Paused"
        assert panel.activity[-1] == PAUSED_NOTE and c.state == State.TAKEN_OVER
        assert panel.open_shortcut()  # the user has control: the panel and its Resume can come forward
        panel.resume.click()
        assert posted == [job.engine.resume]
        panel.event_received("computer.label.updated", {"label": "Resuming", "paused": False})
        panel.event_received("computer.label.updated", {"label": "Thinking", "paused": False})
        assert panel.resume.isHidden() and panel.activity[-1] == "Resumed" and c.state == State.THINKING
        job.result = "Done"  # the task's own result after the resume
        job.wait()
        panel.complete()
        task = panel.history[0]
        assert task.result == "Done" and PAUSED_NOTE + "\nResumed" in task.log
        assert panel.status.text() == "●  Done" and panel.resume.isHidden()
    finally:
        c.configure(False, False, "Normal")
        panel.deleteLater()


def test_resume_from_the_panel_in_drive_puts_the_panel_away(app, tmp_path):
    from engine import Request
    from job import Job
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    job = Job(Request("rename the file", "anthropic:claude-sonnet-4-6", "drive"))
    job.run = lambda: None
    job.post = lambda fn, *args: None
    try:
        panel.prefs["drive"] = True
        panel.start(job, "Permission")
        panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
        panel.show()  # the user brought the panel forward to press Resume
        panel.resume.click()
        assert panel.isMinimized()  # the agent's clicks and keys must not land on it
    finally:
        panel.deleteLater()


def test_a_stop_says_paused_too_but_offers_no_resume(task_panel):
    task_panel.event_received("computer.label.updated", {"label": "Paused", "paused": False})
    assert task_panel.resume.isHidden() and task_panel.companion.state == State.PAUSED
    assert not task_panel.activity or task_panel.activity[-1] != "Resumed"


def test_the_companion_flies_to_the_planners_target(app, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    panel.prefs["model"] = "anthropic:claude-sonnet-4-6"
    panel.load()
    c = panel.companion
    c.configure(True, False, "Normal")
    flown = []
    c.fly = flown.append
    panel.job = SimpleNamespace(cancelled=threading.Event())
    try:
        screen = app.primaryScreen().geometry()
        region = (screen.x(), screen.y(), 1000, 500, 1000, 500)
        panel.event_received(
            "computer.commands",
            {
                "cmds": [{"cmd_id": "c_1", "line": "click 640 360", "target": {"x": 10, "y": 20}}],
                "desktop_region": region,
            },
        )
        ratio = app.primaryScreen().devicePixelRatio()
        assert flown == [QPoint(screen.x() + round(10 / ratio), screen.y() + round(20 / ratio))]
    finally:
        panel.job = None
        c.configure(False, False, "Normal")
        panel.deleteLater()


@pytest.fixture
def task_panel(app, tmp_path):
    """The panel while a task runs, with the companion shown."""
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    panel.companion.configure(True, False, "Normal")
    panel.job = SimpleNamespace(cancelled=threading.Event())
    yield panel
    panel.job = None
    panel.companion.configure(False, False, "Normal")
    panel.deleteLater()


def run_lines(panel, lines, fresh=False):
    """Send each line through the panel as the brain sends it and return what the pill says after each one.

    `fresh` blanks the pill before each line, so a line the pill ignores reads "" instead of the line before it."""
    said = []
    for i, line in enumerate(lines):
        if fresh:
            panel.companion.pill.text.setText("")
        cmd = dict(cmd_id=f"c_{i}", **line) if isinstance(line, dict) else dict(cmd_id=f"c_{i}", line=line)
        panel.event_received("computer.commands", {"cmds": [cmd], "desktop_region": None})
        said.append(panel.companion.pill.text.text())
    return said


def test_the_pill_says_what_each_step_of_a_running_task_does(task_panel):
    import asyncio
    import json
    from unittest.mock import AsyncMock

    from engine import Desktop, Request

    from freefall.elements import ElementStore, parse_table

    events, sent = [], []
    desktop = Desktop(Request("save the file"), lambda *event: events.append(event))
    desktop.writer = SimpleNamespace(write=sent.append, drain=AsyncMock())
    desktop.session = SimpleNamespace(elements=ElementStore())
    save = dict(n=12, role="AXButton", title="Save", x=10, y=10, w=40, h=20)
    # Its automation id and tooltip are not on screen, so the pill names neither.
    seven = dict(
        n=13, role="AXButton", id="num7Button", label="https://bank.example/r?token=abc", x=60, y=10, w=40, h=20
    )
    table = dict(table="t1", frame_seq=1, frame=[800, 600], elements=[save, seven])
    desktop.session.elements.put(parse_table(table))
    lines = [
        dict(line="press #12", element=dict(table="t1", n=12)),
        "press ctrl+l",
        'open "Brave"',
        "scroll 300 200 0 400",
        "click 5 5",
        dict(line="press #13", element=dict(table="t1", n=13)),
        dict(line="press #12", element=dict(table="t0", n=12)),  # a table since replaced: its #12 is unknown
        'say "Saved"',
        'point 10 10 "Click Save"',
    ]
    messages = [
        json.dumps(
            {"type": "computer.commands", "data": {"cmds": [line if isinstance(line, dict) else {"line": line}]}}
        )
        for line in lines
    ]

    async def dispatch():
        for message in messages:
            await desktop.send(message)

    asyncio.run(dispatch())
    assert sent == [(m + "\n").encode() for m in messages]  # the worker gets each line exactly as the brain wrote it
    task_panel.event_received("computer.label.updated", {"label": "Working"})
    said = run_lines(task_panel, [data["cmds"][0] for kind, data in events if kind == "computer.commands"])
    assert said == [
        "Clicking Save",
        "Pressing Ctrl+L",
        "Opening Brave",
        "Scrolling down",
        "Clicking",
        "Clicking",
        "Clicking",
        "Clicking",  # a spoken reply and a Guide pointer leave the pill as it is
        "Clicking",
    ]
    assert task_panel.companion.state == State.WORKING
    task_panel.event_received("computer.label.updated", {"label": "Thinking"})
    assert task_panel.companion.pill.text.text() == "Thinking"
    assert [row.line for row in task_panel.steps.values()][:2] == ["press #12", "press ctrl+l"]  # the log is as before


def test_a_dry_run_says_its_steps_are_only_planned(task_panel):
    said = run_lines(task_panel, [dict(line="press ctrl+l", mode="dry-run"), dict(line="press ctrl+l", mode="drive")])
    assert said == ["Dry run: Pressing Ctrl+L", "Pressing Ctrl+L"]


def test_the_pill_shows_a_link_by_its_site_alone_and_only_plain_names(task_panel):
    opened = {
        "mailto:alice@example.com?subject=Code&body=1234": "Opening an email draft",
        "example.com/reset?token=8f3k2": "Opening example.com",
        "https://bank.example.com/login?session=abc": "Opening bank.example.com",
        "Brave https://bank.example.com/x?y=1": "Opening bank.example.com in Brave",
        "brave https://x.com/r?token=abc": "Opening a link",  # Kitewake opens Brave only for "Brave " exactly
        "Brave  https://x.com/r?token=abc": "Opening a link",
        "https://\u0430pple.com/?t=1": "Opening xn--pple-43d.com",  # a Cyrillic "a" never reads as apple.com
        "Chrome https://x.com/r?token=abc": "Opening a link",
        "192.168.1.10/admin?pw=hunter2": "Opening a link",
        "x.com%2Freset%3Ftoken%3Dabc": "Opening a link",
        "x.com／reset？token＝abc": "Opening a link",
        "@SWITCH Notepad": "Switching to Notepad",
        "@switch https://x.com/r?token=abc": "Switching apps",
        "@switch alice@example.com": "Switching apps",
        "D:\\Projects": "Opening Projects",
        "C://x.com/reset?token=abc": "Opening a folder",
        "Notepad": "Opening Notepad",
    }
    assert run_lines(task_panel, [f'open "{text}"' for text in opened], fresh=True) == list(opened.values())


def test_typed_text_never_reaches_the_pill(task_panel):
    lines = [
        'type "hunter2"',
        "type hunter2",
        "write hunter2",
        'type: "hunter2"',
        dict(line='type #3 "hunter2"', element=dict(table="t1", n=3), name="Password"),
        "press 4",  # a PIN key by key
        "press a",
        "press shift+a",  # a capital or a symbol of a password
        "press shift+1",
        "press h+u+n+t+e+r+2",  # several characters at once
        "press 1+2+3+4",
        "press ctrl+a+b",
        "hold a",
        "hold 4",
    ]
    assert run_lines(task_panel, lines, fresh=True) == ["Typing"] * len(lines)


def test_a_shortcut_is_named_by_its_keys(task_panel):
    pressed = {
        "press ctrl+shift+t": "Pressing Ctrl+Shift+T",
        "press ctrl+1": "Pressing Ctrl+1",
        "press alt+f4": "Pressing Alt+F4",
        "press shift+tab": "Pressing Shift+Tab",
        "press enter": "Pressing Enter",
        "hold shift": "Holding Shift",
        "hold mouse": "Holding the mouse button",
    }
    assert run_lines(task_panel, list(pressed), fresh=True) == list(pressed.values())


def test_an_element_is_named_only_by_a_plain_name(task_panel):
    named = {
        "Save": "Clicking Save",
        "OK": "Clicking OK",
        "Inbox (3) - alice@example.com - Mail": "Clicking",
        "https://acme.example/reset?token=8f3k2": "Clicking",
        "D:\\Taxes\\ssn.pdf": "Clicking",
        "4": "Clicking",  # an on-screen keypad would spell a PIN click by click
        "10": "Clicking",
        "A": "Clicking",
    }
    lines = [dict(line="press #7", element=dict(table="t1", n=7), name=name) for name in named]
    assert run_lines(task_panel, lines, fresh=True) == list(named.values())
    focus = dict(line="focus #7", element=dict(table="t1", n=7), name="1234")
    assert run_lines(task_panel, [focus], fresh=True) == ["Selecting"]


def test_an_app_name_on_the_pill_is_one_short_line(task_panel):
    name = "Save and\nclose\x07 the\u202e report " + "x" * 80
    [said] = run_lines(task_panel, [dict(line="press #7", element=dict(table="t1", n=7), name=name)])
    assert said.startswith("Clicking Save and close the report")
    assert said.isprintable() and len(said) <= len("Clicking ") + 40


def test_a_card_wraps_between_words_and_splits_only_a_word_too_wide_for_it(ink, monkeypatch):
    from ink import INTRO

    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    font = QFont(ink.font())
    font.setPixelSize(16)
    # A card one and a half words wide, so each "Continue" needs a line of its own.
    width = round(1.5 * QFontMetricsF(font).horizontalAdvance("Continue")) + 26

    def card(text):
        assert ink.draw((0, 0, width, 300, width, 300), "card", dict(x=0, y=0, text=text, keep=True, id="card"))
        clock.t += INTRO
        return ink.grab().toImage(), ink.boxes[id(ink.marks[-1])]

    assert card("Continue Continue Continue") == card("Continue\nContinue\nContinue")
    image, box = card("Continue" * 6)
    assert box.height() > card("Continue")[1].height()
    last_line = round((box.bottom() - 18) * image.height() / 300)  # across the last line of text
    assert any(image.pixelColor(x, last_line).lightness() > 200 for x in range(image.width()))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("dismiss, remain", [("Continue", "Cancel"), ("Cancel", "Continue")])
def test_adjacent_cards_leave_both_targets_visible(ink, monkeypatch, full_motion, reverse, dismiss, remain):
    full_motion[0] = True  # the pixels checked are the settled cards'
    monkeypatch.setattr("ink.injected", lambda: False)
    targets = [(100, "Continue"), (120, "Cancel")]
    for y, label in reversed(targets) if reverse else targets:
        assert ink.draw(REGION, "box", dict(x=220, y=y, w=40, h=18, label=label, keep=True))
    ink.resize(480, 300)
    image = ink.grab().toImage()
    cards = {mark[1]["label"]: ink.boxes[id(mark)] for mark in ink.marks}
    assert not cards["Continue"].intersects(cards["Cancel"])
    scale = image.devicePixelRatio()
    for y, _ in targets:
        assert image.pixelColor(round(240 * scale), round((y + 9) * scale)).alpha() == 0
    QTest.mouseClick(ink, Qt.LeftButton, pos=cards[dismiss].center().toPoint())
    assert [mark[1]["label"] for mark in ink.marks] == [remain]
    ink.grab()
    remaining = ink.boxes[id(ink.marks[0])]
    if remain == "Continue":
        assert ink.mark_at(cards[remain].center()) is None
        assert remaining.top() == 127
    QTest.mouseClick(ink, Qt.LeftButton, pos=remaining.center().toPoint())
    assert not ink.isVisible() and ink.cleared_calls == [True]


def test_keep_lower_card_position_if_both_sides_are_blocked(ink):
    for y in (100, 120, 75):
        assert ink.draw(REGION, "box", dict(x=220, y=y, w=40, h=18, label=str(y), keep=True))
    ink.grab()
    assert ink.boxes[id(ink.marks[0])].top() == 127


def test_guide_circles_the_named_element_in_a_scaled_frame(app, task_panel, full_motion):
    import asyncio
    import json

    from engine import Desktop, Request

    from freefall import draw
    from freefall.commands import parse_line

    full_motion[0] = True  # inspect the settled outline
    desk = Desktop(Request("Show Continue", mode="guide", drawing=True), task_panel.event_received)
    replies = {}
    desk.session = SimpleNamespace(resolve=replies.__setitem__)
    task_panel.job = SimpleNamespace(cancelled=threading.Event(), engine=desk, post=lambda fn, *a: fn(*a))
    screen = app.primaryScreen().geometry()
    desk.region = (screen.x(), screen.y(), 480, 300, 240, 150)
    elements = {2: dict(x=30, y=25, w=60, h=26), 7: dict(x=130, y=80, w=60, h=26)}
    cmd = parse_line("circle #7", width=240, height=150, elements=elements)
    drawing = dict(shape=draw.base_verb(cmd.verb), params=cmd.args)
    message = dict(type="computer.commands", data=dict(cmds=[dict(cmd_id="c_1", line=cmd.raw, drawing=drawing)]))
    ink = task_panel.ink
    try:
        asyncio.run(desk.send(json.dumps(message)))
        assert replies["c_1"]["ok"] and ink.isVisible()
        image = ink.grab().toImage()
        # Physical overlay pixels at twice the frame resolution, independent of Qt's logical scale.
        assert abs(image.width() - 480) <= 1 and abs(image.height() - 300) <= 1
        for x, y in [(260, 186), (380, 186), (320, 160), (320, 212)]:
            assert image.pixelColor(x, y).alpha() > 128
        for x, y in [(320, 186), (60, 76), (180, 76)]:  # button centre and the other button's edges
            assert image.pixelColor(x, y).alpha() == 0
    finally:
        ink.clear()


def test_the_kite_visits_guide_drawings_and_points_with_their_labels(app, task_panel):
    task_panel.prefs["model"] = "anthropic:claude-sonnet-4-6"  # not the Demo, whose places are on its sample screen
    task_panel.load()
    c = task_panel.companion
    visits, flights = [], []
    c.visit = lambda point, label="": point is None or visits.append((point, label))  # None: nowhere to go
    c.fly = lambda point: point is None or flights.append(point)
    resolved = []
    session = SimpleNamespace(resolve=lambda cmd_id, reply: resolved.append(reply["ok"]), draw_event=lambda e: None)
    task_panel.job = SimpleNamespace(
        cancelled=threading.Event(),
        post=lambda fn, *a: fn(*a),
        engine=SimpleNamespace(req=SimpleNamespace(drawing=True), session=session),
    )
    screen = app.primaryScreen().geometry()
    ratio = app.primaryScreen().devicePixelRatio()
    region = (screen.x(), screen.y(), 1000, 500, 1000, 500)

    def at(x, y):
        return QPoint(screen.x() + round(x / ratio), screen.y() + round(y / ratio))

    try:
        for shape, params in [
            ("box", dict(x=100, y=100, w=40, h=20, keep=True)),
            ("arrow", dict(x1=10, y1=10, x2=300, y2=200, keep=True)),  # where it points, not where it starts
            ("stroke", dict(pts=[[10, 300], [90, 310], [200, 320]], keep=True)),
            ("erase", dict(id="nothing")),
            ("clear", {}),
        ]:
            if shape == "clear":
                c.visits.append((QPointF(1, 1), ""))  # a place still waiting its turn
            cmd = {"cmd_id": "c_1", "line": shape, "drawing": {"shape": shape, "params": params}}
            task_panel.event_received("desktop.draw", {"cmds": [cmd], "desktop_region": region})
        assert visits == [(at(120, 110), ""), (at(300, 200), ""), (at(200, 320), "")] and all(resolved)
        assert not c.visits  # cleared drawings are not toured
        c.visits.append((QPointF(1, 1), ""))
        task_panel.erase()  # the user's Esc
        assert not c.visits
        visits.clear()
        lines = [
            dict(line='point 640 360 "Click Save"', target=dict(x=640, y=360)),
            dict(line="point 20 30", target=dict(x=20, y=30)),
            dict(line="point #4", element=dict(table="t1", n=4), name="Save", target=dict(x=50, y=60)),
            dict(line="point #5", element=dict(table="t1", n=5), name="x.com/r?token=1", target=dict(x=50, y=60)),
            dict(line=f'point 10 10 "{"Open the menu " * 7}"', target=dict(x=10, y=10)),  # 98 characters
            dict(line='type "hunter2"'),
            dict(line="click 640 360", target=dict(x=640, y=360)),
        ]
        for i, line in enumerate(lines):
            task_panel.event_received(
                "computer.commands", {"cmds": [dict(cmd_id=f"c_{i}", **line)], "desktop_region": region}
            )
        assert (
            visits
            == [
                (at(640, 360), "Click Save"),
                (at(20, 30), ""),
                (at(50, 60), "Save"),  # a point at an element without a label names it, when the name is plain
                (at(50, 60), ""),
                (at(10, 10), ("Open the menu " * 6)[:79].rstrip() + "…"),  # at most 80 characters
            ]
        )
        assert flights == [at(640, 360)]  # typing has no place and no label; a click is an action
    finally:
        task_panel.job = None


def test_a_label_shows_markup_as_written(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.WORKING, stoppable=True)  # Guide points come only while a task runs
    kite.visit(QPoint(700, 300), "<b>Save</b>")
    until(kite, kite.flight.seconds + 1)
    assert kite.bubble.text.text() == "<b>Save</b>" and kite.bubble.text.textFormat() == Qt.PlainText
