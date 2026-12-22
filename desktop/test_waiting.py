"""While a task runs, the pill and the activity say what happens and how long it has taken, from the moment the user
lets go of the talk key or presses Enter.

No task thread runs here: Job.start does nothing, so each test plays the engine's events and asserts at once.
"""

import sys

import pytest
from companion import State
from job import Job
from PySide6.QtCore import QEvent, QObject, QPoint
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


class Hides(QObject):
    """Counts the times a window was hidden."""

    def __init__(self, window):
        super().__init__(window)
        self.count = 0
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        self.count += event.type() == QEvent.Hide
        return False


@pytest.fixture
def panel(app, monkeypatch, tmp_path):
    from main import Panel

    monkeypatch.setattr("companion.watch_pointer", lambda hwnd: True)
    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    panel.prefs["model"] = "ollama:test"
    panel.prefs["autorun"] = True
    panel.load()
    panel.companion.configure(True, False, "Normal")  # tests keep it off unless they ask
    monkeypatch.setattr(Job, "start", lambda job: None)
    yield panel
    panel.job = panel.listening = None
    panel.companion.configure(False, False, "Normal")
    panel.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


def pill(panel):
    return panel.companion.pill.text.text() if panel.companion.pill.isVisible() else ""


def label(panel, text, paused=False):
    panel.event_received("computer.label.updated", {"label": text, "paused": paused})


def test_letting_go_of_the_talk_key_says_transcribing_at_once(panel):
    panel.talk()
    assert pill(panel) == "Listening"
    panel.release()  # before the recording's thread hears of it
    assert pill(panel) == "Transcribing" and panel.status.text() == "●  Transcribing"


def test_a_recording_that_stops_by_itself_says_transcribing_too(panel):
    panel.talk()
    panel.event_received("status", "Transcribing")  # the microphone went quiet: no release
    assert pill(panel) == "Transcribing"


def test_a_spoken_request_goes_from_transcribing_to_its_task_with_nothing_in_between(panel):
    panel.talk()
    recording = panel.job
    panel.release()
    hides = Hides(panel.companion.pill)
    panel.event_received("transcript", "open notepad")
    assert pill(panel) == "Starting"  # the request runs next: no wait for the recording's thread to end
    recording.result = "Ready"
    panel.complete()
    task = panel.job
    assert task is not recording and task.engine.req.text == "open notepad"
    label(panel, "Listening")  # the brain, before it plans: the task is not listening
    assert pill(panel) == "Starting" and hides.count == 0
    label(panel, "Thinking")
    assert pill(panel) == "Thinking" and hides.count == 0


def test_a_typed_request_never_says_listening_while_it_starts(panel):
    panel.ask.setText("open notepad")
    panel.submit()
    assert pill(panel) == "Starting"
    label(panel, "Listening")
    assert pill(panel) == "Starting" and panel.status.text() == "●  Starting"


def test_a_spoken_request_that_cannot_run_leaves_no_pill(panel):
    panel.talk()
    recording = panel.job
    panel.release()
    panel.event_received("transcript", "open notepad")
    assert pill(panel) == "Starting"
    panel.prefs["drive"] = False
    panel.mode = "drive"  # Drive is off in Personalize: the request does not start
    recording.result = "Ready"
    panel.complete()
    assert panel.job is None and panel.companion.state == State.IDLE and not panel.companion.pill.isVisible()


def test_a_release_after_stop_does_not_say_transcribing(panel):
    panel.talk()
    panel.cancel()  # Stop, with the talk key still down
    panel.release()
    assert panel.status.text() == "Stopping" and pill(panel) != "Transcribing"


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def kite(app, monkeypatch):
    """A companion with a fixed pointer and a clock the test moves. Windows posts it mouse moves."""
    from companion import Companion

    monkeypatch.setattr("companion.watch_pointer", lambda hwnd: True)
    c = Companion(lambda: None, cursor=lambda: QPoint(400, 300), clock=Clock())
    c.configure(True, False, "Normal")
    yield c
    c.configure(False, False, "Normal")


def wake(c, seconds):
    """Let `seconds` pass, waking the companion each time its timer asks to, as the event loop does."""
    end = c.clock.t + seconds
    while c.timer.isActive() and (due := c.last + c.timer.interval() / 1000) <= end + 1e-9:
        c.clock.t = due  # the timer started at the last frame
        c.timer.timeout.emit()
    c.clock.t = end


def test_while_the_model_thinks_the_pill_counts_the_seconds_once_a_second(kite):
    kite.begin(State.THINKING, stoppable=True)
    wake(kite, 0.5)
    assert kite.pill.text.text() == "Thinking" and kite.timer.interval() >= 1000  # a quick answer shows no number
    wake(kite, 1.5)
    assert kite.pill.text.text() == "Thinking · 2 s"
    wake(kite, 1.0)
    assert kite.pill.text.text() == "Thinking · 3 s"
    assert kite.timer.interval() >= 1000 - 16  # resting, it wakes for the count alone
    assert kite.pill.text.accessibleName() == "Thinking"  # a screen reader is not read each second


