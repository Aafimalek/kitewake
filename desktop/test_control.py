"""Speed, pointer tolerance and the confirmation countdown reach the worker, the tray shows what runs, and
Kitewake can open at sign-in. conftest.py moves the sign-in Run key to a key of its own for each test."""

import sys
import threading
import winreg
from types import SimpleNamespace

import pytest
import startup
from engine import DEMO, Request
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QComboBox
from test_first_model import launched  # noqa: F401  (fixture)
from test_prefs import field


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


def settings(app, panel, change):
    """Open Settings, let change(dialog) set fields, and save."""

    def edit():
        dialog = app.activeModalWidget()
        change(dialog)
        dialog.save()

    QTimer.singleShot(0, edit)
    panel.configure()


def test_the_safety_tab_reaches_the_worker(app, panel, monkeypatch, launched):  # noqa: F811
    import asyncio

    from engine import Desktop

    def change(dialog):
        field(dialog, "Speed").setCurrentText("Careful")
        field(dialog, "Pointer tolerance").setCurrentText("Assistive")
        countdown = field(dialog, "Confirmation waits")
        countdown.setCurrentIndex(countdown.findData(10))

    settings(app, panel, change)
    assert (panel.prefs["speed"], panel.prefs["pointer"], panel.prefs["countdown"]) == ("Careful", "Assistive", 10)
    requests = []
    monkeypatch.setattr(type(panel), "start", lambda self, job, status: requests.append(job.engine.req))
    panel.prefs["model"] = "anthropic:claude-sonnet-4-6"
    panel.load()
    panel.ask.setText("scroll down")
    panel.submit()
    [req] = requests
    assert (req.speed, req.pointer) == ("careful", "assistive")
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(Desktop(req, lambda *a: None).run())
    [args] = launched
    assert args[:5] == ("--speed", "careful", "--pointer", "assistive", "--")
    assert args[5] == "dry-run"


def test_a_failed_settings_save_does_not_grant_access(panel, monkeypatch):
    from PySide6.QtWidgets import QMessageBox, QPlainTextEdit
    from settings import Settings

    def fail():
        raise OSError

    monkeypatch.setattr(panel.library, "save", fail)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    dialog = Settings(panel, panel.prefs, panel.library)
    field(dialog, "Task access").setCurrentText("All tasks")
    dialog.findChild(QPlainTextEdit).setPlainText("A new note")
    dialog.save()
    assert panel.prefs["task_access"] == "Ask every time"


def test_task_access_can_allow_open_commands_or_all_tasks_and_be_revoked(panel, monkeypatch):
    import asyncio

    from settings.safety import Safety

    panel.prefs["model"] = "ollama:test"
    panel.prefs["drive"] = True
    panel.load()
    next(b for b in panel.group.buttons() if b.property("mode") == "drive").click()
    jobs, access = [], []
    monkeypatch.setattr(type(panel), "start", lambda self, job, status: jobs.append(job))
    monkeypatch.setenv("KITEWAKE_TASK_ACCESS", "All tasks")

    async def worker(*args, env, **kwargs):
        access.append(env.get("KITEWAKE_TASK_ACCESS"))
        raise OSError("no worker")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", worker)

    def run(text, *, live=False):
        panel.ask.setText(text)
        panel.submit(live=live)
        with pytest.raises(OSError, match="no worker"):
            asyncio.run(jobs.pop().engine.run())
        return access.pop()

    def choose(value):
        tab = Safety(panel.prefs, panel.library)
        field(tab, "Task access").setCurrentText(value)
        assert tab.save()
        panel.load()
        reopened = Safety(panel.prefs, panel.library)
        assert field(reopened, "Task access").currentText() == value

    assert run("open Brave") is None
    choose("Open commands only")
    assert run("open Brave") == "Open commands only"
    assert run("open youtube.com") == "Open commands only"
    assert run("open Brave open youtube.com") == "Open commands only"
    assert run("scroll down") is None
    assert run("summarize this page") is None
    choose("All tasks")
    assert run("summarize this page") == "All tasks"
    assert run("open Brave") == "All tasks"
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    assert run("", live=True) is None
    choose("Ask every time")
    assert run("open Brave") is None


