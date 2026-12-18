"""Repeated desktop jobs against an in-memory Codex app-server. No screen, real account, or model calls."""

import asyncio
import threading

import pytest
from engine import Desktop, Request
from job import Job

from freefall.providers import chatgpt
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
    yield opened
    Job.shutdown()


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


def test_the_planner_tool_does_not_tell_windows_to_use_mac_shortcuts(servers):
    run_task()
    tool = servers[0].threads[0]["dynamicTools"][0]
    assert "Mac" not in tool["description"] and "cmd+" not in tool["description"]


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
