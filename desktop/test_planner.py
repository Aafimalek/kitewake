"""Repeated desktop jobs against an in-memory Codex app-server. No screen, real account, or model calls."""

import asyncio
import sys
import threading
import time

import pytest
from engine import Desktop, Request
from job import Job
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from freefall.providers import _store, chatgpt
from freefall.providers.base import Message


class Codex(chatgpt.Transport):
    def __init__(self):
        self.messages = asyncio.Queue()
        self.methods = []
        self.threads = []
        self.closed = threading.Event()
        self.signed_in = True
        self.tools = []

    async def send(self, msg):
        method = msg["method"]
        self.methods.append(method)
        if method == "initialized":
            return
        result = {}
        if method == "account/read":
            result["account"] = {"type": "chatgpt"} if self.signed_in else None
        if method == "mcpServerStatus/list":
            result["data"] = self.tools
        if method == "thread/start":
            self.threads.append(msg["params"])
            result["thread"] = {"id": str(len(self.threads))}
        if method == "turn/start":
            result["turn"] = {"id": "turn"}
        await self.messages.put({"id": msg["id"], "result": result})
        if method == "turn/start":
            await self.messages.put(
                {
                    "method": "turn/completed",
                    "params": {"threadId": msg["params"]["threadId"], "turn": {"status": "completed"}},
                }
            )

    async def recv(self):
        return await self.messages.get()

    async def close(self):
        self.closed.set()
        await self.messages.put(None)


@pytest.fixture
def servers(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))

    def transport(*_):
        opened.append(Codex())
        return opened[-1]

    async def plan(self):
        provider = chatgpt.ChatGPTProvider(self.req.model.split(":")[1], argv=["codex", "app-server"])
        await provider.warm()
        async for _ in provider.stream([Message("user", self.req.text)]):
            pass
        return "Done"

    monkeypatch.setattr(chatgpt, "ProcessTransport", transport)
    monkeypatch.setattr(Desktop, "connect", plan)
    # An installed Store Codex with the same locked-down command line, so a warm-up and a task share one process.
    monkeypatch.setattr(_store, "store_codex", lambda: "fixture")
    monkeypatch.setattr(
        chatgpt, "create", lambda model, config: chatgpt.ChatGPTProvider(model, argv=["codex", "app-server"])
    )
    yield opened
    Job.shutdown()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def panel(app, tmp_path, monkeypatch):
    """Open the panel with a planner. Its recordings open no microphone."""
    from main import Panel

    monkeypatch.setattr(Panel, "start", lambda self, job, status: None)
    opened = []

    def open_panel(model):
        panel = Panel(testing=True)
        panel.library.path = tmp_path / "library"
        panel.prefs["model"] = model
        panel.load()
        panel.testing = False  # like the speech preload, warming Codex skips test panels
        opened.append(panel)
        return panel

    yield open_panel
    for panel in opened:
        panel.deleteLater()


def hold_to_talk(panel):
    [mic] = [b for b in panel.findChildren(QPushButton) if b.accessibleName() == "Hold to talk"]
    QTest.mousePress(mic, Qt.LeftButton)


def show_to_type(panel):
    [show] = [a for a in panel.tray.menu.actions() if a.text() == "Show Kitewake"]
    show.trigger()


def until(condition, seconds=3):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def verified(servers):
    """A Codex process started and checked its account and tools."""
    return bool(servers) and "mcpServerStatus/list" in servers[0].methods


def stalled_start(monkeypatch, servers, gate):
    """The first Codex process answers nothing until gate is set."""
    send = Codex.send

    async def slow(self, msg):
        while self is servers[0] and not gate.is_set():
            await asyncio.sleep(0.01)
        await send(self, msg)

    monkeypatch.setattr(Codex, "send", slow)


def run_task(text="Describe this window"):
    job = Job(Request(text, model="chatgpt:default"))
    job.run()
    assert job.result == "Done"


