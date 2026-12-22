"""A first-time user lands on a planner that works, and every pasted key is checked before it is saved.

conftest.py gives each test a PC with no keys, no Codex sign-in and no Ollama. Nothing reaches a provider.
"""

import sys

import choice
import keycheck
import pytest
from engine import DEMO, credential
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


def test_only_chatgpt_offers_the_models_from_codex_and_saves_the_selected_planner(app, panel, monkeypatch):
    monkeypatch.setattr(choice, "chatgpt_models", lambda: {"large": "Heavy", "fast": "Fast"})
    dialog = settings(panel)
    dialog.show()
    try:
        planner = field(dialog, "Planner")
        models = field(dialog, "ChatGPT model")
        assert not models.isVisible()
        planner.setCurrentText("chatgpt:default")
        wait_until(app, lambda: models.isVisible() and models.count() == 3)
        assert models.currentText() == "Codex default"
        models.setCurrentText("Heavy")
        assert planner.currentText() == "chatgpt:large"
        dialog.save()
        assert panel.prefs["model"] == "chatgpt:large"
        assert not panel.prefs["model_picked"]
    finally:
        dialog.deleteLater()


def test_speed_is_offered_only_for_chatgpt_and_says_what_it_does_with_the_chosen_model(app, panel, monkeypatch):
    monkeypatch.setattr(choice, "chatgpt_models", lambda: {"large": "Heavy", "gpt-6-luna": "Luna"})
    dialog = settings(panel)
    dialog.show()
    try:
        planner, speed = field(dialog, "Planner"), field(dialog, "ChatGPT speed")
        assert not speed.isVisible()
        planner.setCurrentText("chatgpt:default")
        wait_until(app, lambda: field(dialog, "ChatGPT model").count() == 3)
        assert speed.isVisible() and speed.currentText() == "Balanced"
        speed.setCurrentText("Fast")
        assert "Uses Luna" in words(dialog) and "more tries" in words(dialog)
        speed.setCurrentText("Fastest")
        assert "Uses Luna with priority" in words(dialog) and "more of your ChatGPT plan" in words(dialog)
        planner.setCurrentText("chatgpt:large")
        assert "Keeps Heavy" in words(dialog) and "Uses Luna" not in words(dialog)
        speed.setCurrentText("Fast")
        assert "No change: you picked Heavy" in words(dialog)
        assert "No change: you picked Heavy" in speed.accessibleDescription()
        assert planner.currentText() == "chatgpt:large"  # a speed never rewrites the model
        assert panel.prefs["chatgpt_speed"] == "Balanced"  # nothing is stored before Save
        dialog.save()
        assert panel.prefs["chatgpt_speed"] == "Fast"
    finally:
        dialog.deleteLater()


def test_an_account_without_the_fast_model_is_told_that_tasks_stay_balanced(app, panel, monkeypatch):
    monkeypatch.setattr(choice, "chatgpt_models", lambda: {"large": "Heavy"})
    panel.prefs["model"], panel.prefs["chatgpt_speed"] = "chatgpt:default", "Fast"
    dialog = settings(panel)
    dialog.show()
    try:
        wait_until(app, lambda: "does not list the fast model (gpt-6-luna)" in words(dialog))
        assert "stay on Balanced" in words(dialog)
    finally:
        dialog.deleteLater()


def test_a_model_list_that_cannot_be_read_does_not_say_the_account_lacks_the_fast_model(app, panel):
    panel.prefs["model"], panel.prefs["chatgpt_speed"] = "chatgpt:default", "Fast"
    dialog = settings(panel)
    dialog.show()
    try:
        wait_until(app, lambda: "could not read the model list" in words(dialog))
        assert "does not list" not in words(dialog)
        assert "next task checks it again" in words(dialog) and "Balanced" in words(dialog)
    finally:
        dialog.deleteLater()


def test_a_saved_chatgpt_model_survives_an_unavailable_list_and_can_return_to_default(app, panel):
    panel.prefs["model"] = "chatgpt:large"
    dialog = settings(panel)
    dialog.show()
    try:
        planner = field(dialog, "Planner")
        models = field(dialog, "ChatGPT model")
        wait_until(app, lambda: "could not list" in words(dialog))
        assert "large" in models.currentText()
        assert planner.currentText() == "chatgpt:large"
        models.setCurrentText("Codex default")
        assert planner.currentText() == "chatgpt:default"
        planner.setCurrentText("ollama:test")
        assert not models.isVisible()
    finally:
        dialog.deleteLater()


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
    [
        (200, keycheck.Verdict.VALID),
        (429, keycheck.Verdict.LIMITED),
        (401, keycheck.Verdict.REFUSED),
        (None, keycheck.Verdict.UNREACHABLE),
    ],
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
            assert keycheck.Verdict.NOT_VERIFIED.message in words(dialog)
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
        assert keycheck.Verdict.NOT_VERIFIED.message in words(dialog)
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
        assert keycheck.Verdict.NOT_VERIFIED.message in words(dialog)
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
        assert keycheck.Verdict.VALID.message not in words(dialog)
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
    assert keycheck.Verdict.REFUSED.message in text and "Save without checking" in text
    assert KEY not in text
    assert credential("openai") == ""
    assert panel.prefs["model"] == DEMO


