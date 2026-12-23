"""Only the user approves a confirmation: not Kitewake's own typing or clicks, not a stray "y", not its first moment."""

import sys
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from shiboken6 import isValid

ASK = {"confirm_id": "k1", "cmd_id": "c_1", "summary": "press enter (button Send)"}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def panel(app):
    from main import Panel

    panel = Panel(testing=True)
    replies = []
    session = SimpleNamespace(resolve=lambda key, value: replies.append((key, value)))
    panel.job = SimpleNamespace(
        cancelled=threading.Event(),
        post=lambda fn, *args: fn(*args),
        engine=SimpleNamespace(session=session),
    )
    panel.replies = replies
    yield panel
    panel.job = None
    panel.deleteLater()


def ask(app, panel, act):
    """Open the confirmation, let act(box, yes) try to answer it, then close what is left as the countdown would."""
    tried = []

    def attempt():
        box = app.activeModalWidget()
        assert isinstance(box, QMessageBox)
        act(box, box.button(QMessageBox.Yes))
        tried.append(box.isVisible())
        if box.isVisible():
            box.reject()

    QTimer.singleShot(0, attempt)
    panel.event_received("confirm.request", dict(ASK))
    return tried == [False]  # the box closed on the attempt


def test_a_bare_y_does_not_approve(app, panel, monkeypatch):
    monkeypatch.setattr("main.APPROVE_SETTLE", 0)
    assert not ask(app, panel, lambda box, yes: QTest.keyClick(box, Qt.Key_Y))
    assert panel.replies == [("k1", False)]


def test_input_the_worker_posted_never_approves(app, panel, monkeypatch):
    monkeypatch.setattr("main.APPROVE_SETTLE", 0)
    monkeypatch.setattr("main.injected", lambda: True)
    assert not ask(app, panel, lambda box, yes: QTest.mouseClick(yes, Qt.LeftButton))

    def tab_and_space(box, yes):
        yes.setFocus()
        QTest.keyClick(yes, Qt.Key_Space)
        QTest.keyClick(yes, Qt.Key_Return)

    assert not ask(app, panel, tab_and_space)
    assert panel.replies == [("k1", False), ("k1", False)]


def test_yes_does_not_count_in_the_first_moment(app, panel, monkeypatch):
    monkeypatch.setattr("main.injected", lambda: False)
    monkeypatch.setattr("main.APPROVE_SETTLE", 60)
    assert not ask(app, panel, lambda box, yes: QTest.mouseClick(yes, Qt.LeftButton))
    assert panel.replies == [("k1", False)]


def test_the_users_click_or_keys_on_yes_approve(app, panel, monkeypatch):
    monkeypatch.setattr("main.injected", lambda: False)
    monkeypatch.setattr("main.APPROVE_SETTLE", 0)
    assert ask(app, panel, lambda box, yes: QTest.mouseClick(yes, Qt.LeftButton))

    def focus_and_space(box, yes):
        yes.setFocus()
        QTest.keyClick(yes, Qt.Key_Space)

    assert ask(app, panel, focus_and_space)
    assert panel.replies == [("k1", True), ("k1", True)]


def test_no_always_counts(app, panel, monkeypatch):
    monkeypatch.setattr("main.injected", lambda: True)
    monkeypatch.setattr("main.APPROVE_SETTLE", 60)
    assert ask(app, panel, lambda box, yes: QTest.mouseClick(box.button(QMessageBox.No), Qt.LeftButton))
    assert ask(app, panel, lambda box, yes: QTest.keyClick(box, Qt.Key_Return))  # Enter is No, the default
    assert panel.replies == [("k1", False), ("k1", False)]


def test_an_answered_confirmation_is_gone_and_its_countdown_with_it(app, panel):
    from PySide6.QtCore import QEvent

    boxes = []
    for _ in range(3):
        ask(app, panel, lambda box, yes: boxes.append(box))
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    assert len(boxes) == 3
    assert not any(isValid(box) for box in boxes)


def test_yes_has_no_shortcut_letter(app, panel):
    def look(box, yes):
        assert yes.text() == "Yes" and yes.shortcut().isEmpty()
        assert box.defaultButton() is box.button(QMessageBox.No)

    ask(app, panel, look)