def test_safety_can_skip_risky_prompts_but_still_asks_before_closing(panel, monkeypatch):
    import asyncio

    from engine import worker_path
    from settings.safety import Safety

    from freefall.commands import parse_line
    from freefall.decide.fake import FakeDecider
    from freefall.server.dispatch import WireGate

    if not worker_path().exists():
        pytest.skip("build the Rust worker first")
    tab = Safety(panel.prefs, panel.library)
    ask = field(tab, "Ask before sending, deleting, paying or entering a password")
    assert ask.isChecked()
    ask.click()
    tab.save()
    tasks = []
    monkeypatch.setattr(type(panel), "start", lambda self, job, status: tasks.append(job))
    panel.submit()
    [job] = tasks
    demo = job.engine
    assert asyncio.run(asyncio.wait_for(demo.run(), 15)) == "Done"
    gate = WireGate(demo.session, FakeDecider({"risk": 1}))
    for line, expected in [("press ctrl+enter", "allow"), ("press alt+f4", "confirm")]:
        cmd = parse_line(line)
        assert gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd))).action == expected


def test_a_target_named_like_a_flag_stays_a_target(launched):  # noqa: F811
    import asyncio

    from engine import Desktop

    req = Request("scroll down", "anthropic:claude-sonnet-4-6", target="--pointer")
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(Desktop(req, lambda *a: None).run())
    [args] = launched
    assert args[4:7] == ("--", "dry-run", "--pointer")  # after "--", the worker reads it as the target


@pytest.mark.parametrize(
    ("registered", "live", "autorun", "talk"),
    [
        (True, False, True, ("--talk", "2,32")),  # Ctrl + Space: RegisterHotKey's MOD_CONTROL and VK_SPACE
        (False, False, True, ()),  # another app holds the shortcut: it never records, so it is a key like any other
        (True, True, True, ()),  # Live voice takes no updates: the shortcut does nothing while it runs
        (True, False, False, ()),  # the update waits for review in the panel, which must not open over a running Drive
    ],
)
def test_the_talk_shortcut_reaches_the_worker_only_when_it_speaks_an_update(
    panel,
    monkeypatch,
    launched,  # noqa: F811
    registered,
    live,
    autorun,
    talk,
):
    import asyncio

    from engine import Desktop
    from main import TALK

    prefs = dict(model="anthropic:claude-sonnet-4-6", hotkey=True, binding="Ctrl + Space", autorun=autorun)
    for key, value in prefs.items():
        panel.prefs[key] = value
    panel.load()
    bound = []
    monkeypatch.setattr(panel, "testing", False)  # register as the app does, against a stand-in for Windows
    monkeypatch.setattr(panel.hotkeys, "register", lambda id, shortcut, act: bound.append(id) or registered)
    panel.register_shortcuts()
    monkeypatch.setattr(panel, "testing", True)
    assert TALK in bound
    requests = []
    monkeypatch.setattr(type(panel), "start", lambda self, job, status: requests.append(job.engine.req))
    panel.ask.setText("scroll down")
    panel.submit(live=live)
    [req] = requests
    assert req.talk == ("Ctrl + Space" if talk else "")
    if live:
        return
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(Desktop(req, lambda *a: None).run())
    [args] = launched
    assert args[: 4 + len(talk) + 1] == ("--speed", "normal", "--pointer", "standard", *talk, "--")


def test_an_unknown_talk_shortcut_is_refused():
    with pytest.raises(ValueError, match="talk shortcut"):
        Request("scroll down", DEMO, talk="Ctrl + Banana").validate()


@pytest.mark.parametrize(("speed", "pointer"), [("fast", "standard"), ("Careful", "standard"), ("normal", "loose")])
def test_an_unknown_speed_or_tolerance_is_refused(speed, pointer):
    with pytest.raises(ValueError, match="Safety"):
        Request("scroll down", DEMO, speed=speed, pointer=pointer).validate()


def test_the_safety_tab_explains_each_choice(app, panel):
    from settings.safety import POINTERS, SPEEDS, Safety

    tab = Safety(panel.prefs, panel.library)
    assert [tab.speed.itemText(i) for i in range(tab.speed.count())] == ["Careful", "Normal"]
    for name, words in POINTERS.items():
        tab.pointer.setCurrentText(name)
        assert tab.pointer_note.text() == words + " Used in Drive and Dry-run."
    tab.speed.setCurrentText("Careful")
    assert tab.speed_note.text() == SPEEDS["Careful"]
    assert isinstance(tab.countdown, QComboBox) and tab.countdown.currentData() == 59  # the default