def test_a_key_saved_on_the_demo_model_selects_its_provider(app, panel, sent):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialogButtonBox

    sent.status = 200

    def paste_and_save():
        dialog = app.activeModalWidget()
        field(dialog, "Provider").setCurrentText("openai")
        field(dialog, "API key").findChild(QLineEdit).setText(KEY)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
        if dialog.isVisible():
            dialog.reject()

    QTimer.singleShot(0, paste_and_save)
    panel.configure()
    assert len(sent) == 1 and credential("openai") == KEY
    assert panel.prefs["model"] == panel.planner == "openai:gpt-6-luna"
    assert not panel.prefs["model_picked"]  # the user's choice from now on
    assert not panel.welcome.isVisibleTo(panel)


def test_a_key_checked_then_cancelled_still_changes_the_offer(app, panel, sent):
    from PySide6.QtCore import QTimer

    sent.status = 200

    def check_and_cancel():
        dialog = app.activeModalWidget()
        try:
            paste_key(app, dialog, "openai")
        finally:
            dialog.reject()

    QTimer.singleShot(0, check_and_cancel)
    panel.configure()
    assert panel.prefs["model"] == DEMO
    shown(panel, "Use OpenAI").click()
    assert panel.prefs["model"] == "openai:gpt-6-luna"


def pick_first_model(app, panel):
    """Run the launch pick and wait until it is final."""
    done = []
    panel.first_model_done.connect(lambda: done.append(True))
    panel.pick_first_model()
    wait_until(app, lambda: done)


@pytest.fixture
def this_pc(monkeypatch):
    """What the slow checks answer, and whether they ran."""
    pc = Requests()
    pc.chatgpt, pc.pulled = False, []

    def chatgpt_signed_in():
        pc.append("codex")
        return pc.chatgpt

    def ollama_models():
        pc.append("ollama")
        return pc.pulled

    monkeypatch.setattr(choice, "chatgpt_signed_in", chatgpt_signed_in)
    monkeypatch.setattr(choice, "ollama_models", ollama_models)
    return pc


@pytest.mark.parametrize(
    ("keys", "chatgpt", "pulled", "planner"),
    [
        (["openai", "gemini"], True, ["qwen3-vl:4b-instruct"], "openai:gpt-6-luna"),
        (["gemini"], True, ["qwen3-vl:4b-instruct"], "chatgpt:default"),
        ([], False, ["llama3.1:8b", "qwen2.5vl:7b"], "ollama:qwen2.5vl:7b"),
        (["gemini"], False, ["llama3.1:8b"], DEMO),  # Gemini's default failed a benchmark safety check
    ],
)
def test_a_fresh_install_starts_on_the_first_planner_that_works(app, panel, this_pc, keys, chatgpt, pulled, planner):
    for vendor in keys:
        credential(vendor, KEY)
    this_pc.chatgpt, this_pc.pulled = chatgpt, pulled
    pick_first_model(app, panel)
    assert panel.prefs["model"] == panel.planner == planner
    assert panel.model.text().startswith("Offline demo" if planner == DEMO else planner)
    if "openai" in keys:
        assert this_pc == []  # a saved key decided, so Codex and Ollama were never asked


@pytest.mark.parametrize(("chatgpt", "planner"), [(True, "chatgpt:default"), (False, DEMO)])
def test_a_planner_picked_at_an_earlier_launch_stays_until_the_checks_answer(app, panel, this_pc, chatgpt, planner):
    this_pc.chatgpt = chatgpt
    panel.prefs["model"] = "chatgpt:default"
    panel.prefs["model_picked"] = True
    panel.load()
    done = []
    panel.first_model_done.connect(lambda: done.append(True))
    panel.pick_first_model()
    assert panel.planner == "chatgpt:default"  # a request sent now still goes to the ChatGPT plan
    wait_until(app, lambda: done)
    assert panel.prefs["model"] == panel.planner == planner


def test_a_planner_the_user_chose_is_never_replaced(app, panel, this_pc):
    this_pc.chatgpt, this_pc.pulled = True, ["qwen3-vl:4b-instruct"]
    panel.prefs["model"] = "openai:gpt-6-luna"  # chosen in Settings, so not picked by Kitewake
    panel.load()
    pick_first_model(app, panel)
    assert panel.prefs["model"] == panel.planner == "openai:gpt-6-luna"
    assert "OpenAI needs a key before it can work." in words(panel)
    assert shown(panel, "Use my ChatGPT plan")


