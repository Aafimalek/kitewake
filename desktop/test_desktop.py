"""Offline desktop regressions. No microphone, keys, or physical input required."""

import asyncio
import os
import struct
from unittest.mock import patch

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


def test_no_silent_approval():
    async def check():
        events = []
        desktop = Desktop(Request("example"), lambda *args: events.append(args))
        # No writer installed. Sending approval to the worker fails this test.
        await desktop.send('{"type":"confirm.request","data":{"confirm_id":"abc"}}')
        assert events == [("confirm.request", {"confirm_id": "abc"})]

    asyncio.run(check())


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
