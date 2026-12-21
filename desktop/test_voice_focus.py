"""A talk shortcut from another app, with the recording and worker both stopped at their start signals."""

import sys

import pytest
import win32api
from job import Job
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QPushButton


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def panel(app, monkeypatch, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    panel.prefs["model"] = "ollama:test"
    panel.prefs["drive"] = panel.prefs["autorun"] = True
    panel.load()
    next(b for b in panel.group.buttons() if b.text() == "Drive").click()
    panel.target.setCurrentText("Notepad")
    monkeypatch.setattr(Job, "start", lambda job: None)
    monkeypatch.setattr(win32api, "GetCursorPos", lambda: (100, 50))
    monkeypatch.setattr(panel.hotkeys, "hold", lambda key, holding, release: release())
    monkeypatch.setattr(panel.tray, "showMessage", lambda *args: None)
    panel.testing = False  # exercise the real Drive window behavior after setup, without registering hotkeys
    yield panel
    panel.job = None
    panel.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)  # a panel left alive slows each later theme change


def test_a_spoken_command_leaves_the_current_app_in_front_through_drive(panel, app):
    assert panel.push_to_talk()
    assert not panel.isVisible()
    recording = panel.job
    assert recording.release.is_set()
    recording.event.emit("transcript", "scroll down")
    recording.result = "Ready"
    recording.finished.emit()
    app.processEvents()
    task = panel.job
    req = task.engine.req
    assert (req.text, req.mode, req.target, req.screen) == ("scroll down", "drive", "Notepad", "")
    assert req.confirmations and req.task_access == "Ask every time"
    assert not panel.isVisible()
    task.result = "Done"
    task.finished.emit()
    assert not panel.isVisible()
    assert panel.history[0].result == "Done"
    panel.prefs["autorun"] = False
    assert panel.push_to_talk()
    panel.job.event.emit("transcript", "next page")
    panel.job.result = "Ready"
    panel.job.finished.emit()
    app.processEvents()
    assert panel.isVisible() and panel.job is None
    assert panel.ask.text() == "next page" and "Review your transcript" in panel.log.toPlainText()


def test_a_spoken_command_keeps_what_its_recording_said_and_the_tray_gives_the_tip_after_it(panel, app, monkeypatch):
    shown = []
    monkeypatch.setattr(panel.tray, "showMessage", lambda title, text, *rest: shown.append(text))
    tip = "Parakeet v3 usually transcribes several times faster on this PC. Choose it in Settings > Voice."
    assert panel.push_to_talk()
    recording = panel.job
    recording.event.emit("transcript", "scroll down")
    recording.event.emit("notice", "Transcribed in 3.7 s")
    recording.event.emit("advice", tip)
    recording.result = "Ready"
    recording.finished.emit()
    app.processEvents()
    task = panel.job
    assert task.engine.req.text == "scroll down"
    activity = panel.log.toPlainText()
    assert "Transcribed in 3.7 s" in activity and tip in activity
    assert shown == []  # never over the screen the task is working on
    task.result = "Done"
    task.finished.emit()
    assert shown == [f"Done. {tip}"]  # the panel stayed hidden, so the tray says it once the task ends


def test_a_tip_from_a_stopped_recording_is_said_with_that_stop(panel, app, monkeypatch):
    shown = []
    monkeypatch.setattr(panel.tray, "showMessage", lambda title, text, *rest: shown.append(text))
    tip = "Parakeet v3 usually transcribes several times faster on this PC."
    assert panel.push_to_talk()
    recording = panel.job
    recording.event.emit("transcript", "scroll down")
    recording.event.emit("advice", tip)
    recording.result = "Ready"
    panel.stop.click()
    recording.finished.emit()
    app.processEvents()
    assert panel.job is None and shown == [f"Ready. {tip}"]


def test_a_tip_seen_in_the_panel_is_not_said_again_later(panel, app, monkeypatch):
    shown = []
    monkeypatch.setattr(panel.tray, "showMessage", lambda title, text, *rest: shown.append(text))
    assert panel.push_to_talk()
    panel.job.event.emit("transcript", "scroll down")
    panel.job.event.emit("advice", "Parakeet v3 usually transcribes several times faster on this PC.")
    panel.job.result = "Ready"
    panel.job.finished.emit()
    app.processEvents()
    task = panel.job
    panel.reveal()  # the user opens the panel and reads the tip in the activity
    panel.hide()
    task.result = "Done"
    task.finished.emit()
    assert shown == ["Done"]