def test_the_demo_model_offers_the_chatgpt_plan(app, panel, this_pc):
    this_pc.chatgpt = True
    panel.prefs["model"] = DEMO  # chosen, so only the offer changes
    pick_first_model(app, panel)
    assert panel.welcome.isVisibleTo(panel)
    assert choice.DEMO_NOTE in words(panel) and "Other models" in words(panel)
    shown(panel, "Use my ChatGPT plan").click()
    assert panel.prefs["model"] == panel.planner == "chatgpt:default"
    assert not panel.welcome.isVisibleTo(panel)


def test_a_missing_key_offers_a_provider_whose_key_is_saved(app, panel):
    credential("openrouter", KEY)
    panel.prefs["model"] = "openai:gpt-6-luna"
    panel.load()
    assert "OpenAI needs a key before it can work. Your OpenRouter key is already saved." in words(panel)
    shown(panel, "Use OpenRouter").click()
    assert panel.prefs["model"] == panel.planner == "openrouter:anthropic/claude-haiku-5.5"
    assert not panel.welcome.isVisibleTo(panel)


def test_with_nothing_ready_the_offer_opens_settings_on_models(app, panel):
    from PySide6.QtCore import QTimer

    panel.prefs["model"] = "openai:gpt-6-luna"
    panel.load()
    assert "Paste it in Settings > Models, or pick another model." in words(panel)
    assert "Other models" not in words(panel)
    opened = []

    def look():
        dialog = app.activeModalWidget()
        opened.append(dialog.tabs.tabText(dialog.tabs.currentIndex()))
        dialog.reject()

    QTimer.singleShot(0, look)
    shown(panel, "Pick a real model").click()
    assert opened == ["Models"]


@pytest.fixture
def launched(monkeypatch):
    """The worker's arguments, for each launch. No worker starts."""
    import asyncio

    argv = []

    async def no_worker(*args, **options):
        argv.append(args[1:])
        raise OSError("no worker in this test")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_worker)
    return argv


def test_an_instant_command_needs_no_planner_key(launched):
    import asyncio

    from engine import Desktop, Request

    desktop = Desktop(Request("scroll down", "openai:gpt-6-luna", memory="Prefer the keyboard"), lambda *a: None)
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(desktop.run())
    [(*flags, mode, target, recipients, screen)] = launched
    assert flags == ["--speed", "normal", "--pointer", "standard", "--"]
    assert mode == "dry-run"
    assert "openai" not in recipients and recipients != DEMO
    assert "notes" not in recipients  # notes go only to the planner


@pytest.mark.parametrize(
    ("text", "instant"),
    [("scroll down", True), ("next tab", True), ("undo", True), ("open Notepad", True), ("reload", False)],
)
def test_kitewake_skips_the_planner_only_where_the_brain_does_in_any_app(text, instant):
    from engine import Request

    from freefall.instant import match

    # With no target the brain checks the app in front, which Kitewake cannot know before the task starts.
    assert (Request(text, "openai:gpt-6-luna").instant_intent() is not None) == instant
    if instant:
        assert all(match(text, platform="windows", app=app) for app in (None, "Notepad", "chrome", "Code"))


@pytest.mark.parametrize(("text", "decision"), [("write a poem", "local"), ("scroll down", "openai:gpt-6-luna")])
def test_a_planner_or_decision_model_without_its_key_stops_before_the_worker(launched, text, decision):
    import asyncio

    from engine import Desktop, Request

    from freefall.server.dispatch import MissingKey

    with pytest.raises(MissingKey):
        asyncio.run(Desktop(Request(text, "openai:gpt-6-luna", decision=decision), lambda *a: None).run())
    assert launched == []


def test_the_demo_runs_an_instant_command_in_dry_run():
    import asyncio

    from engine import Desktop, Request, worker_path

    if not worker_path().exists():
        pytest.skip("build the Rust worker first")
    events = []
    demo = Desktop(Request("scroll down"), lambda *args: events.append(args))
    assert asyncio.run(asyncio.wait_for(demo.run(), 15)) == "Done"
    commands = [cmd for kind, data in events if kind == "computer.commands" for cmd in data["cmds"]]
    assert [cmd["line"].split()[0] for cmd in commands] == ["scroll"]
    assert all(cmd["mode"] == "dry-run" for cmd in commands)


def test_the_command_box_names_instant_commands_that_need_no_model(panel):
    import re

    from freefall import instant

    hint = next(label for label in panel.findChildren(QLabel) if label.text() == "Instant: “scroll down”")
    examples = re.findall("“([^”]+)”", hint.toolTip())
    assert "scroll down" in examples and len(examples) >= 3
    assert [text for text in examples if not instant.match(text, platform="windows")] == []
