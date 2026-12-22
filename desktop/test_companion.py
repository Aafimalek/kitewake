"""The companion and its pill, drawings a click or one Esc dismisses, and what of Kitewake the model may see."""

import ctypes
import sys
import threading
from types import SimpleNamespace

import pytest
from companion import HOLD_AFTER, REST, TRAIL, Companion, State, flight_point, flight_seconds
from PySide6.QtCore import QPoint, QPointF, Qt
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
def kite(app):
    """A companion with a fixed pointer and a clock the test moves."""
    pointer, clock, stops, resumes = [QPoint(400, 300)], Clock(), [], []
    c = Companion(lambda: stops.append(True), lambda: resumes.append(True), cursor=lambda: pointer[0], clock=clock)
    c.pointer, c.time, c.stops, c.resumes = pointer, clock, stops, resumes
    yield c
    c.configure(False, False, "Normal")


def settle(c, ticks=40):
    for _ in range(ticks):
        c.tick()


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


def test_a_flight_arcs_from_start_to_end_and_takes_longer_when_further():
    start, end = QPointF(0, 500), QPointF(800, 500)
    assert flight_point(start, end, 0) == start and flight_point(start, end, 1) == end
    assert flight_point(start, end, 0.5).y() < 500  # lifted into an arc on the way
    assert flight_seconds(10) == 0.55 and flight_seconds(5000) == 1.2
    assert flight_seconds(900, factor=1.6) < flight_seconds(900) < flight_seconds(900, factor=0.65)


def test_the_kite_follows_the_pointer_when_idle_and_hides_when_told_not_to(kite):
    kite.configure(True, True, "Normal")
    settle(kite)
    assert kite.kite.isVisible() and not kite.pill.isVisible()
    assert (kite.tip - QPointF(kite.pointer[0] + REST)).manhattanLength() < 1
    kite.pointer[0] = QPoint(100, 100)
    settle(kite)
    assert (kite.tip - QPointF(QPoint(100, 100) + REST)).manhattanLength() < 1
    kite.configure(True, False, "Normal")  # no task and no following: nothing on screen
    assert not kite.kite.isVisible() and not kite.timer.isActive()


def test_the_kite_flies_to_a_target_leaves_a_trail_then_returns(kite):
    kite.configure(True, False, "Normal")
    kite.begin(State.THINKING, stoppable=True)
    settle(kite)
    kite.fly(QPoint(50, 60))
    kite.time.t += 0.2
    kite.tick()
    assert 0 < len(kite.trail) <= TRAIL
    kite.time.t += 0.5  # a 0.55 s flight
    kite.tick()
    assert kite.tip == QPointF(50, 60) and kite.flight is None
    kite.time.t += 1  # it stays on the target a moment (1.6 s)
    settle(kite, 3)
    assert (kite.tip - QPointF(50, 60)).manhattanLength() < 1
    kite.time.t += 2
    settle(kite)
    assert (kite.tip - QPointF(kite.pointer[0] + REST)).manhattanLength() < 1 and not kite.trail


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


def test_stationary_ink_waits_for_the_earliest_fade(ink, monkeypatch):
    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    ink.draw(REGION, "label", dict(x=20, y=20, text="First"))
    first = ink.grab().toImage()
    assert ink.clock.isActive() and 5600 <= ink.clock.interval() <= 5700

    clock.t += 1
    ink.draw(REGION, "box", dict(x=240, y=150, w=60, h=40), ttl=1)
    both = ink.grab().toImage()
    assert both != first and 600 <= ink.clock.interval() <= 700
    clock.t += 0.8
    ink.tick()
    assert ink.grab().toImage() != both and ink.clock.interval() == 33
    clock.t += 0.3
    ink.tick()
    assert ink.grab().toImage() == first and 3500 <= ink.clock.interval() <= 3600

    ink.draw(REGION, "stroke", dict(pts=[[0, 200], [200, 200]], speed=200, keep=True))
    ink.grab()
    assert ink.clock.interval() == 33
    clock.t += 1.1
    ink.tick()
    ink.grab()
    assert 2400 <= ink.clock.interval() <= 2500
    ink.clear()
    assert not ink.clock.isActive() and not ink.isVisible()


def test_idle_ink_wakes_for_fades_and_strokes(ink, monkeypatch):
    clock = Clock()
    monkeypatch.setattr("ink.time", SimpleNamespace(monotonic=clock))
    ink.draw(REGION, "label", dict(x=10, y=10, text="Keep", keep=True))
    still = ink.grab().toImage()
    assert not ink.clock.isActive()

    ink.draw(REGION, "box", dict(x=200, y=100, w=50, h=50), ttl=1)
    full = ink.grab().toImage()
    assert ink.clock.isActive()
    clock.t += 0.85
    ink.tick()
    fading = ink.grab().toImage()
    assert full != fading and fading != still and ink.clock.isActive()
    clock.t += 0.2
    ink.tick()
    assert ink.grab().toImage() == still and not ink.clock.isActive()

    ink.draw(REGION, "stroke", dict(pts=[[50, 220], [250, 220]], speed=100, keep=True))
    clock.t += 1
    partial = ink.grab().toImage()
    assert partial != still and ink.clock.isActive()
    clock.t += 1
    assert ink.grab().toImage() != partial and not ink.clock.isActive()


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
def test_card_keeps_its_target_visible_when_space_allows(ink, monkeypatch, y, height, placement):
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
    windows = {"ink": panel.ink, "kite": panel.companion.kite, "pill": panel.companion.pill, "panel": panel}
    try:

        def seen():
            for w in windows.values():
                w.show()
            return {name: affinity[int(w.winId())] == 0 for name, w in windows.items()}

        assert seen() == dict(ink=False, kite=False, pill=False, panel=False)
        panel.prefs["ink_seen"] = True
        panel.load()
        assert seen() == dict(ink=True, kite=False, pill=False, panel=False)
        panel.prefs["self_seen"] = True
        panel.prefs["ink_seen"] = False
        panel.load()
        assert affinity[int(panel.winId())] == 0  # a window already open changes at once
        assert seen() == dict(ink=False, kite=True, pill=True, panel=True)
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
        assert c.state == State.THINKING and not c.pill.stop.isVisibleTo(c.pill)  # Drive: Esc twice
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


def test_a_card_wraps_between_words_and_splits_only_a_word_too_wide_for_it(ink):
    font = QFont(ink.font())
    font.setPixelSize(16)
    # A card one and a half words wide, so each "Continue" needs a line of its own.
    width = round(1.5 * QFontMetricsF(font).horizontalAdvance("Continue")) + 26

    def card(text):
        assert ink.draw((0, 0, width, 300, width, 300), "card", dict(x=0, y=0, text=text, keep=True, id="card"))
        return ink.grab().toImage(), ink.boxes[id(ink.marks[-1])]

    assert card("Continue Continue Continue") == card("Continue\nContinue\nContinue")
    image, box = card("Continue" * 6)
    assert box.height() > card("Continue")[1].height()
    last_line = round((box.bottom() - 18) * image.height() / 300)  # across the last line of text
    assert any(image.pixelColor(x, last_line).lightness() > 200 for x in range(image.width()))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("dismiss, remain", [("Continue", "Cancel"), ("Cancel", "Continue")])
def test_adjacent_cards_leave_both_targets_visible(ink, monkeypatch, reverse, dismiss, remain):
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
