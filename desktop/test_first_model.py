"""A first-time user lands on a planner that works, and every pasted key is checked before it is saved.

conftest.py gives each test a PC with no keys, no Codex sign-in and no Ollama. Nothing reaches a provider.
"""

import sys

import keycheck
import pytest
from engine import credential
from keycheck import Verdict
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton
from test_prefs import field

KEY = "test key 4821"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def panel(app, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    yield panel
    panel.deleteLater()


class Requests(list):
    """Every key check request. Each one is answered with status, None for no answer."""

    status = None


@pytest.fixture
def sent(monkeypatch):
    requests = Requests()

    def status_of(url, headers):
        requests.append((url, headers))
        return requests.status

    monkeypatch.setattr(keycheck, "status_of", status_of)
    return requests


def wait_until(app, condition, ms=5000):
    from PySide6.QtCore import QDeadlineTimer

    deadline = QDeadlineTimer(ms)
    while not condition() and not deadline.hasExpired():
        app.processEvents()
    assert condition()


def shown(window, label):
    """The visible button with this label."""
    return next(b for b in window.findChildren(QPushButton) if b.text() == label and b.isVisibleTo(window))


def words(window):
    """Every text the window shows: labels, buttons, tooltips and placeholders."""
    texts = [w.text() for w in window.findChildren(QLabel) + window.findChildren(QPushButton) if w.isVisibleTo(window)]
    texts += [w.toolTip() for w in window.findChildren(QLabel) + window.findChildren(QPushButton)]
    texts += [w.placeholderText() for w in window.findChildren(QLineEdit)]
    return " ".join(texts)


def settings(panel):
    from settings import Settings

    return Settings(panel, panel.prefs, panel.library)


def paste_key(app, dialog, vendor, key=KEY):
    """Choose the provider, paste the key, press Check and save and wait for the answer."""
    field(dialog, "Provider").setCurrentText(vendor)
    field(dialog, "API key").findChild(QLineEdit).setText(key)
    check = shown(dialog, "Check and save")
    check.click()
    assert check.text() == "Checking" and not check.isEnabled()
    wait_until(app, lambda: check.text() == "Check and save" and check.isEnabled())


@pytest.mark.parametrize(
    ("status", "verdict"),
    [(200, Verdict.VALID), (429, Verdict.LIMITED), (401, Verdict.REFUSED), (None, Verdict.UNREACHABLE)],
)
def test_a_pasted_key_is_checked_with_the_provider_before_it_is_saved(app, panel, sent, status, verdict):
    sent.status = status
    dialog = settings(panel)
    dialog.show()
    try:
        paste_key(app, dialog, "openai")
        assert sent == [("https://api.openai.com/v1/models", {"Authorization": "Bearer " + KEY})]
        assert verdict.message in words(dialog)
        assert KEY not in words(dialog)
        if verdict.saves:
            assert credential("openai") == KEY
            assert field(dialog, "API key").findChild(QLineEdit).placeholderText() == "Key saved"
            assert field(dialog, "Planner").currentText() == "openai:gpt-6-luna"  # no longer the Demo model
        else:
            assert credential("openai") == ""
            shown(dialog, "Save without checking").click()
            assert credential("openai") == KEY
            assert Verdict.NOT_VERIFIED.message in words(dialog)
            assert KEY not in words(dialog)
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize(
    ("base", "checked"),
    [
        ("http://gateway.example/v1", []),  # cleartext to another host: the brain refuses it, so the key stays here
        ("https://gateway.example/v1", [("https://gateway.example/v1/models", {"Authorization": "Bearer " + KEY})]),
    ],
)
def test_a_custom_base_url_gets_the_key_only_when_the_brain_would_use_it(app, panel, sent, monkeypatch, base, checked):
    monkeypatch.setenv("FREEFALL_OPENAI_BASE_URL", base)
    dialog = settings(panel)
    dialog.show()
    try:
        paste_key(app, dialog, "openai")
        assert sent == checked
        assert credential("openai") == KEY
        assert Verdict.NOT_VERIFIED.message in words(dialog)
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize("vendor", ["vercel", "ollama"])
def test_a_provider_with_no_check_saves_its_key_as_not_verified(app, panel, sent, vendor):
    dialog = settings(panel)
    dialog.show()
    try:
        paste_key(app, dialog, vendor)
        assert sent == []
        assert credential(vendor) == KEY
        assert Verdict.NOT_VERIFIED.message in words(dialog)
        assert KEY not in words(dialog)
    finally:
        dialog.deleteLater()


def test_an_answer_for_a_provider_the_user_left_is_dropped(app, panel, sent):
    sent.status = 200
    dialog = settings(panel)
    dialog.show()
    try:
        field(dialog, "Provider").setCurrentText("openai")
        field(dialog, "API key").findChild(QLineEdit).setText(KEY)
        check = shown(dialog, "Check and save")
        check.click()
        field(dialog, "Provider").setCurrentText("anthropic")  # before the answer arrives
        wait_until(app, check.isEnabled)
        assert len(sent) == 1
        assert credential("openai") == credential("anthropic") == ""
        assert Verdict.VALID.message not in words(dialog)
    finally:
        dialog.deleteLater()


def test_save_with_a_refused_key_keeps_settings_open(app, panel, sent):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialogButtonBox

    sent.status = 401
    seen = []

    def save_refused_key():
        dialog = app.activeModalWidget()
        try:
            dialog.tabs.setCurrentIndex(dialog.tabs.count() - 1)
            field(dialog, "Provider").setCurrentText("openai")
            field(dialog, "API key").findChild(QLineEdit).setText(KEY)
            field(dialog, "Planner").setCurrentText("openai:gpt-6-luna")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
            seen.append((dialog.isVisible(), dialog.tabs.tabText(dialog.tabs.currentIndex()), words(dialog)))
        finally:
            dialog.reject()

    QTimer.singleShot(0, save_refused_key)
    panel.configure()
    [(still_open, tab, text)] = seen
    assert still_open and tab == "Models"
    assert Verdict.REFUSED.message in text and "Save without checking" in text
    assert KEY not in text
    assert credential("openai") == ""
    assert panel.prefs["model"] == "fake:demo"
