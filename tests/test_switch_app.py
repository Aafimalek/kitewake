"""Direct app switches run through the Windows open gate, without keyboard input."""

import asyncio

from brain_host import as_brain_host
from test_instant import ack, client, send, until

from freefall import instant
from freefall.commands import parse_line
from freefall.safety.gate import SafetyGate


def test_only_a_single_windows_app_request_switches_directly(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    for text, name in [
        ("Please switch to Notepad.", "Notepad"),
        ("Focus Brave!", "Brave"),
        ("switch to Microsoft Word", "Microsoft Word"),
        ("focus the Excel app", "Excel"),
    ]:
        intent = instant.match(text, platform="windows")
        assert intent, text
        lines = instant.plan(intent, 800, 600)
        assert lines == [f'open "@switch {name}"']
        assert SafetyGate(platform="windows").needs_risk_check(parse_line(lines[0]))
        assert instant.match(text, platform="macos") is None
    for text in (
        "switch to Brave and go to YouTube",
        "switch to the next tab",
        "switch to youtube.com",
        "focus on the address bar",
        "focus --extra",
        "focus https://example.org",
    ):
        assert instant.match(text, platform="windows") is None, text


def test_a_missing_window_stops_the_switch_without_a_launch_or_planner_retry(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def run():
        async with client("drive", decider="local") as (ws, session):
            await send(ws, "input.text.append", text="switch to Notepad")
            command = (await until(ws, "computer.commands"))["cmds"][0]
            assert command["line"] == 'open "@switch Notepad"'
            await ack(ws, command, ok=False, error="switch_not_found: no matching window")
            assert "no matching window" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(session.job, 3)
            assert session.stopped

    asyncio.run(asyncio.wait_for(run(), 6))
