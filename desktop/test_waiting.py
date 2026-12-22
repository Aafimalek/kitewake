"""While a task runs, the pill and the activity say what happens and how long it has taken, from the moment the user
lets go of the talk key or presses Enter.

No task thread runs here: Job.start does nothing, so each test plays the engine's events and asserts at once.
"""

import sys

import pytest
from companion import State
from job import Job
from PySide6.QtCore import QEvent, QObject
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


def test_a_spoken_request_goes_from_transcribing_to_thinking_with_nothing_in_between(panel):
    panel.talk()
    recording = panel.job
    panel.release()
    hides = Hides(panel.companion.pill)
    panel.event_received("transcript", "open notepad")
    assert pill(panel) == "Thinking"  # the request runs next: no wait for the recording's thread to end
    recording.result = "Ready"
    panel.complete()
    task = panel.job
    assert task is not recording and task.engine.req.text == "open notepad"
    label(panel, "Listening")  # the brain, before it plans: the task is not listening
    assert pill(panel) == "Thinking" and hides.count == 0
    label(panel, "Thinking")
    assert pill(panel) == "Thinking" and hides.count == 0


def test_a_typed_request_never_says_listening_while_it_starts(panel):
    panel.ask.setText("open notepad")
    panel.submit()
    assert pill(panel) == "Thinking"
    label(panel, "Listening")
    assert pill(panel) == "Thinking" and panel.status.text() != "●  Listening"


def test_a_spoken_request_that_cannot_run_leaves_no_thinking_pill(panel):
    panel.talk()
    recording = panel.job
    panel.release()
    panel.event_received("transcript", "open notepad")
    assert pill(panel) == "Thinking"
    panel.prefs["drive"] = False
    panel.mode = "drive"  # Drive is off in Personalize: the request does not start
    recording.result = "Ready"
    panel.complete()
    assert panel.job is None and panel.companion.state == State.IDLE and not panel.companion.pill.isVisible()
