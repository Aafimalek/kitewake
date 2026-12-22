"""Updating a running task from the panel: the ask box and push to talk send updates, never a second task.

No task thread runs here: Job.start does nothing and Job.post is recorded, so each test plays the engine's answer.
"""

import asyncio
import os
import sys
from types import SimpleNamespace

import pytest
from engine import Desktop, Request, keys
from job import Job
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

SECRET = "use the password hunter2 for the admin login"  # an update can hold what only the panel may show


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def panel(app, monkeypatch, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    panel.prefs["model"] = "ollama:test"
    panel.load()
    panel.target.setCurrentText("Notepad")
    monkeypatch.setattr(Job, "start", lambda job: None)
    monkeypatch.setattr(panel.hotkeys, "hold", lambda key, holding, release: release())
    panel.shown = []
    monkeypatch.setattr(panel.tray, "showMessage", lambda *args: panel.shown.append(args))
    yield panel
    panel.job = panel.listening = None
    panel.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


def run_task(panel, text="rename the file"):
    """Start a task the way the user does, and record what the panel posts to it."""
    panel.ask.setText(text)
    panel.submit()
    task = panel.job
    task.posted = []
    task.post = lambda fn, *args: task.posted.append((fn, args)) or True  # queued on the task's loop
    return task


def test_while_a_task_runs_the_ask_box_sends_updates_and_unlocks_nothing_else(panel):
    task = run_task(panel)
    req = task.engine.req
    assert panel.ask.isEnabled() and panel.run.isEnabled() and panel.mic.isEnabled()
    assert panel.run.text() == "Send" and panel.ask.text() == ""  # the request is not sent again by mistake
    assert panel.ask.placeholderText() == "Tell Kitewake what to change"
    locked = [panel.settings, panel.target, panel.display, *panel.group.buttons()]
    assert not any(w.isEnabled() for w in locked)  # the mode, app, scope and settings stay as the task started
    QTest.keyClicks(panel.ask, "call it report-final")
    QTest.keyClick(panel.ask, Qt.Key_Return)
    panel.ask.setText("and save it")
    panel.run.click()
    assert task.posted == [
        (task.engine.steer, ("call it report-final",)),
        (task.engine.steer, ("and save it",)),
    ]
    assert panel.job is task and task.engine.req is req and panel.ask.text() == ""
    task.result = "Stopped"
    task.finished.emit()
    assert panel.run.text() == "Run" and panel.ask.text() == "rename the file"  # back for another try
    assert panel.settings.isEnabled()


@pytest.mark.parametrize("kind", ["demo", "live"])
def test_the_demo_and_live_voice_take_no_updates(panel, kind):
    if kind == "demo":
        panel.prefs["model"] = "fake:demo"
        panel.load()
        task = run_task(panel, "")
    else:
        panel.prefs["live"] = "openai-realtime:gpt-realtime"
        panel.submit(True)
        task = panel.job
    assert task is not None and not panel.ask.isEnabled() and not panel.run.isEnabled()
    assert not panel.push_to_talk() and panel.listening is None


def test_a_routine_replay_takes_no_updates(panel):
    from dataclasses import replace

    task = run_task(panel)
    task.engine.req = replace(task.engine.req, routine_only=True)  # the same task as a saved routine's replay
    panel.ask.setText("use the blue square instead")
    panel.submit()
    assert not panel.steerable() and task.posted == []  # a replay plans nothing, so it is never sent an update


def test_an_update_shows_in_the_activity_and_history_and_the_pill_only_says_it_arrived(panel):
    task = run_task(panel)
    panel.event_received("computer.label.updated", {"label": "Working", "paused": False})
    panel.event_received("steer", {"text": SECRET, "paused": False})
    pill = panel.companion.pill
    assert panel.activity[-1] == "Your update: " + SECRET
    assert pill.text.text() == "Got your update"
    panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
    panel.event_received("steer", {"text": "and the guest one", "paused": True})
    assert panel.activity[-1] == "Your update: and the guest one  ·  it applies when you resume"
    assert pill.text.text() == "Got your update" and pill.resume.isVisibleTo(pill)  # still paused, Resume kept
    task.result = "Done"
    task.finished.emit()
    assert "Your update: " + SECRET in panel.history[0].log  # History keeps the task's updates
    assert panel.ask.text() == ""
    assert not any(SECRET in str(arg) for shown in panel.shown for arg in shown)
    assert SECRET not in pill.text.text()


def test_a_paused_task_takes_a_typed_update_and_resumes_in_one_press(panel):
    """A typed update in Drive means the panel, so the mouse: the task pauses first. Its button then reads Send and
    resume and resumes the task once it took the update, never without it. Running, Send only sends."""
    task = run_task(panel)
    engine = task.engine
    panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
    assert panel.run.text() == "Send and resume" and panel.resume.isVisibleTo(panel)
    panel.ask.setText("use the guest account")
    QTest.keyClick(panel.ask, Qt.Key_Return)
    assert task.posted == [(engine.steer, ("use the guest account",))] and panel.ask.text() == ""
    panel.event_received("steer", {"text": "use the guest account", "paused": True})  # the task took it
    assert task.posted[1:] == [(engine.resume, ())]
    assert "it applies when you resume" not in panel.log.toPlainText()
    panel.event_received("computer.label.updated", {"label": "Resuming", "paused": False})
    assert panel.run.text() == "Send" and not panel.resume.isVisibleTo(panel)
    panel.ask.setText("and log out after")
    panel.run.click()
    panel.event_received("steer", {"text": "and log out after", "paused": False})
    assert task.posted[2:] == [(engine.steer, ("and log out after",))]
    # An empty ask box resumes nothing, and Resume alone still resumes.
    panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
    panel.run.click()
    assert task.posted[3:] == []
    panel.resume.click()
    assert task.posted[3:] == [(engine.resume, ())]
    task.result = "Stopped"
    task.finished.emit()
    assert panel.run.text() == "Run"


@pytest.mark.parametrize("typed", [{"paused": True}, {"error": "This task already has 10 updates."}])
def test_a_spoken_update_taken_first_does_not_cancel_send_and_resume(panel, typed):
    task = run_task(panel)
    panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
    panel.ask.setText("use the guest account")
    panel.run.click()
    panel.event_received("steer", {"text": "a spoken update", "paused": True})  # its answer comes first
    assert task.posted == [(task.engine.steer, ("use the guest account",))]  # and resumes nothing itself
    assert "it applies when you resume" not in panel.log.toPlainText()  # the typed one is about to
    panel.event_received("steer", {"text": "use the guest account", **typed})
    assert task.posted[1:] == ([] if "error" in typed else [(task.engine.resume, ())])


def test_a_refused_or_spoken_update_leaves_a_paused_task_paused(panel):
    task = run_task(panel)
    panel.event_received("computer.label.updated", {"label": "Paused", "paused": True})
    panel.ask.setText("use the guest account")
    panel.run.click()
    panel.event_received("steer", {"text": "use the guest account", "error": "This task already has 10 updates."})
    assert panel.ask.text() == "use the guest account"  # refused: its words wait, and so does the task
    panel.event_received("steer", {"text": "a spoken update", "paused": True})  # speaking never resumes
    assert task.posted == [(task.engine.steer, ("use the guest account",))]


def test_an_update_the_task_did_not_take_says_why_and_keeps_its_words(panel):
    run_task(panel)
    panel.event_received("computer.label.updated", {"label": "Thinking", "paused": False})
    why = "The task is not planning right now, so your update was not sent."
    panel.event_received("steer", {"text": "call it report-final", "error": why})
    assert panel.activity[-1] == why and panel.ask.text() == "call it report-final"
    assert panel.companion.pill.text.text() == "Thinking"


def test_an_update_the_task_cannot_take_yet_keeps_its_words(panel):
    """Job.post does nothing before the task's loop runs (the ChatGPT planner starts it late): the update stays."""
    assert not Job(Request("rename the file")).post(print, "never runs")
    task = run_task(panel)
    task.post = lambda fn, *args: False
    panel.ask.setText("call it report-final")
    panel.submit()
    assert panel.ask.text() == "call it report-final"
    assert panel.activity[-1] == "The task is still starting, so your update was not sent. Send it again in a moment."


@pytest.mark.parametrize("first", ["task", "update"])
def test_a_task_and_its_spoken_update_leave_no_key_behind(monkeypatch, first):
    """Push to talk beside a running task overlaps two keys() blocks. Whichever ends first, the task keeps its key
    while it runs, and none stays in the environment once both end."""
    from freefall.config import DEFAULT_KEY_ENVS

    name = DEFAULT_KEY_ENVS["openai"][0]
    monkeypatch.setattr("engine.credential", lambda vendor, value=None: "sk-test-" + vendor)
    monkeypatch.delenv(name, raising=False)
    task, update = keys("openai:gpt-6-luna"), keys("openai:gpt-4o-mini-transcribe")
    task.__enter__()
    update.__enter__()
    if first == "update":
        update.__exit__(None, None, None)
        assert os.environ[name] == "sk-test-openai"  # the task still plans with it
        task.__exit__(None, None, None)
    else:
        task.__exit__(None, None, None)
        update.__exit__(None, None, None)
    assert name not in os.environ


@pytest.mark.parametrize("autorun", [True, False])
def test_push_to_talk_during_a_task_records_an_update_for_it(panel, autorun):
    panel.prefs["autorun"] = autorun
    task = run_task(panel)
    assert panel.push_to_talk()
    recording = panel.listening
    assert recording is not None and recording is not task and panel.job is task
    assert recording.release.is_set()  # the talk keys came up (the test's hold releases at once)
    assert not panel.push_to_talk()  # one recording at a time
    recording.event.emit("transcript", "call it report-final")
    recording.result = "Ready"
    recording.finished.emit()
    assert panel.listening is None and panel.job is task  # never a task of its own
    if autorun:
        assert task.posted == [(task.engine.steer, ("call it report-final",))] and panel.ask.text() == ""
    else:
        assert task.posted == [] and panel.ask.text() == "call it report-final"
        assert panel.activity[-1] == "Review your update and press Enter to send it."
        panel.submit()
        assert task.posted == [(task.engine.steer, ("call it report-final",))]


def test_the_mic_button_records_an_update_too(panel):
    panel.prefs["autorun"] = True
    task = run_task(panel)
    panel.mic.pressed.emit()
    recording = panel.listening
    assert recording is not None and not recording.release.is_set()
    panel.mic.released.emit()
    assert recording.release.is_set()
    recording.event.emit("transcript", "and save it")
    assert task.posted == [(task.engine.steer, ("and save it",))]


def test_a_spoken_update_never_outlives_its_task(panel):
    panel.prefs["autorun"] = True
    task = run_task(panel)
    assert panel.push_to_talk()
    recording = panel.listening
    task.result = "Done"
    task.finished.emit()  # the task ends while the update is still transcribing
    assert recording.cancelled.is_set() and panel.listening is None
    assert "The task ended before your spoken update was sent." in panel.history[0].log
    recording.event.emit("transcript", "press return")
    recording.result = "Ready"
    recording.finished.emit()
    assert panel.job is None and panel.ask.text() == "" and task.posted == []


def test_the_engine_hands_an_update_to_the_session_and_says_what_became_of_it():
    """Desktop.steer runs on the task's loop (Job.post). It never raises there: the panel always hears back."""
    from freefall.brain.loop import RunState
    from freefall.config import Config
    from freefall.server.session import Session

    async def check():
        events = []
        req = Request("rename the file", "ollama:test", "background", "Notepad")
        desktop = Desktop(req, lambda *args: events.append(args))
        desktop.steer("too early")  # before the task connects
        desktop.session = Session(Config(provider="ollama:test"), desktop)
        desktop.steer("no task yet")
        taken = []
        desktop.session.planning = SimpleNamespace(
            state=RunState.PAUSED, updates=[], steer=lambda text: taken.append(text) or True
        )
        desktop.steer("call it report-final")
        assert taken == ["call it report-final"] and desktop.req is req
        refused = "The task is not planning right now, so your update was not sent."
        assert events == [
            ("steer", {"text": "too early", "error": refused}),
            ("steer", {"text": "no task yet", "error": refused}),
            ("steer", {"text": "call it report-final", "paused": True}),
        ]

    asyncio.run(check())
