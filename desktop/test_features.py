"""Windows desktop feature tests. Never request real capture or model access."""

import asyncio
import json
import sys

import pytest
from engine import Desktop, Request
from library import Library
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


def test_protected_data_and_history_consent(tmp_path):
    path = tmp_path / "data"
    first = Library(path)
    first.notes = {"*": "Always ask", "notepad": "Use monospace"}
    first.routines = [
        dict(
            name="Example",
            plan=dict(
                request="Open file", target="Notepad", steps=[dict(action="press", role="AXButton", label="Open")]
            ),
        )
    ]
    first.history.append(["17:41", "Done", "private log", "prompt"])
    first.save()
    assert b"Always ask" not in path.read_bytes()
    second = Library(path)
    second.load()
    assert second.history == []
    assert second.memory("") == "Always ask"
    assert second.memory("NOTEPAD") == "Always ask\nUse monospace"
    assert second.routines == first.routines
    first.remember = True
    first.save()
    assert b"private log" not in path.read_bytes()
    second.load()
    assert second.history == first.history
    second.remember = False
    second.save()
    first.load()
    assert first.history == []
    path.write_bytes(b"corrupt")
    first = Library(path)
    first.load()
    assert first.unavailable
    with pytest.raises(ValueError):
        first.save()
    assert path.read_bytes() == b"corrupt"


def test_ink_painting_and_erase(app):
    from ink import Ink

    ink = Ink()
    region = (0, 0, 480, 300, 480, 300)
    try:
        for verb, args in [
            ("box", dict(x=10, y=12, w=25, h=60)),
            ("highlight", dict(x=20, y=20, w=20, h=10)),
            ("circle", dict(x=40, y=50, r=12)),
            ("arrow", dict(x1=10, y1=200, x2=80, y2=80)),
            ("marker", dict(x=14, y=27, moves=[[5, 8], [10, 6]])),
            ("stroke", dict(pts=[[111, 123], [150, 155]])),
            ("step", dict(n=1, x=48, y=40)),
            ("answer", dict(text="Pick Open")),
            ("ellipse", dict(element=dict(x=40, y=80, w=28, h=35))),
        ]:
            assert ink.draw(region, verb, dict(args, id=verb, keep=True))
        assert ink.draw(region, "erase", dict(id="step"))
        assert len(ink.marks) == 8
        assert not ink.grab().isNull()
        ink.draw(region, "erase", dict(x=0, y=0, w=480, h=300))
        assert not ink.marks
        assert ink.draw(region, "label", dict(x=10, y=10, text="hello"), ttl=-1)
        ink.tick()
        assert not ink.isVisible()
    finally:
        ink.clear()
        ink.deleteLater()


def test_setup_scope_and_theme(app, tmp_path):
    from main import Panel
    from PySide6.QtWidgets import QPlainTextEdit
    from settings import Settings
    from test_prefs import field
    from widgets import theme

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    dlg = Settings(panel, panel.prefs, panel.library)
    assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == [
        "Models",
        "Voice",
        "Personalize",
        "Companion",
        "Safety",
        "Memory",
        "Setup",
    ]
    dlg.findChild(QPlainTextEdit).setPlainText("Hello")
    field(dlg, "Planner").setCurrentText("ollama:test")
    field(dlg, "Appearance").setCurrentText("Dark")
    dlg.save()
    assert panel.library.memory("") == "Hello"
    assert panel.prefs["model"] == "ollama:test"
    theme("Dark")
    assert not panel.grab().isNull()
    panel.planner = "ollama:test"
    panel.busy(False)
    panel.update_scope()
    assert panel.display.currentData()
    assert not panel.display.isHidden()
    panel.target.setCurrentText("Notepad.exe")
    assert panel.target.target() == "Notepad" and panel.display.isHidden()
    assert not panel.group.buttons()[-1].isEnabled()
    panel.deleteLater()


def test_desktop_routes_only_graphics_to_gui():
    events = []
    desk = Desktop(Request("sample"), lambda *a: events.append(a))

    async def check():
        for payload in [dict(drawing=dict(shape="clear", params={})), dict(image=dict(png=""))]:
            await desk.send(json.dumps({"type": "computer.commands", "data": {"cmds": [payload]}}))

    asyncio.run(check())
    assert [e[0] for e in events] == ["desktop.draw", "desktop.copy"]


def test_store_discovery_ignores_path(monkeypatch, tmp_path):
    from engine import Config

    from freefall.providers import chatgpt

    path = tmp_path / "codex.exe"
    path.write_bytes(b"")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("FREEFALL_CODEX_BIN", str(path))
    cli = chatgpt.find_codex(Config(codex_bin="windows-store"))
    assert cli is None or (
        "WindowsApps\\OpenAI.Codex_" in cli and cli.endswith("__2p2nqsd0c76g0\\app\\resources\\codex.exe")
    )
    env = chatgpt.child_env(cli or "test.exe", {"OPENAI_API_KEY": "fake", "PATH": str(tmp_path)})
    assert "OPENAI_API_KEY" not in env and str(tmp_path) not in env["PATH"]