def test_later_steps_name_their_number_and_count_from_their_own_start(kite):
    kite.begin(State.THINKING, stoppable=True)
    wake(kite, 5)
    kite.set_label("Working")
    assert kite.pill.text.text() == "Working"
    wake(kite, 1)
    kite.set_label("Thinking", step=3)
    assert kite.pill.text.text() == "Thinking · step 3"
    wake(kite, 2)
    assert kite.pill.text.text() == "Thinking · step 3 · 2 s"
    assert kite.pill.text.accessibleName() == "Thinking · step 3"


def test_the_count_stops_while_the_task_waits_for_the_user_or_has_ended(kite):
    kite.begin(State.THINKING, stoppable=True)
    wake(kite, 2)
    assert kite.pill.text.text() == "Thinking · 2 s"
    kite.set_label("Paused", paused=True)
    wake(kite, 5)
    assert kite.pill.text.text() == "Paused: you have control" and not kite.timer.isActive()
    kite.set_label("Waiting for you")
    wake(kite, 5)
    assert kite.pill.text.text() == "Waiting for you"
    kite.set_label("Thinking")
    kite.end("Done")
    wake(kite, 10)
    assert not kite.timer.isActive()  # Done cleared, and an idle kite keeps no timer


def test_the_wait_counts_from_when_the_brain_plans_not_from_the_permission_box(panel):
    from engine import ASKING

    panel.clock = panel.companion.clock = clock = Clock()
    panel.ask.setText("open notepad")
    panel.submit()
    assert pill(panel) == "Starting" and lines(panel) == ["open notepad"]
    panel.event_received("status", ASKING)  # the worker's "Allow this task?" box is open
    assert pill(panel) == "Waiting for you"
    clock.t += 12
    panel.update_elapsed()
    panel.companion.tick()
    assert pill(panel) == "Waiting for you" and lines(panel) == ["open notepad"]
    label(panel, "Listening")  # allowed: the brain has the task
    assert pill(panel) == "Starting"
    clock.t += 1
    label(panel, "Thinking")
    assert pill(panel) == "Thinking" and lines(panel)[-1] == "›  Thinking"
    clock.t += 2
    panel.update_elapsed()
    panel.companion.tick()
    assert pill(panel) == "Thinking · 2 s" and lines(panel)[-1] == "›  Thinking   ·   2 s"


def test_stop_stays_put_while_the_seconds_count_up(kite):
    kite.begin(State.THINKING, stoppable=True)
    kite.set_label("Thinking", step=2)
    stop = kite.pill.stop.mapToGlobal(QPoint(0, 0))
    seen = set()
    for _ in range(130):  # two minutes of one wait: 1, 2 and 3 digits
        wake(kite, 1)
        seen.add(kite.pill.text.text())
        assert kite.pill.stop.mapToGlobal(QPoint(0, 0)) == stop, kite.pill.text.text()
    assert "Thinking · step 2 · 111 s" in seen
    kite.set_label("Working")
    assert kite.pill.text.minimumWidth() == 0  # and no gap after any other words


def test_got_your_update_outlasts_the_next_turns_thinking(panel):
    panel.companion.clock = clock = Clock()
    panel.ask.setText("open notepad")
    panel.submit()
    label(panel, "Working")
    panel.event_received("steer", {"text": "use the other one", "paused": False})
    label(panel, "Thinking")  # the step it waited for ended a moment later
    assert pill(panel) == "Got your update"
    clock.t += 4
    panel.companion.tick()
    assert pill(panel) == "Thinking · 4 s"


@pytest.mark.parametrize("step", [1, 2])
def test_stop_stays_put_when_a_short_note_over_thinking_ends(kite, step):
    kite.begin(State.THINKING, stoppable=True)
    kite.set_label("Thinking", step=step)
    stop = kite.pill.stop.mapToGlobal(QPoint(0, 0))
    kite.notice("Got your update")
    assert kite.pill.text.text() == "Got your update" and kite.pill.stop.mapToGlobal(QPoint(0, 0)) == stop
    wake(kite, 5)
    assert kite.pill.text.text().endswith("5 s") and kite.pill.stop.mapToGlobal(QPoint(0, 0)) == stop


@pytest.mark.parametrize(
    ("says", "paused", "words"),
    [("Waiting for you", False, "Waiting for you"), ("Paused", True, "Paused: you have control")],
)
def test_an_update_leaves_the_pill_of_a_task_that_waits_for_the_user_alone(panel, says, paused, words):
    panel.ask.setText("open notepad")
    panel.submit()
    label(panel, says, paused)
    resume = panel.companion.pill.resume.mapToGlobal(QPoint(0, 0))
    panel.event_received("steer", {"text": "use the other one", "paused": paused})
    assert pill(panel) == words and panel.companion.pill.resume.mapToGlobal(QPoint(0, 0)) == resume
    assert panel.activity[-1].startswith("Your update: use the other one")


