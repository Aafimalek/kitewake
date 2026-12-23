"""Offline desktop regressions. No microphone, keys, or physical input required."""

import asyncio
import json
import os
import struct
import sys
from unittest.mock import AsyncMock, Mock, patch

import pytest
from engine import Desktop, Request, keys, packet, worker_path


@pytest.mark.parametrize(
    "request_args",
    [
        {"mode": "background"},
        {"mode": "drive"},
        {"mode": "guide"},
        {"target": "notepad"},
        {"decision": "openai:gpt-6-luna"},
        {"live": "gemini-live:gemini-live-1"},
        {"model": "ollama:test", "mode": "background"},
        {"model": "fake:custom"},
        {"model": "openai:test\nmisleading notice"},
        {"model": "ollama:"},
    ],
)
def test_refuse_bad_scope(request_args):
    with pytest.raises(ValueError):
        Request("demo", **request_args).validate()


def test_keys_only_during_run(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "original")
    with patch("engine.credential", return_value="temporary"), pytest.raises(RuntimeError):
        with keys("openai:a", "openai-realtime:b"):
            assert os.environ["OPENAI_API_KEY"] == "temporary"
            raise RuntimeError()
    assert os.environ["OPENAI_API_KEY"] == "original"


def test_protocol():
    async def check():
        stream = asyncio.StreamReader()
        stream.feed_data(struct.pack("<cI", b"B", 2) + b"\n\0" + struct.pack("<cI", b"J", 2) + b"{}")
        assert await packet(stream) == b"\n\0"
        assert await packet(stream) == "{}"
        stream.feed_data(struct.pack("<cI", b"B", 2**31))
        with pytest.raises(ValueError):
            await packet(stream)

    asyncio.run(check())


@pytest.mark.parametrize("text", ["open Brave open youtube.com", "describe this screen"])
def test_only_planned_tasks_start_codex_and_the_first_turn_reuses_it(text, monkeypatch):
    from freefall.providers import _store, chatgpt

    warmed = []
    reading = asyncio.Event()

    async def warm(provider):
        warmed.append(provider)

    monkeypatch.setattr(chatgpt.ChatGPTProvider, "warm", warm)
    monkeypatch.setattr(_store, "store_codex", lambda: "fixture")

    async def check():
        class Pipe(asyncio.StreamReader):
            async def readexactly(self, n):
                reading.set()
                return await super().readexactly(n)

        worker = Mock(stdin=Mock(drain=AsyncMock()), stdout=Pipe(), communicate=AsyncMock())
        monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=worker))
        desktop = Desktop(Request(text, model="chatgpt:default"), lambda *_: None)
        run = asyncio.create_task(desktop.run())
        try:
            await asyncio.wait_for(reading.wait(), 2)
            before_capture = warmed.copy()
            event = json.dumps({"type": "session.create", "data": {"mode": "dry-run"}}).encode()
            worker.stdout.feed_data(struct.pack("<cI", b"J", len(event)) + event)
            await asyncio.wait_for(desktop.approved.wait(), 2)
            if desktop.session.warming:
                await desktop.session.warming
            if text.startswith("open"):
                assert not warmed
            else:
                assert before_capture == [desktop.session.brain().provider]
        finally:
            desktop.finished.set()
            await run

    asyncio.run(check())


def test_the_speed_reaches_the_chatgpt_planner_and_its_notices_reach_the_panel(monkeypatch):
    from freefall.providers import _store

    monkeypatch.setattr(_store, "store_codex", lambda: "fixture")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=OSError("no worker")))
    events = []
    request = Request("Describe this window", model="chatgpt:default", chatgpt_speed="fastest")
    desktop = Desktop(request, lambda *event: events.append(event))
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(desktop.run())
    provider = desktop.session.brain().provider
    assert provider.speed == "fastest"
    provider.on_notice("Codex refused the priority tier.")
    assert events == [("notice", "Codex refused the priority tier.")]


@pytest.mark.parametrize("model", ["chatgpt:default", "ollama:test"])
def test_a_damaged_stored_speed_runs_the_task_at_balanced(monkeypatch, model):
    from freefall.providers import _store

    monkeypatch.setattr(_store, "store_codex", lambda: "fixture")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=OSError("no worker")))
    desktop = Desktop(Request("Describe this window", model=model, chatgpt_speed="warp"), lambda *_: None)
    with pytest.raises(OSError, match="no worker"):  # past validation, up to the worker
        asyncio.run(desktop.run())
    assert desktop.session.cfg.codex_speed == "balanced"