def test_follow_up_reuses_only_the_verified_process_and_starts_a_fresh_conversation(servers):
    run_task()
    run_task("Summarize this page")
    assert len(servers) == 1
    [server] = servers
    assert server.methods.count("account/read") == server.methods.count("mcpServerStatus/list") == 2
    assert len(server.threads) == 2
    assert all(t["ephemeral"] and t["sandbox"] == "read-only" for t in server.threads)
    Job.shutdown()
    assert server.closed.is_set()


def test_a_signed_out_server_never_receives_the_next_task(servers):
    run_task()
    servers[0].signed_in = False
    run_task()
    assert servers[0].methods.count("account/read") == 2
    assert len(servers) == 2 and servers[0].closed.is_set()
    assert all(len(server.threads) == 1 for server in servers)


def test_codex_gives_the_planner_no_tool_and_no_mac_shortcuts(servers):
    run_task()
    [thread] = servers[0].threads[:1]
    assert "dynamicTools" not in thread
    assert "Mac" not in thread["baseInstructions"] and "cmd+" not in thread["baseInstructions"]


def test_a_local_command_neither_starts_nor_evicts_the_planner(servers, monkeypatch):
    run_task()
    original = Desktop.connect

    async def local(self):
        if self.req.instant_intent():
            return "Done"
        return await original(self)

    monkeypatch.setattr(Desktop, "connect", local)
    previous = list(servers[0].methods)
    run_task("open Notepad")
    assert len(servers) == 1 and previous == servers[0].methods
    assert not servers[0].closed.is_set()


def test_a_server_reporting_an_unexpected_tool_is_replaced_before_the_next_turn(servers):
    run_task()
    servers[0].tools.append({"name": "unexpected", "tools": ["run"]})
    run_task()
    assert servers[0].methods.count("mcpServerStatus/list") == 2
    assert len(servers) == 2 and servers[0].closed.is_set()
    assert all(len(server.threads) == 1 for server in servers)


def test_a_changed_codex_profile_retires_the_previous_connection(servers, tmp_path):
    run_task()
    assert not servers[0].closed.is_set()
    (tmp_path / "config.toml").write_text('model = "fixture"')
    run_task()
    assert len(servers) == 2 and servers[0].closed.is_set()


def test_an_idle_planner_releases_its_process(servers, monkeypatch):
    monkeypatch.setattr(Job, "idle_seconds", 0.1)
    run_task()
    assert not servers[0].closed.is_set()
    assert servers[0].closed.wait(3)


def test_quitting_during_idle_cleanup_waits_for_the_process_to_exit(servers, monkeypatch):
    started = threading.Event()
    close = Codex.close

    async def slow_close(self):
        started.set()
        await asyncio.sleep(0.1)
        await close(self)

    monkeypatch.setattr(Codex, "close", slow_close)
    monkeypatch.setattr(Job, "idle_seconds", 0.05)
    run_task()
    assert started.wait(3)
    Job.shutdown()
    assert servers[0].closed.is_set()


def test_stop_during_an_account_recheck_aborts_before_the_next_turn(servers, monkeypatch):
    run_task()
    checking = threading.Event()
    [client] = chatgpt._CLIENTS.values()
    pending = []
    send = Codex.send

    async def delayed(self, msg):
        if msg.get("method") == "account/read":
            checking.set()
            try:
                await asyncio.sleep(5)
            finally:
                pending.extend(client._pending.values())
        await send(self, msg)

    monkeypatch.setattr(Codex, "send", delayed)
    job = Job(Request("Second task", model="chatgpt:default"))
    job.start()
    try:
        assert checking.wait(3)
    finally:
        job.stop()
        assert job.wait(3000)
    assert job.result == "Stopped"
    assert servers[0].closed.is_set()
    assert len(servers[0].threads) == 1
    assert pending and all(f.cancelled() for f in pending)