def test_the_pill_names_the_step_the_activity_will_show_next(panel):
    panel.ask.setText("open notepad")
    panel.submit()
    for i, line in enumerate(("click 4 6", "press ctrl+s")):
        panel.event_received("computer.commands", {"cmds": [dict(cmd_id=f"c_{i}", line=line)], "desktop_region": None})
    label(panel, "Thinking")
    assert pill(panel) == "Thinking · step 3"


def lines(panel):
    return panel.log.toPlainText().splitlines()


def test_the_activity_counts_the_models_wait_live_and_each_step_keeps_its_time(panel):
    clock = panel.clock = Clock()
    panel.ask.setText("open notepad")
    panel.submit()
    label(panel, "Thinking")
    assert lines(panel) == ["open notepad", "›  Thinking"]
    clock.t += 2.4
    panel.update_elapsed()  # the panel's own half-second timer while a task runs
    assert lines(panel)[-1] == "›  Thinking   ·   2 s"
    label(panel, "Working")
    panel.event_received("computer.commands", {"cmds": [dict(cmd_id="c_1", line="click 640 360")]})
    panel.event_received(
        "clock.report", dict(cmd_id="c_1", obs=60.0, net=400.0, inf=2000.0, disp=8.0, app=None, fb=None)
    )
    assert lines(panel) == ["open notepad", "›  click 640 360   ·   2.5 s"]  # the model's wait is in its time
    label(panel, "Thinking")
    assert lines(panel)[-1] == "›  Thinking"
    clock.t += 3.2
    panel.update_elapsed()
    assert lines(panel)[-1] == "›  Thinking   ·   3 s"
    task = panel.job
    task.result = "Done"
    panel.complete()
    assert lines(panel) == ["open notepad", "›  click 640 360   ·   2.5 s"]
    assert "Thinking" not in panel.history[0].log


def test_the_count_leaves_a_selection_in_the_activity_alone(panel):
    clock = panel.clock = Clock()
    panel.ask.setText("open notepad")
    panel.submit()
    label(panel, "Thinking")
    panel.log.selectAll()
    clock.t += 3
    panel.update_elapsed()
    assert panel.log.textCursor().hasSelection() and lines(panel)[-1] == "›  Thinking"
    panel.log.moveCursor(panel.log.textCursor().MoveOperation.End)
    panel.update_elapsed()
    assert lines(panel)[-1] == "›  Thinking   ·   3 s"


def test_stopping_with_a_selection_leaves_no_count_in_history(panel):
    clock = panel.clock = Clock()
    panel.ask.setText("open notepad")
    panel.submit()
    label(panel, "Thinking")
    clock.t += 5
    panel.update_elapsed()
    assert lines(panel)[-1] == "›  Thinking   ·   5 s"
    panel.log.selectAll()
    panel.cancel()
    panel.complete()
    assert lines(panel) == ["open notepad"] and panel.history[0].log == "open notepad"


def drive(panel, text="rename the file"):
    """Start a Drive task, as the user does with Drive enabled in Personalize."""
    panel.prefs["drive"] = True
    panel.group.buttons()[3].setChecked(True)
    panel.update_mode()
    panel.ask.setText(text)
    panel.submit()
    return panel.job


def act(panel, cmd_id, line):
    panel.event_received("computer.commands", {"cmds": [dict(cmd_id=cmd_id, line=line)], "desktop_region": None})


def test_the_first_time_drive_acts_the_pill_says_how_to_take_over_and_stop(panel):
    from main import TAKE_OVER

    c = panel.companion
    c.clock = clock = Clock()
    task = drive(panel)
    act(panel, "c_1", "click 640 360")
    assert pill(panel) == TAKE_OVER == "Move the mouse to take over, Esc twice to stop"
    assert c.pill.text.accessibleName() == TAKE_OVER
    clock.t += 2
    act(panel, "c_2", "press ctrl+s")
    assert pill(panel) == TAKE_OVER  # for a moment, whatever the steps say meanwhile
    clock.t += 2
    c.tick()
    assert pill(panel) == "Pressing Ctrl+S" and c.pill.text.accessibleName() == "Pressing Ctrl+S"
    task.result = "Done"
    panel.complete()
    drive(panel, "rename it again")
    act(panel, "c_3", "click 640 360")
    assert pill(panel) == "Clicking"  # once a session


def test_a_takeover_or_question_takes_the_pill_back_from_the_hint(panel):
    from main import TAKE_OVER

    drive(panel)
    act(panel, "c_1", "click 640 360")
    assert pill(panel) == TAKE_OVER
    panel.summon = lambda: None
    label(panel, "Paused", paused=True)
    assert pill(panel) == "Paused: you have control"
    label(panel, "Resuming")
    assert pill(panel) == "Resuming"


def test_only_drive_says_how_to_take_over(panel):
    panel.ask.setText("rename the file")
    panel.submit()  # Dry-run: nothing to take over
    act(panel, "c_1", "click 640 360")
    assert pill(panel) == "Clicking" and not panel.told_take_over
