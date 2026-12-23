"""Stop ends a task at once whatever it waits for, and a time limit or a full disk never leaves it half alive.

No network, no model, no OS input: real WebSocket frames against a scripted planner, and the test plays the client.
"""

import asyncio
import errno
import json

import pytest

from test_background_recovery import refuse
from test_pause_resume import planner_for
from test_server import ack, client, frame, send, until

from freefall.clock import SessionClock
from freefall.providers.base import ProviderError
from freefall.providers.fake import FakeProvider
from freefall.server.dispatch import KEYS_HELD
from freefall.telemetry import Telemetry

STATES = ["thinking", "a line in flight", "a confirmation", "a retry", "a held screen", "a takeover", "hands off"]


class Planner(FakeProvider):
    def __init__(self, state):
        lines = {"a confirmation": "press return\n", "hands off": "click 4 6\n"}
        super().__init__(script=lines.get(state, "hold shift\nclick 4 6\n"))
        self.state = state

    async def stream(self, *args, **kw):
        if self.state == "thinking":
            await asyncio.sleep(60)
        if self.state == "a retry":
            raise ProviderError("503 busy")
        async for chunk in super().stream(*args, **kw):
            yield chunk


@pytest.mark.parametrize("state", STATES)
def test_stop_ends_the_task_and_the_next_one_starts(monkeypatch, state):
    planner_for(monkeypatch, Planner(state))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")  # a task's start checks that a key is set
    monkeypatch.setattr("freefall.brain.loop.blip_delay", lambda _: 60.0)
    monkeypatch.setattr("freefall.server.dispatch.HANDS_OFF_S", 60.0)

    async def run():
        async with client("drive", drive_consent=True, target_app="FixtureApp", capabilities=["pause"]) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            if state == "a held screen":
                s.note_frames_held("a password field")
            await send(ws, "input.text.append", text="fill in the page")
            if state == "a confirmation":
                await until(ws, "confirm.request")
            elif state in ("a line in flight", "a takeover", "hands off"):
                cmd = (await until(ws, "computer.commands"))["cmds"][0]
                if state == "a takeover":
                    await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[cmd["cmd_id"]])
                    await until(ws, "computer.label.updated", label="Paused")
                elif state == "hands off":
                    await refuse(ws, cmd, KEYS_HELD)
            await asyncio.sleep(0.1)
            job = s.job
            assert not job.done()  # it still waits
            async with asyncio.timeout(2):
                await s.stop()
            assert job.done() and s.current is None and not s.turn_busy() and s.pending == {}
            assert s.held == set() and s.planning is None and s.status == "Paused"

            s.note_frames_held(None)
            planner_for(monkeypatch, FakeProvider(script='done "ok"\n'))
            await asyncio.sleep(0.02)  # the session clock ticks every 15.6 ms on Windows
            s.fresh_after = None
            s._frame_hold = None
            await s.start("look again", user=True)
            async with asyncio.timeout(3):
                while True:
                    event = json.loads(await ws.recv())
                    if event["type"] == "computer.commands":
                        await ack(ws, event["data"]["cmds"][0])
                    if event["type"] == "task.updated" and event["data"]["title"] == "look again":
                        if event["data"]["state"] == "done":
                            return

    asyncio.run(run())


def test_a_takeover_as_the_time_limit_ends_the_task_stops_it(monkeypatch):
    """The task still winds down when the user takes the mouse: that raised, and closed the app's session."""

    class Slow(FakeProvider):
        async def stream(self, *args, **kw):
            try:
                await asyncio.sleep(60)
                yield ""
            finally:
                winding_down.set()
                await asyncio.sleep(0.3)  # as Codex is told to end its turn

    winding_down = asyncio.Event()
    planner_for(monkeypatch, Slow())

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            s.cfg.max_seconds = 0.2
            await send(ws, "input.text.append", text="look at the page")
            async with asyncio.timeout(3):
                await winding_down.wait()
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "task.updated", state="stopped")
            assert not s.paused and s.current is None

    asyncio.run(run())


def test_a_full_disk_ends_the_log_and_not_the_task(monkeypatch, tmp_path, capsys):
    planner_for(monkeypatch, FakeProvider(script='done "ok"\n'))

    class Full:
        def write(self, _):
            raise OSError(errno.ENOSPC, "No space left on device")

        def close(self):
            raise OSError(errno.ENOSPC, "No space left on device")

    async def run():
        async with client() as (ws, s):
            s.telemetry = Telemetry(tmp_path, SessionClock())
            s.telemetry.close()
            s.telemetry._fh = Full()
            await send(ws, "input.text.append", text="look at the page")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", state="done")
            assert not s.stopped
            s.telemetry.close()

    asyncio.run(run())
    assert capsys.readouterr().err.count("No space left") == 1  # said once, not per event


@pytest.mark.parametrize("change", ["takeover", "update"])
def test_the_user_stepping_in_on_the_last_turn_still_gets_a_turn(monkeypatch, change):
    """The panel said Paused, or that it got the update, and the task ended with no turn left to act on it."""
    planner = planner_for(monkeypatch, FakeProvider(script=["click 4 6\n", 'done "ok"\n']))
    monkeypatch.setattr("freefall.server.session.RESUME_GRACE_S", 0.0)

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            s.cfg.max_turns = 1
            await send(ws, "input.text.append", text="click the square")
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            if change == "takeover":
                await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[cmd["cmd_id"]])
                await refuse(ws, cmd, "bad_command: interrupted by the user")
                await until(ws, "computer.label.updated", label="Paused")
                await asyncio.sleep(0.1)
                assert s.paused and await s.resume()
                await until(ws, "computer.label.updated", label="Thinking")
            else:
                s.steer("and the circle")
                await ack(ws, cmd)
                async with asyncio.timeout(3):
                    while s.fresh_after is None:  # it plans the update on a frame from after it
                        await asyncio.sleep(0.01)
            await asyncio.sleep(0.02)  # the session clock ticks every 15.6 ms on Windows
            await ws.send(frame(18))
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", state="done")
            assert "Turn 2 of 2" in planner.calls[1]["messages"][-1].content and len(planner.calls) == 2

    asyncio.run(run())