def test_a_refused_spoken_command_keeps_what_its_recording_said(panel, app, monkeypatch):
    shown = []
    monkeypatch.setattr(panel.tray, "showMessage", lambda title, text, *rest: shown.append(text))
    tip = "Parakeet v3 usually transcribes several times faster on this PC."
    panel.target.setCurrentText("")
    panel.display.clear()
    assert panel.push_to_talk()
    recording = panel.job
    recording.event.emit("transcript", "scroll down")
    recording.event.emit("notice", "Transcribed in 3.7 s")
    recording.event.emit("advice", tip)
    recording.result = "Ready"
    recording.finished.emit()
    app.processEvents()
    activity = panel.log.toPlainText()
    assert panel.job is None and panel.isVisible()
    assert "Choose an available display" in activity and "Transcribed in 3.7 s" in activity and tip in activity
    assert shown == [] and panel.tip == ""  # the open panel shows the tip, so no later tray message repeats it


def test_a_tip_read_in_a_panel_restored_from_the_taskbar_is_not_said_again(panel, app, monkeypatch):
    shown = []
    monkeypatch.setattr(panel.tray, "showMessage", lambda title, text, *rest: shown.append(text))
    panel.showMinimized()
    assert panel.push_to_talk()
    panel.job.event.emit("transcript", "scroll down")
    panel.job.event.emit("advice", "Parakeet v3 usually transcribes several times faster on this PC.")
    panel.job.result = "Ready"
    panel.job.finished.emit()
    app.processEvents()
    task = panel.job
    panel.showNormal()  # restored from the taskbar, not through Kitewake: the user reads the activity
    panel.showMinimized()
    task.result = "Done"
    task.finished.emit()
    assert shown == ["Done"]


@pytest.mark.parametrize("interrupt", ["stop", "edit"])
def test_stopping_or_replacing_a_ready_transcript_never_runs_a_command(panel, app, interrupt):
    assert panel.push_to_talk()
    recording = panel.job
    recording.event.emit("transcript", "scroll down")
    recording.result = "Ready"
    if interrupt == "stop":
        panel.stop.click()
    else:
        panel.ask.setText("a different request")
    recording.finished.emit()
    app.processEvents()
    assert panel.job is None
    assert not panel.history


def test_a_hidden_shortcut_explains_an_invalid_request_without_starting_drive(panel, app):
    panel.target.setCurrentText("")
    panel.display.clear()
    assert panel.push_to_talk()
    assert not panel.isVisible()
    recording = panel.job
    recording.event.emit("transcript", "scroll down")
    recording.result = "Ready"
    recording.finished.emit()
    app.processEvents()
    assert panel.job is None and panel.isVisible() and not panel.isMinimized()
    assert "Choose an available display" in panel.log.toPlainText()


def test_only_the_shortcut_task_gets_the_cursor_at_release(panel, monkeypatch, app):
    releases = []
    monkeypatch.setattr(panel.hotkeys, "hold", lambda key, holding, release: releases.append(release))
    panel.target.setCurrentText("")
    assert panel.push_to_talk()
    mic = next(b for b in panel.findChildren(QPushButton) if b.accessibleName() == "Hold to talk")
    mic.released.emit()
    assert not panel.job.release.is_set()
    monkeypatch.setattr(win32api, "GetCursorPos", lambda: (-1100, 300))
    releases.pop()()
    monkeypatch.setattr(win32api, "GetCursorPos", lambda: pytest.fail("read the cursor again"))
    recording = panel.job
    recording.event.emit("transcript", "click")
    recording.result = "Ready"
    recording.finished.emit()
    app.processEvents()
    assert panel.job.engine.req.point == (-1100, 300)
    panel.job.finished.emit()
    panel.ask.setText("scroll up")
    next(b for b in panel.findChildren(QPushButton) if b.text() == "Run").click()
    assert panel.job.engine.req.point is None
    panel.job.finished.emit()
    mic.pressed.emit()
    mic.released.emit()
    panel.job.event.emit("transcript", "zoom in")
    panel.job.result = "Ready"
    panel.job.finished.emit()
    app.processEvents()
    assert panel.job.engine.req.point is None


def test_a_missing_cursor_stops_automatic_submission_for_review(panel, monkeypatch, app):
    def unavailable():
        raise OSError

    monkeypatch.setattr(win32api, "GetCursorPos", unavailable)
    assert panel.push_to_talk()
    panel.job.event.emit("transcript", "click")
    panel.job.result = "Ready"
    panel.job.finished.emit()
    app.processEvents()
    assert panel.job is None and panel.isVisible()
    assert "cursor" in panel.log.toPlainText()


def test_a_late_transcript_cannot_become_the_next_request(panel, app):
    assert panel.push_to_talk()
    stopped = panel.job
    panel.stop.click()
    stopped.finished.emit()
    assert panel.push_to_talk()
    stopped.event.emit("transcript", "press return")
    panel.job.result = "Ready"
    panel.job.finished.emit()
    app.processEvents()
    assert panel.job is None and panel.ask.text() == ""
