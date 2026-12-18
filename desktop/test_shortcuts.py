"""Any global shortcut can be recorded, Windows' own are refused, and Open and Stop work from any app."""

import sys
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication
from shortcuts import Shortcut, conflict


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


def s(text):
    return Shortcut.parse(text)


def test_a_shortcut_reads_and_writes_the_saved_text():
    for text in (
        "Ctrl + Space",
        "Ctrl + Shift + Space",
        "Alt + Space",
        "Ctrl + Alt + F",
        "Win + Alt + F12",
        "Ctrl + \\",
    ):
        assert s(text).text == text  # the four choices of earlier versions included
    assert s("Shift + Ctrl + Space").text == "Ctrl + Shift + Space"  # one order on screen
    assert s("Ctrl + Shift + Space").bits == 0x2 | 0x4
    assert s("Ctrl + Shift + Space").keys == (0x11, 0x10, 0x20)  # held until all are let go
    for broken in (
        "",
        "Ctrl",
        "Ctrl + ",
        "Ctrl + +",
        "Hyper + K",
        "Ctrl + Ctrl + K",
        "Ctrl + Space + K",
        "Ctrl + Enterr",
    ):
        assert s(broken) is None, broken


@pytest.mark.parametrize(
    ("text", "others", "message", "blocking"),
    [
        ("Esc", (), "Esc is kept for stopping: Esc twice always stops everything.", True),
        ("Ctrl + Esc", (), "Esc is kept for stopping: Esc twice always stops everything.", True),
        (
            "Ctrl + Alt + K",
            ("Ctrl + Alt + K",),
            "Ctrl + Alt + K is already a Kitewake shortcut. Each one needs its own keys.",
            True,
        ),
        ("K", (), "Add Ctrl, Alt or Win so normal typing never triggers it.", True),
        ("Shift + K", (), "Add Ctrl, Alt or Win so normal typing never triggers it.", True),
        ("Ctrl + C", (), "Ctrl + C is used by Windows for Copy in most apps.", True),
        ("Alt + Tab", (), "Alt + Tab is used by Windows for switching windows.", True),
        ("Win + L", (), "Win + L is used by Windows for locking the PC.", True),
        ("Ctrl + Shift + Esc", (), "Esc is kept for stopping: Esc twice always stops everything.", True),
        ("Alt + Space", (), "Alt + Space is also used for opening the window menu in most apps.", False),
    ],
)
def test_windows_shortcuts_are_refused_or_warned(text, others, message, blocking):
    found = conflict(s(text), [s(o) for o in others])
    assert (found.message, found.blocking) == (message, blocking)


@pytest.mark.parametrize("text", ["Ctrl + Alt + K", "F9", "Shift + F9", "Ctrl + Shift + Space", "Win + Alt + F12"])
def test_free_shortcuts_pass(text):
    assert conflict(s(text), [s("Ctrl + Space")]) is None


def press(field, key, vk, modifiers=Qt.NoModifier):
    field.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, modifiers, 0, vk, 0, ""))


def test_recording_takes_the_keys_refuses_windows_ones_and_esc_cancels(app):
    from prefs import scratch
    from settings.form import ShortcutField

    prefs = scratch()
    field = ShortcutField(prefs, "open_binding", clearable=True)
    field.others = lambda: [s("Ctrl + Space")]
    assert field.cap.text() == "Ctrl + Alt + Space"
    field.change.click()
    assert field.cap.text() == "Press keys" and field.change.text() == "Cancel"
    press(field, Qt.Key_Control, 0x11, Qt.ControlModifier)  # a modifier alone waits for its key
    assert field.recording
    press(field, Qt.Key_C, 0x43, Qt.ControlModifier)
    assert field.message.text() == "Ctrl + C is used by Windows for Copy in most apps."
    assert field.shortcut == s("Ctrl + Alt + Space") and not field.recording  # refused: the old one stays
    field.change.click()
    press(field, Qt.Key_Space, 0x20, Qt.ControlModifier)
    assert "already a Kitewake shortcut" in field.message.text()
    field.change.click()
    press(field, Qt.Key_Escape, 0x1B)
    assert field.shortcut == s("Ctrl + Alt + Space") and field.cap.text() == "Ctrl + Alt + Space"
    field.change.click()
    press(field, Qt.Key_K, 0x4B, Qt.ControlModifier | Qt.AltModifier)
    assert field.cap.text() == "Ctrl + Alt + K" and not field.message.isVisibleTo(field)
    field.remove.click()
    assert field.cap.text() == "None"
    field.save()
    assert prefs["open_binding"] == ""


def test_a_soft_conflict_is_kept_with_a_warning(app):
    from prefs import scratch
    from settings.form import ShortcutField

    field = ShortcutField(scratch(), "binding")
    field.change.click()
    press(field, Qt.Key_Space, 0x20, Qt.AltModifier)
    assert field.shortcut == s("Alt + Space")
    assert field.message.text() == "Alt + Space is also used for opening the window menu in most apps."
    assert not field.remove.isVisibleTo(field)  # push to talk always has keys


@pytest.fixture
def panel(app, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    yield panel
    panel.job = None
    panel.deleteLater()


def test_the_panel_takes_each_saved_shortcut_from_windows(panel, monkeypatch):
    from main import OPEN, STOP, TALK

    taken = []
    monkeypatch.setattr(panel.hotkeys, "register", lambda id, shortcut, act: taken.append((id, shortcut.text)) or True)
    panel.testing = False  # tests otherwise never take a global shortcut
    try:
        panel.prefs["hotkey"] = True
        panel.prefs["stop_binding"] = "Ctrl + Alt + F12"
        panel.register_shortcuts()
        assert taken == [(TALK, "Ctrl + Space"), (OPEN, "Ctrl + Alt + Space"), (STOP, "Ctrl + Alt + F12")]
        assert panel.tray.toolTip() == "Kitewake  ·  Hold Ctrl + Space to talk"
        taken.clear()
        panel.prefs["hotkey"] = False
        panel.prefs["open_binding"] = ""
        panel.register_shortcuts()
        assert taken == [(STOP, "Ctrl + Alt + F12")]
    finally:
        panel.testing = True


def test_settings_lets_go_of_the_shortcuts_while_it_records(panel, app, monkeypatch):
    released, taken = [], []
    monkeypatch.setattr(panel.hotkeys, "unregister", released.append)
    monkeypatch.setattr(type(panel), "register_shortcuts", lambda self: taken.append(True))

    def close():
        assert sorted(released) == [1, 2, 3]
        app.activeModalWidget().reject()

    QTimer.singleShot(0, close)
    panel.configure()
    assert taken == [True]  # cancelled: the saved shortcuts are taken again


def test_open_comes_forward_except_during_drive_and_stop_ends_a_task(panel):
    stopped = threading.Event()
    job = SimpleNamespace(engine=SimpleNamespace(req=SimpleNamespace(mode="drive")), stop=stopped.set)
    job.cancelled = threading.Event()
    panel.hide()
    panel.job = job
    assert not panel.open_shortcut() and not panel.isVisible()  # the target keeps the focus
    job.engine.req.mode = "guide"
    assert panel.open_shortcut() and panel.isVisible()
    assert panel.stop_shortcut() and stopped.is_set()
    panel.job = None
    assert not panel.stop_shortcut()
