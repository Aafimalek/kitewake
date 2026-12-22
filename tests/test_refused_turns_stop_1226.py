"""public #1226 (reported by @PrathameshKulkarni2k4): on Windows, Background
mode bound to Notepad planned its steps, then stopped with "max_turns:
Stopped after 6 turns without finishing", raising max_turns changed nothing,
and the client printed no command results.

A planner that opens Notepad with `press win+r` writes a system shortcut,
which Background mode refuses in the brain: the line and the rest of its turn
never reach the client. A refused line was never recorded as an action, so the
repeat guard saw an empty turn every time and the run used up every turn. Now
a run whose every line was refused for REFUSED_TURNS_LIMIT turns in a row
stops as stuck, with a reason that says nothing ran.

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio
import json

import pytest
from brain_host import as_brain_host
from test_background_recovery import planner, refuse
from test_pause_resume import take_over
from test_server import ack, client, send, until
from test_steer import capture

from freefall.brain.loop import REFUSED_TURNS_LIMIT
from freefall.providers.fake import FakeProvider

OPEN_NOTEPAD = ["press win+r", 'type "notepad"', "press enter", 'type "hello"']


def test_a_planner_that_only_writes_refused_lines_stops_early(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [OPEN_NOTEPAD] * 12, seen)
    sent = []

    async def run():
        async with client("background", platform="windows", target_app="Notepad", capture="app") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 12
            await send(ws, "input.text.append", text="open Notepad and type hello")
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if msg["type"] == "computer.commands":
                    sent.extend(msg["data"]["cmds"])
                if msg["type"] == "error":
                    error = msg["data"]
                if msg["type"] == "task.updated" and msg["data"]["state"] != "active":
                    return error, msg["data"]

    error, task = asyncio.run(run())
    assert sent == []  # nothing was ever sent to the client
    assert len(seen) == REFUSED_TURNS_LIMIT < 12
    assert error["code"] == "stuck"
    assert "refused" in error["message"] and "nothing ran" in error["message"]
    assert "notepad" not in error["message"].lower()  # no model text in the reason
    assert task["state"] == "stopped"


def test_a_turn_that_runs_a_line_resets_the_count(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    seen = []
    refused = ["press win+r"]
    planner(monkeypatch, [refused, refused, ["click 10 10"]] + [refused] * 9, seen)

    async def run():
        async with client("background", platform="windows", target_app="Notepad", capture="app") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 12
            await send(ws, "input.text.append", text="write a note in Notepad")
            click = (await until(ws, "computer.commands"))["cmds"][0]
            assert click["line"] == "click 10 10"
            await ack(ws, click)
            while True:  # the click's turn waits for the screen to settle first
                msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
                if msg["type"] == "error":
                    return msg["data"]

    error = asyncio.run(run())
    # Two refused turns, a turn that ran a click, then the limit counted afresh.
    assert len(seen) == 3 + REFUSED_TURNS_LIMIT
    assert error["code"] == "stuck"


def test_an_update_from_the_user_resets_the_count(monkeypatch):
    """Kitewake: the user can update a running task (Brain.steer). The planner
    gets the full limit again to act on the update."""
    as_brain_host(monkeypatch, "windows")
    calls = []

    async def run():
        async with client("background", platform="windows", target_app="Notepad", capture="app") as (ws, s):

            class Planner(FakeProvider):
                async def stream(self, *a, **kw):
                    calls.append(1)
                    if len(calls) == REFUSED_TURNS_LIMIT:
                        s.steer("use the open window")  # this turn's lines are dropped
                    yield "press win+r\n"

            monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 12
            await send(ws, "input.text.append", text="write a note in Notepad")
            async with capture(ws):  # the turn after an update waits for a fresh frame
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
                    if msg["type"] == "error":
                        return msg["data"]

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")  # a stand-in planner; a task's start checks that a key is set
    assert asyncio.run(run())["code"] == "stuck"
    assert len(calls) == 2 * REFUSED_TURNS_LIMIT


async def run_turns(ws, s, seen, refused=(), limit=12):
    """Play the worker until the task ends: turn down the lines in `refused` as stale, run the others."""
    s.cfg.provider = "openrouter:test/planner"
    s.cfg.max_turns = limit
    s.cfg.app_response_timeout_s = 0.2
    await send(ws, "input.text.append", text="write a note in Notepad")
    async with capture(ws):
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
            data = msg["data"]
            if msg["type"] == "computer.commands":
                [cmd] = data["cmds"]
                await (refuse(ws, cmd, "stale_target") if cmd["line"] in refused else ack(ws, cmd))
            if msg["type"] == "error":
                return data["code"]
            if msg["type"] == "task.updated" and data["state"] != "active":
                return data["state"]


SHORTCUT = ["press win+r"]
STALE = ["move 5 5"]  # not an action the repeat guard records
DONE = ['done "ok"']


@pytest.mark.parametrize("mode", ["background", "drive"])
def test_lines_the_client_turns_down_do_not_count(monkeypatch, mode):
    """A stale target is the screen moving on, not a line that can never run."""
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [STALE] * 3 + [DONE], seen)

    async def run():
        async with client(mode, platform="windows", target_app="Notepad", drive_consent=True) as (ws, s):
            return await run_turns(ws, s, seen, refused=STALE)

    assert asyncio.run(run()) == "done"
    assert len(seen) == 4


def test_a_dialog_over_the_target_does_not_add_to_the_count(monkeypatch):
    """Two lines the client turned down because a dialog opened, then two the brain refused: not four in a row."""
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [STALE, STALE, SHORTCUT, SHORTCUT, DONE], seen)

    async def run():
        async with client("background", platform="windows", target_app="Notepad", capture="app") as (ws, s):
            return await run_turns(ws, s, seen, refused=STALE)

    assert asyncio.run(run()) == "done"
    assert len(seen) == 5


def test_only_turns_in_a_row_count(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [SHORTCUT, ["wait 10"], SHORTCUT, ["wait 10"], SHORTCUT, DONE], seen)

    async def run():
        async with client("background", platform="windows", target_app="Notepad", capture="app") as (ws, s):
            return await run_turns(ws, s, seen)

    assert asyncio.run(run()) == "done"
    assert len(seen) == 6


def test_resuming_after_a_takeover_starts_the_count_again(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    monkeypatch.setattr("freefall.server.session.RESUME_GRACE_S", 0.0)
    seen = []
    planner(monkeypatch, [SHORTCUT, SHORTCUT, ["move 7 7"], SHORTCUT, SHORTCUT, DONE], seen)

    async def run():
        async with client(
            "background", platform="windows", target_app="Notepad", capture="app", capabilities=["pause"]
        ) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 12
            await send(ws, "input.text.append", text="write a note in Notepad")
            await take_over(ws, (await until(ws, "computer.commands"))["cmds"][0])
            assert await s.resume()
            async with capture(ws):
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
                    if msg["type"] == "computer.commands":
                        await ack(ws, msg["data"]["cmds"][0])
                    if msg["type"] == "error":
                        return msg["data"]["code"]
                    if msg["type"] == "task.updated" and msg["data"]["state"] != "active":
                        return msg["data"]["state"]

    assert asyncio.run(run()) == "done"
    assert len(seen) == 6