@pytest.mark.parametrize("ask", [hold_to_talk, show_to_type])
def test_codex_starts_while_i_ask_and_the_task_reuses_that_process(servers, panel, ask):
    ask(panel("chatgpt:default"))
    until(lambda: verified(servers))
    # Only the start and its checks: nothing about the screen or a task reached Codex.
    # The model list, which says whether a done check can run, may still be on its way.
    checks = {"initialize", "initialized", "account/read", "mcpServerStatus/list"}
    assert checks <= set(servers[0].methods) <= checks | {"model/list"}
    run_task()
    assert len(servers) == 1 and len(servers[0].threads) == 1


def test_a_task_asked_for_while_codex_starts_waits_for_that_process(servers, panel, monkeypatch):
    monkeypatch.setattr(Job, "idle_seconds", 0.05)
    gate = threading.Event()
    stalled_start(monkeypatch, servers, gate)
    hold_to_talk(panel("chatgpt:default"))
    until(lambda: servers)

    async def plan(self):
        gate.set()  # Codex answers only once the task waits for it
        provider = chatgpt.ChatGPTProvider("default", argv=["codex", "app-server"])
        await provider.warm()
        await asyncio.sleep(0.3)  # longer than the idle time: the warm-up must not close Codex under the task
        async for _ in provider.stream([Message("user", self.req.text)]):
            pass
        return "Done"

    monkeypatch.setattr(Desktop, "connect", plan)
    run_task()
    assert len(servers) == 1 and len(servers[0].threads) == 1


def test_a_login_change_while_codex_starts_retires_that_process(servers, panel, monkeypatch, tmp_path):
    stalled_start(monkeypatch, servers, threading.Event())
    hold_to_talk(panel("chatgpt:default"))
    until(lambda: servers)
    (tmp_path / "auth.json").write_text("{}")
    run_task()
    assert len(servers) == 2 and servers[0].closed.wait(3)
    assert not servers[0].threads and len(servers[1].threads) == 1


def test_a_task_that_fails_while_codex_starts_still_leaves_codex_closed(servers, panel, monkeypatch):
    stalled_start(monkeypatch, servers, threading.Event())
    hold_to_talk(panel("chatgpt:default"))
    until(lambda: servers)

    async def fail(self):
        raise ValueError("No screen frame arrived.")

    monkeypatch.setattr(Desktop, "connect", fail)
    job = Job(Request("Describe this window", model="chatgpt:default"))
    job.run()
    assert job.result == "Failed"
    assert len(servers) == 1 and servers[0].closed.wait(3)


def test_codex_started_for_a_request_never_made_stops_after_the_idle_time(servers, panel, monkeypatch):
    monkeypatch.setattr(Job, "idle_seconds", 0.5)
    hold_to_talk(panel("chatgpt:default"))
    until(lambda: verified(servers))
    assert not servers[0].closed.wait(0.2)
    assert servers[0].closed.wait(3)


@pytest.mark.parametrize("ask", [hold_to_talk, show_to_type])
def test_another_planner_starts_no_codex(servers, panel, ask):
    ask(panel("ollama:test"))
    assert Job.planner is None and not servers


def test_kitewakes_own_reveals_start_no_codex(servers, panel):
    """Settings, the first-run window and the return after Drive show the panel without a request on its way."""
    panel("chatgpt:default").reveal()
    assert Job.planner is None and not servers


def test_a_saved_speed_applies_from_the_next_task_and_a_fresh_install_stays_balanced(panel, monkeypatch):
    from main import Panel

    sent = []
    monkeypatch.setattr(Panel, "start", lambda self, job, status: sent.append(job.engine.req))
    window = panel("chatgpt:default")
    window.testing = True
    for speed in ("", "Fast"):
        if speed:
            window.prefs["chatgpt_speed"] = speed
        window.ask.setText("Describe this window")
        window.submit()
    assert [(r.model, r.chatgpt_speed) for r in sent] == [("chatgpt:default", "balanced"), ("chatgpt:default", "fast")]