def test_a_confirmation_counts_down_and_refuses_when_time_runs_out(app, panel):
    posted = []
    job = SimpleNamespace(
        cancelled=threading.Event(),
        post=lambda fn, *args: posted.append(args),
        engine=SimpleNamespace(session=SimpleNamespace(resolve=None)),
    )
    panel.job = job
    panel.prefs["countdown"] = 1
    shown = []
    QTimer.singleShot(50, lambda: shown.append(app.activeModalWidget().informativeText()))
    panel.confirm(job, {"summary": "send it", "confirm_id": "k1", "cmd_id": "c_1"})
    panel.job = None
    assert shown == ["Kitewake does not do it unless you choose Yes within 1 s."]
    assert posted == [("k1", False)]


def test_the_tray_shows_a_dot_and_names_what_runs(app, panel):
    tray = panel.tray
    idle = tray.icon().cacheKey()
    assert tray.toolTip() == "Kitewake"
    tray.set_talk("Ctrl + Space")
    assert tray.toolTip() == "Kitewake  ·  Hold Ctrl + Space to talk"
    panel.busy(True)
    assert tray.toolTip() == "Kitewake  ·  Working"
    assert tray.icon().cacheKey() == tray.busy_icon.cacheKey() != idle
    tray.set_busy(True, listening=True)
    assert tray.toolTip() == "Kitewake  ·  Listening"
    panel.busy(False)
    assert tray.icon().cacheKey() == idle
    assert tray.toolTip() == "Kitewake  ·  Hold Ctrl + Space to talk"


def test_settings_opens_from_the_tray_menu(app, panel):
    from settings import Settings

    opened = []

    def close():
        opened.append(app.activeModalWidget())
        opened[-1].reject()

    QTimer.singleShot(0, close)
    [action] = [a for a in panel.tray.contextMenu().actions() if a.text() == "Settings…"]
    action.trigger()
    assert len(opened) == 1 and isinstance(opened[0], Settings)


def test_sign_in_needs_the_installed_app(sign_in):
    assert startup.command() is None and not startup.enabled()
    with pytest.raises(OSError, match="installed or portable"):
        startup.enable(True)
    startup.enable(False)  # nothing to remove is fine
    assert not startup.enabled()


def test_the_installed_app_opens_at_sign_in_in_the_tray(app, panel, monkeypatch, sign_in):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"D:\Apps\Kitewake\Kitewake.exe")
    settings(app, panel, lambda dialog: field(dialog, "Open Kitewake in the tray when I sign in to Windows").click())
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sign_in) as key:
        value = winreg.QueryValueEx(key, "Kitewake")[0]
    assert value == r'"D:\Apps\Kitewake\Kitewake.exe" --tray'
    monkeypatch.setattr(sys, "executable", r"D:\Portable\Kitewake\Kitewake.exe")
    startup.refresh()  # a moved portable copy, launched once, opens at sign-in from where it is now
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sign_in) as key:
        assert winreg.QueryValueEx(key, "Kitewake")[0] == r'"D:\Portable\Kitewake\Kitewake.exe" --tray'
    settings(app, panel, lambda dialog: field(dialog, "Open Kitewake in the tray when I sign in to Windows").click())
    assert not startup.enabled()


def test_a_development_run_cannot_turn_sign_in_on(app, panel):
    from settings.personalize import Personalize

    tab = Personalize(panel.prefs, panel.library)
    box = tab.login
    assert not box.isChecked() and not box.isEnabled()
    assert "installed or portable" in box.toolTip()


def test_a_sign_in_launch_waits_in_the_tray(panel):
    panel.prefs["onboarding"] = "done"
    panel.launch(show=False)
    assert not panel.isVisible() and panel.wizard is None
    panel.prefs["onboarding"] = "share"
    panel.launch(show=False)  # an unfinished first run still comes forward
    assert panel.wizard and panel.wizard.isVisible()
    panel.wizard.close()