@pytest.mark.parametrize(
    ("access", "model", "asks"),
    [
        ("Ask every time", "ollama:fixture", True),
        ("All tasks", "ollama:fixture", False),
        ("Ask every time", "fake:demo", False),
    ],
)
def test_the_panel_hears_when_the_worker_asks_to_allow_the_task(monkeypatch, access, model, asks):
    from engine import ASKING

    async def check():
        events = []
        stdout = asyncio.StreamReader()
        stdout.feed_eof()  # No in the box: the worker ends
        worker = Mock(stdin=Mock(drain=AsyncMock()), stdout=stdout, communicate=AsyncMock())
        worker.stderr.read = AsyncMock(return_value=b"Permission declined.")
        monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=worker))
        request = Request("scroll down", model, task_access=access)
        with pytest.raises(RuntimeError, match="Permission declined"):
            await Desktop(request, lambda *args: events.append(args)).run()
        return ("status", ASKING) in events

    assert asyncio.run(check()) is asks


def test_the_worker_gets_the_folders_windows_needs_and_no_secret(monkeypatch):
    """Without SystemDrive, Windows made a folder named "%SystemDrive%" beside Kitewake.exe."""
    started = AsyncMock(side_effect=OSError("no worker"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", started)
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(Desktop(Request("scroll down", "ollama:fixture"), lambda *_: None).run())
    env = {k.upper(): v for k, v in started.call_args.kwargs["env"].items()}
    assert {"SYSTEMDRIVE", "PROGRAMDATA", "SYSTEMROOT"} <= env.keys() and "OPENAI_API_KEY" not in env


@pytest.mark.parametrize(
    ("code", "logged"),
    [
        ("max_turns", "drive task Failed (max_turns: Stopped after 6 turns)"),
        ("instant", "drive task Failed (instant)"),  # its message quotes the request
        ("a_new_code", "drive task Failed (a_new_code)"),
    ],
)
def test_the_log_says_why_a_task_failed(monkeypatch, code, logged):
    """A task that the brain ended was logged as Failed and nothing else."""
    from job import Job

    job, lines = Job(Request("scroll down", "ollama:fixture", mode="drive")), []

    async def run():
        event = {"type": "error", "data": {"code": code, "message": "Stopped after 6 turns"}}
        await job.engine.send(json.dumps(event))
        return "Failed"

    monkeypatch.setattr(job.engine, "run", run)
    monkeypatch.setattr("job.log.info", lambda text, *args: lines.append(text % args))
    job.run()
    assert lines == [logged]


@pytest.mark.parametrize(
    ("error", "shown"),
    [(RuntimeError("Permission declined."), "Permission declined."), (OSError("disk full"), "OSError: disk full")],
)
def test_the_user_reads_kitewakes_own_errors_without_a_class_name(monkeypatch, error, shown):
    from job import Job

    job, seen, logged = Job(Request("scroll down", "ollama:fixture", mode="drive")), [], []
    job.event.connect(lambda kind, data: seen.append((kind, data["message"])))
    monkeypatch.setattr(job.engine, "run", AsyncMock(side_effect=error))
    monkeypatch.setattr("job.log.error", lambda text, *args: logged.append(text % args))
    job.run()
    assert seen == [("error", shown)]
    assert logged == [f"drive task failed: {type(error).__name__}: {error}"]


def test_the_spoken_click_uses_the_release_point_on_the_selected_display(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=OSError("no worker")))
    desktop = Desktop(Request("click", model="ollama:test", point=(-500, 400)), lambda *_: None)
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(desktop.run())
    frame = SimpleNamespace(meta={"region": [-1000, 0, 1000, 800]}, width=500, height=400)
    assert desktop.session.pointer_px(frame) == (250, 200)
    frame.meta["region"][0] = 0
    assert desktop.session.pointer_px(frame) is None


@pytest.mark.parametrize(("live", "pausable"), [("", True), ("openai-realtime:gpt-realtime", False)])
def test_a_task_lets_a_takeover_pause_it_and_live_does_not(live, pausable):
    """The worker's session.create gains `pause` (Session.pause): a takeover then waits for Resume, not a stop."""
    from freefall.config import Config
    from freefall.server.session import Session

    async def check():
        events = []
        desktop = Desktop(Request("example", "ollama:fixture", live=live), lambda *args: events.append(args))
        desktop.session = Session(Config(provider="ollama:fixture"), desktop)
        desktop.approved = asyncio.Event()
        desktop.writer = Mock(drain=AsyncMock())
        stream = asyncio.StreamReader()
        event = json.dumps({"type": "session.create", "data": {"mode": "dry-run"}}).encode()
        stream.feed_data(struct.pack("<cI", b"J", len(event)) + event)
        stream.feed_eof()
        with pytest.raises(asyncio.IncompleteReadError):
            await desktop.receive(stream)
        assert ("computer.label.updated", {"label": "Listening", "paused": False}) in events
        return "pause" in desktop.session.capabilities

    assert asyncio.run(check()) is pausable


def test_only_a_task_the_user_took_over_is_paused_for_the_panel():
    """The brain says Paused after a stop too. The panel learns which one it is; the worker gets the label as is."""
    from types import SimpleNamespace

    from freefall.brain.loop import RunState
    from freefall.config import Config
    from freefall.server.session import Session

    async def check():
        events = []
        desktop = Desktop(Request("example"), lambda *args: events.append(args))
        desktop.writer = Mock(drain=AsyncMock())
        desktop.session = Session(Config(), desktop)
        label = json.dumps({"type": "computer.label.updated", "data": {"label": "Paused"}})
        await desktop.send(label)  # after a stop: no task runs
        desktop.session.planning = SimpleNamespace(state=RunState.PAUSED)
        await desktop.send(label)
        assert [data["paused"] for _, data in events] == [False, True]
        assert [c.args[0] for c in desktop.writer.write.call_args_list] == [(label + "\n").encode()] * 2

    asyncio.run(check())


def test_no_silent_approval():
    async def check():
        events = []
        desktop = Desktop(Request("example"), lambda *args: events.append(args))
        # No writer installed. Sending approval to the worker fails this test.
        await desktop.send('{"type":"confirm.request","data":{"confirm_id":"abc"}}')
        assert events == [("confirm.request", {"confirm_id": "abc"})]

    asyncio.run(check())


@pytest.mark.parametrize(("code", "crashed"), [(0xC0000005, True), (0, False)])
def test_a_worker_that_dies_without_a_word_fails_the_task(monkeypatch, code, crashed):
    """Killed, or crashed. Before, the task ended as Stopped, as if the user had stopped it, and gave no reason."""
    from job import Job

    spawn = asyncio.create_subprocess_exec

    async def dies(*args, **kwargs):
        return await spawn(sys.executable, "-c", f"import os; os._exit({code} - (1 << 32) * ({code} >> 31))", **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", dies)
    job = Job(Request("scroll down", "ollama:fixture"))
    errors = []
    job.event.connect(lambda kind, data: errors.append(data["message"]) if kind == "error" else None)
    job.run()
    assert job.result == ("Failed" if crashed else "Stopped")
    assert [("worker process ended" in error, "0xc0000005" in error) for error in errors] == [(True, True)] * crashed


LEAVE = """
import asyncio, sys
from engine import Desktop, Request
from job import Job
from PySide6.QtCore import QCoreApplication, QTimer

async def connect(self):
    try:
        await asyncio.sleep(60)
    finally:
        {ending}
        print("worker closed", flush=True)

Desktop.connect = connect
app = QCoreApplication([])
app.aboutToQuit.connect(Job.shutdown)
job = Job(Request("scroll down", "ollama:fixture"))
Job.leaving_ms = {leaving}
job.started.connect(lambda: QTimer.singleShot(50, app.quit))
job.start()
sys.exit(app.exec())
"""


@pytest.mark.parametrize(
    ("ending", "leaving", "code", "said"),
    [("await asyncio.sleep(0.1)", 30_000, 0, "worker closed"), ("await asyncio.sleep(60)", 50, 1, "")],
)
def test_signing_out_during_a_task_ends_it_instead_of_crashing(ending, leaving, code, said):
    """Windows ends the app without Quit, so nothing stopped the task. Its process must not abort (0xC0000409)."""
    import subprocess

    script = LEAVE.format(ending=ending, leaving=leaving)
    env = os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout.strip()) == (code, said), done.stderr


@pytest.mark.skipif(not worker_path().exists(), reason="build the Rust worker first")
def test_demo():
    events = []
    demo = Desktop(Request("Demo"), lambda *args: events.append(args))
    assert asyncio.run(asyncio.wait_for(demo.run(), 15)) == "Done"
    assert demo.session.platform == "windows"
    assert demo.session.mode == "dry-run"
    commands = [cmd for kind, data in events if kind == "computer.commands" for cmd in data["cmds"]]
    assert [cmd["line"].split()[0] for cmd in commands] == ["say", "move", "click", "type", "done"]
    assert all(cmd["mode"] == "dry-run" for cmd in commands)
    assert demo.writer.is_closing()


@pytest.mark.skipif(not worker_path().exists(), reason="build the Rust worker first")
def test_failed_task_reports_failed(monkeypatch):
    from freefall.providers.fake import FakeProvider
    from freefall.server import session

    class Unavailable(FakeProvider):
        async def stream(self, *args, **kwargs):
            raise RuntimeError("model unavailable")
            yield

    monkeypatch.setattr(session, "get_provider", lambda *a, **kw: Unavailable("demo"))
    events = []
    demo = Desktop(Request("Demo"), lambda *args: events.append(args))
    assert asyncio.run(asyncio.wait_for(demo.run(), 15)) == "Failed"
    assert [kind for kind, _ in events].count("error") == 1


@pytest.mark.skipif(not worker_path().exists(), reason="build the Rust worker first")
@pytest.mark.parametrize("through_job", [True, False])
def test_esc_twice_reports_stopped(monkeypatch, through_job):
    from job import Job

    from freefall.providers.fake import FakeProvider
    from freefall.server import session

    monkeypatch.setattr(session, "get_provider", lambda *a, **kw: FakeProvider("demo", first_token_s=30))
    job = Job(Request("Demo"))
    events = []
    # The worker sends this when the user presses Esc twice.
    escape = json.dumps({"type": "computer.input.nack", "data": {"scope": "escape"}})

    def received(kind, data):
        events.append(kind)
        if kind == "task.updated" and data["state"] not in ("done", "stopped") and events.count(kind) == 1:
            asyncio.get_running_loop().create_task(job.engine.session.receive(escape))

    job.event.connect(received)
    if through_job:
        job.run()  # on this thread, so the model is still thinking when Esc arrives
        assert job.result == "Stopped"
    else:
        assert asyncio.run(asyncio.wait_for(job.engine.run(), 15)) == "Stopped"
    assert "error" not in events


@pytest.mark.parametrize(
    ("events", "result"),
    [
        ([("live.state", {"on": False, "provider": "openai", "error": "live session closed"})], "Failed"),
        ([("live.state", {"on": False, "provider": "openai"})], "Stopped"),
        # A delegated task can fail while Live keeps running. Ending Live is still a stop.
        ([("error", {"message": "Task failed"}), ("live.state", {"on": False, "provider": "openai"})], "Stopped"),
    ],
)
def test_live_session_result(events, result):
    desktop = Desktop(Request("", "ollama:fixture", live="openai-realtime:gpt-realtime"), lambda *args: None)

    async def check():
        for kind, data in events:
            await desktop.send(json.dumps({"type": kind, "data": data}))

    asyncio.run(check())
    assert desktop.finished.is_set() and desktop.result == result


def test_live_that_cannot_start_reports_failed():
    from types import SimpleNamespace

    async def unavailable(provider, speak):
        raise RuntimeError("Live provider unavailable")

    events = []
    desktop = Desktop(
        Request("", "ollama:fixture", live="openai-realtime:gpt-realtime"), lambda *args: events.append(args)
    )
    desktop.session = SimpleNamespace(live_start=unavailable)
    asyncio.run(asyncio.wait_for(desktop.listen(), 2))
    assert events == [("error", {"message": "Live provider unavailable"})]
    assert desktop.finished.is_set() and desktop.result == "Failed"
