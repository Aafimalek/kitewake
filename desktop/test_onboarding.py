"""The first-run window, driven the way a new user clicks through it. The flow's gates are in test_onboarding_flow.py.

conftest.py gives each test a PC with no keys, no Codex sign-in and no Ollama. Nothing reaches a provider.
"""

import sys

import onboarding
import pytest
from engine import DEMO, worker_path
from onboarding import Consent, Step
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton
from test_first_model import wait_until


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def microphone(monkeypatch):
    """The Windows microphone switches, on unless a test turns them off."""
    state = {"allowed": True}
    monkeypatch.setattr(onboarding, "microphone_allowed", lambda: state["allowed"])
    return state


@pytest.fixture
def panel(app, tmp_path, microphone):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    yield panel
    if panel.wizard:
        panel.wizard.close()
    panel.deleteLater()


def words(window):
    return " ".join(label.text() for label in window.findChildren(QLabel) if label.isVisibleTo(window))


def click(window, title):
    [found] = [b for b in window.findChildren(QPushButton) if b.text() == title and b.isVisibleTo(window)]
    assert found.isEnabled(), title
    found.click()


def test_a_fresh_install_opens_the_first_run_window_and_remembers_the_page(panel):
    assert panel.onboarding_due()
    panel.pick_first_model()  # stores the planner on this same launch
    panel.onboard()
    assert panel.wizard.isVisible() and not panel.isVisible()
    assert panel.wizard.flow.step == Step.AGENT
    assert panel.prefs["onboarding"] == "agent"  # quitting here resumes here, not as an old install
    assert panel.onboarding_due()


def test_an_install_from_before_the_first_run_window_is_not_asked(panel):
    panel.prefs["model"] = "anthropic:claude-sonnet-4-6"
    assert not panel.onboarding_due()
    assert panel.prefs["onboarding"] == "done"


def test_walking_through_saves_the_planner_the_consent_and_finishes(panel):
    panel.onboard()
    w = panel.wizard
    assert "Step 1 of 3" in words(w)
    w.models.model.setCurrentText("anthropic:claude-sonnet-4-6")
    click(w, "Continue")
    assert panel.prefs["model"] == "anthropic:claude-sonnet-4-6"
    assert not panel.prefs["model_picked"]  # the user chose it
    assert panel.planner == "anthropic:claude-sonnet-4-6"  # the panel shows it too
    assert w.flow.step == Step.SHARE and panel.prefs["onboarding"] == "share"
    assert "your request to Anthropic." in words(w)
    assert not w.skip_button.isVisibleTo(w)  # never past the disclosure
    click(w, "I understand")
    assert Consent.load(panel.prefs["consent"]).covers(["Anthropic"])
    assert w.flow.step == Step.VOICE  # the microphone is on: Permissions is passed over
    click(w, "Continue")
    assert w.flow.step == Step.PRACTICE and "Practice, optional" in words(w)
    click(w, "Done")
    assert panel.wizard is None and panel.isVisible()
    assert panel.prefs["onboarding"] == "done"
    assert not panel.onboarding_due()


def test_the_permissions_page_shows_a_microphone_switch_that_is_off(panel, microphone):
    microphone["allowed"] = False
    panel.onboard()
    w = panel.wizard
    click(w, "Continue")
    click(w, "I understand")
    assert w.flow.step == Step.PERMISSIONS
    assert "Step 2 of 3" in words(w) and "Off." in words(w)
    assert [b for b in w.findChildren(QPushButton) if b.text() == "Open microphone settings"]
    microphone["allowed"] = True  # turned on in Windows Settings: back here, the page says so
    w.show_page()
    assert "On. Hold to talk" in words(w)
    click(w, "Continue")  # works either way
    assert w.flow.step == Step.VOICE


def test_cloud_dictation_picked_on_voice_asks_again_before_practice(panel):
    panel.onboard()
    w = panel.wizard
    w.models.model.setCurrentText("anthropic:claude-sonnet-4-6")
    click(w, "Continue")
    click(w, "I understand")
    combo = next(c for c in w.voice.findChildren(type(w.models.model)) if c.key == "speech")
    combo.setCurrentText("deepseek:asr")
    click(w, "Continue")
    assert w.flow.step == Step.SHARE  # DeepSeek is new: the disclosure again, not a dead Continue
    assert "New since you last agreed: DeepSeek." in words(w)
    click(w, "I understand")
    assert Consent.load(panel.prefs["consent"]).covers(["Anthropic", "DeepSeek"])
    assert w.flow.step == Step.VOICE
    click(w, "Continue")
    assert w.flow.step == Step.PRACTICE


def test_skip_keeps_the_planner_and_stops_at_the_disclosure(panel):
    panel.onboard()
    w = panel.wizard
    w.models.model.setCurrentText("anthropic:claude-sonnet-4-6")
    click(w, "Skip")
    assert w.flow.step == Step.SHARE
    assert panel.prefs["model"] == DEMO  # Skip saves nothing
    assert "stay on this PC" in words(w)