def test_disconnected_mic_refused(monkeypatch):
    from job import Job

    monkeypatch.setattr("job.input_devices", lambda _: {})
    with pytest.raises(ValueError, match="disconnected"):
        asyncio.run(Job(Request("Speech", microphone="missing"), "Windows offline").record())


def test_scope_boundaries():
    with pytest.raises(ValueError):
        Request("test", "ollama:example", target="Notepad", screen="0,0,800,600").validate()
    with pytest.raises(ValueError):
        Request("demo", memory="example").validate()
    with pytest.raises(ValueError):
        Request("test", "ollama:example", memory="x" * 2001).validate()


@pytest.mark.parametrize("rate", [44100, 48000])
def test_live_audio_round_trip(monkeypatch, rate):
    from types import SimpleNamespace

    import sounddevice as sd

    async def exercise():
        events = []
        desk = Desktop(
            Request("sample", "ollama:fixture", live="openai-realtime:gpt-realtime"),
            lambda *event: events.append(event),
        )
        samples = []

        async def start(provider, speak):
            assert speak

        desk.session = SimpleNamespace(live_start=start, live=SimpleNamespace(feed_audio=samples.append))

        class Audio:
            def __init__(self, **options):
                assert options["samplerate"] == rate
                self.callback = options["callback"]

            def __enter__(self):
                packet = bytearray(rate // 10)
                if self.callback.__name__ == "play":
                    self.callback(packet, rate // 20, None, None)
                    assert not any(packet)
                    desk.playback.extend(b"\x00\x10" * 1200)
                    self.callback(packet, rate // 20, None, None)
                    assert any(packet)
                    desk.finished.set()
                else:
                    self.callback(packet, rate // 20, None, None)
                return self

            def __exit__(self, *args):
                return False

        monkeypatch.setattr(sd, "query_devices", lambda *a, **kw: {"default_samplerate": rate})
        monkeypatch.setattr(sd, "RawInputStream", Audio)
        monkeypatch.setattr(sd, "RawOutputStream", Audio)
        await asyncio.wait_for(desk.listen(), 2)
        await asyncio.sleep(0)
        assert not events
        assert samples == [bytes(2400)]

    asyncio.run(exercise())


def test_routine_rejects_wrong_scope_before_launch():
    plan = dict(request="Open file", target="Notepad", steps=[dict(action="press", role="button", label="Open")])
    rows = ({"name": "open file", "plan": plan},)
    for target in ("", "other"):
        with pytest.raises(ValueError, match="private app"):
            Request("run open file", "ollama:fixture", target=target, routines=rows).validate()
    with pytest.raises(ValueError, match="no longer"):
        Request("run missing", "ollama:fixture", target="Notepad", routines=rows, routine_only=True).validate()
    Request("run open file", "ollama:fixture", target="Notepad", routines=rows, routine_only=True).validate()


def answer_next_question(app, choice):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    def answer():
        if isinstance(box := app.activeModalWidget(), QMessageBox):
            box.button(choice).click()

    QTimer.singleShot(0, answer)


def test_clear_all_history_when_search_hides_every_row(app, tmp_path):
    from history import show_history
    from main import Panel
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QLineEdit, QMessageBox, QPushButton

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    panel.history[:] = [["17:41", "Done", "first log", "open notepad"], ["17:42", "Done", "second log", "open paint"]]

    def clear_all():
        dialog = app.activeModalWidget()
        try:
            dialog.findChild(QLineEdit).setText("no task matches this")
            answer_next_question(app, QMessageBox.Yes)
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Clear all").click()
        finally:
            dialog.reject()

    QTimer.singleShot(0, clear_all)
    try:
        show_history(panel)
        assert panel.history == []
    finally:
        panel.deleteLater()


def test_every_window_is_hidden_from_capture(app, monkeypatch, tmp_path):
    import ctypes
    import threading
    from types import SimpleNamespace

    from history import show_history
    from main import Panel
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QPushButton

    excluded = set()

    def set_affinity(hwnd, affinity):
        if affinity == 0x11:  # WDA_EXCLUDEFROMCAPTURE
            excluded.add(hwnd.value)
        return 1

    monkeypatch.setattr(ctypes.windll.user32, "SetWindowDisplayAffinity", set_affinity)
    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    shown = []

    def check(window):
        shown.append((window.windowTitle(), int(window.winId()) in excluded))

    def close_next_dialog(then=None):
        def close():
            dialog = app.activeModalWidget()
            check(dialog)
            if then:
                then(dialog)
            dialog.reject()

        QTimer.singleShot(0, close)

    def delete_entry(history):
        close_next_dialog()
        next(b for b in history.findChildren(QPushButton) if b.text() == "Delete").click()

    try:
        close_next_dialog()
        panel.show_about()
        panel.candidate = {"request": "open file"}
        close_next_dialog()
        panel.save_routine()
        panel.history[:] = [["17:41", "Done", "log", "open notepad"]]
        close_next_dialog(delete_entry)
        show_history(panel)
        panel.library.unavailable = True
        close_next_dialog()
        panel.persist()
        close_next_dialog()
        panel.configure()
        session = SimpleNamespace(resolve=lambda *args: None)
        panel.job = SimpleNamespace(
            cancelled=threading.Event(), post=lambda *args: None, engine=SimpleNamespace(session=session)
        )
        close_next_dialog()
        panel.event_received("confirm.request", {"confirm_id": "a", "summary": "press enter"})
        panel.job = None
        for overlay in (panel.ink, panel.companion.kite, panel.companion.pill):
            overlay.show()
            check(overlay)
            overlay.hide()
        assert len(shown) == 10
        assert [title for title, hidden in shown if not hidden] == []
    finally:
        panel.deleteLater()


def test_stop_closes_every_open_confirmation(app):
    import threading
    from types import SimpleNamespace

    from main import Panel
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    panel = Panel(testing=True)
    replies = []
    session = SimpleNamespace(
        resolve=lambda key, approved: replies.append((key, approved)), draw_event=lambda event: None
    )
    job = SimpleNamespace(cancelled=threading.Event(), engine=SimpleNamespace(session=session))
    job.post = lambda fn, *args: fn(*args)
    job.stop = job.cancelled.set
    left_open = []

    def close_leftovers():
        if isinstance(box := app.activeModalWidget(), QMessageBox):
            left_open.append(box.text())
            box.reject()

    def ask_again():
        # A Live barge-in drops the brain's pending confirmation, and the agent asks again.
        QTimer.singleShot(0, panel.cancel)
        panel.event_received("confirm.request", {"confirm_id": "b", "summary": "press delete"})
        QTimer.singleShot(0, close_leftovers)

    try:
        panel.job = job
        QTimer.singleShot(0, ask_again)
        panel.event_received("confirm.request", {"confirm_id": "a", "summary": "press enter"})
        assert job.cancelled.is_set()
        assert left_open == []
        assert replies == []
    finally:
        panel.job = None
        panel.deleteLater()


@pytest.mark.parametrize(("choice", "dark"), [("System", True), ("Light", False)])
def test_theme_follows_windows_only_for_system(app, choice, dark):
    from PySide6.QtCore import Qt
    from widgets import theme

    theme(choice)
    try:
        dark_styles = []
        for scheme in (Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
            app.styleHints().colorSchemeChanged.emit(scheme)  # Windows switched its app mode
            dark_styles.append("#24262e" in app.styleSheet())  # the dark panel background
        assert dark_styles == [False, dark]
    finally:
        theme("Light")


@pytest.fixture
def launch(monkeypatch):
    """Launch as a made-up Windows user, so no test ever reaches the user's real Kitewake."""
    import uuid

    user = "test-" + uuid.uuid4().hex
    for name in ("LOGNAME", "USER", "LNAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("USERNAME", user)
    monkeypatch.setattr(sys, "argv", ["main.py"])
    return "Kitewake." + user


def test_second_launch_hands_off_to_the_running_copy(app, launch):
    import ctypes

    from main import main
    from PySide6.QtNetwork import QLocalServer

    # What a running Kitewake holds for this user: its session mutex and its pipe.
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\" + launch)
    running = QLocalServer()
    running.listen(launch)
    try:
        assert main() == 0  # no second panel or tray icon
        assert running.waitForNewConnection(5000)[0]
    finally:
        running.close()


def test_running_copy_comes_forward_when_launched_again(app, launch):
    from main import Panel, main, running_copy
    from PySide6.QtCore import QDeadlineTimer

    panel = Panel(testing=True)  # hidden in the tray
    try:
        assert not running_copy(launch)
        panel.answer_launches(launch)
        assert main() == 0
        deadline = QDeadlineTimer(5000)
        while not panel.isVisible() and not deadline.hasExpired():
            app.processEvents()
        assert panel.isVisible()
    finally:
        panel.hide()
        panel.deleteLater()


def test_product_name_and_attribution(app):
    from main import Panel
    from prefs import saved
    from PySide6.QtWidgets import QLabel

    panel = Panel(testing=True)
    try:
        assert panel.windowTitle() == panel.tray.toolTip() == "Kitewake"
        assert "About Kitewake" in [a.text() for a in panel.tray.contextMenu().actions()]
        assert saved().store.organizationName() == "FreefallWindows"
        about = panel.about_dialog()
        words = " ".join(label.text() for label in about.findChildren(QLabel))
        assert "Freefall contributors" in words
        assert "https://github.com/walidboulanouar/freefall" in words
        assert "MIT" in words
    finally:
        panel.deleteLater()