def test_closing_midway_resumes_there_on_the_next_launch(panel):
    panel.onboard()
    click(panel.wizard, "Continue")
    click(panel.wizard, "I understand")
    panel.wizard.close()
    assert panel.wizard is None and panel.isVisible()
    assert panel.prefs["onboarding"] == "voice" and panel.onboarding_due()
    panel.onboard()
    assert panel.wizard.flow.step == Step.VOICE
    assert {Step.SHARE, Step.PERMISSIONS} <= panel.wizard.flow.seen


def test_no_task_starts_while_the_window_is_open(panel):
    panel.onboard()
    panel.submit()
    panel.talk()
    assert panel.job is None
    assert not panel.push_to_talk()
    panel.configure()  # would block on a modal Settings if it opened
    panel.reveal()  # the tray's Show and a second launch bring the first-run window forward
    assert panel.wizard.isVisible() and not panel.isVisible()


def test_run_onboarding_again_from_setup_starts_over(panel, app):
    from PySide6.QtCore import QTimer
    from settings import Settings
    from settings.setup import Setup

    panel.prefs["onboarding"] = "done"

    def again():
        dialog = app.activeModalWidget()
        assert isinstance(dialog, Settings)
        tabs = dialog.tabs
        tabs.setCurrentIndex(next(i for i in range(tabs.count()) if isinstance(tabs.widget(i), Setup)))
        click(tabs.currentWidget(), "Run onboarding again")

    QTimer.singleShot(0, again)
    panel.configure()
    assert panel.wizard and panel.wizard.flow.step == Step.AGENT
    click(panel.wizard, "Continue")
    panel.wizard.close()
    assert panel.prefs["onboarding"] == "done"  # still done: no resume page for a repeat


def test_the_launch_pick_reaches_an_untouched_planner_box(panel, monkeypatch):
    import choice

    monkeypatch.setattr(choice, "chatgpt_signed_in", lambda: True)
    panel.onboard()
    w = panel.wizard
    assert w.models.model.currentText() == DEMO
    panel.prefs["model_picked"] = True
    panel.checked_this_pc((True, []))
    assert panel.prefs["model"] == "chatgpt:default"
    assert w.models.model.currentText() == "chatgpt:default"  # Continue will not save Demo over the pick
    w.models.model.setCurrentText("anthropic:claude-sonnet-4-6")
    panel.first_model_done.emit()
    assert w.models.model.currentText() == "anthropic:claude-sonnet-4-6"  # a choice the user made stays


def test_practice_finishes_and_runs_a_dry_run_on_this_screen(panel, monkeypatch):
    ran = []
    monkeypatch.setattr(type(panel), "submit", lambda self, *args: ran.append((self.ask.text(), self.mode)))
    panel.prefs["model"] = "anthropic:claude-sonnet-4-6"
    panel.load()
    panel.onboard()
    w = panel.wizard
    click(w, "Continue")
    click(w, "I understand")
    click(w, "Continue")
    click(w, "Finish and try “scroll down”")
    assert panel.wizard is None and panel.prefs["onboarding"] == "done"
    assert ran == [("scroll down", "dry-run")]


def test_practice_on_the_demo_planner_says_it_runs_the_sample(panel, monkeypatch):
    ran = []
    monkeypatch.setattr(type(panel), "submit", lambda self, *args: ran.append(self.ask.text()))
    panel.onboard()
    w = panel.wizard
    click(w, "Continue")
    click(w, "I understand")
    click(w, "Continue")
    assert "sample screen" in words(w) and "your own screen" not in words(w)
    click(w, "Finish and try the demo")
    assert ran == [""]  # the demo's own sample task


def test_an_invalid_planner_keeps_the_agent_page(panel, monkeypatch):
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warned.append(args[2]))
    panel.onboard()
    w = panel.wizard
    w.models.model.setCurrentText("nonsense")
    click(w, "Continue")
    assert w.flow.step == Step.AGENT and warned
    assert panel.prefs["model"] == DEMO


@pytest.mark.skipif(not worker_path().exists(), reason="build the Rust worker first")
def test_the_first_look_plans_a_scroll_on_the_sample_screen(panel, app):
    panel.onboard()
    w = panel.wizard
    click(w, "Show me")
    wait_until(app, lambda: w.job is None, 30000)
    assert "scroll 640 400 0 360" in w.looked.text()
    assert "nothing scrolled or sent" in w.looked.text()
    assert panel.history == []  # not a task of the user's


@pytest.mark.skipif(not worker_path().exists(), reason="build the Rust worker first")
def test_quitting_during_the_first_look_stops_it(panel, app, monkeypatch):
    quit_calls = []
    monkeypatch.setattr(QApplication, "quit", lambda: quit_calls.append(True))
    panel.onboard()
    w = panel.wizard
    click(w, "Show me")
    job = w.job
    panel.quit()
    assert job.isFinished()
    assert panel.wizard is None and not panel.isVisible()
    assert quit_calls == [True]
