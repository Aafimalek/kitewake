"""How a task ends, or goes on, when something in it did not go to plan: no silent stop and no wrong done.

No network, no model, no OS input: real WebSocket frames against a scripted planner, and the test plays the client.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from brain_host import as_brain_host
from test_background_recovery import refuse
from test_elements import FIELD, payload
from test_server import ack, client, send

from freefall.brain import loop
from freefall.providers.base import StreamTiming
from freefall.providers.fake import FakeProvider


def to_the_end(monkeypatch, planner, *, mode="background", errors=(), approve=True, on_brain=None, table=None, **create):
    """Run one task of a Windows client to its end. errors: (line, what the client answers in place of ok), in order."""
    as_brain_host(monkeypatch, "windows")
    if not isinstance(planner, FakeProvider):
        planner = FakeProvider(script=planner)
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")  # a task's start checks that a key is set
    original = loop.Brain._run
    errors = list(errors)
    seen = SimpleNamespace(result=None, brain=None, lines=[], confirms=[], messages=[])

    async def _run(self, task):
        seen.brain = self
        if on_brain:
            on_brain(self)
        seen.result = await original(self, task)
        return seen.result

    monkeypatch.setattr(loop.Brain, "_run", _run)
    create.setdefault("target_app", "FixtureApp")

    async def run():
        async with client(mode, platform="windows", drive_consent=True, **create) as (ws, s):
            s.cfg.provider, s.cfg.decider = "openrouter:test/planner", "local"
            s.cfg.app_response_timeout_s = 0.01  # this client's screen never changes
            if table:
                await send(ws, "ax.elements", **table)
            await send(ws, "input.text.append", text="fill in the page")
            async with asyncio.timeout(20):
                while True:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "confirm.request":
                        seen.confirms.append(data["summary"])
                        await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=approve)
                    elif kind == "error":
                        seen.messages.append(data["message"])
                    elif kind == "computer.commands":
                        cmd = data["cmds"][0]
                        seen.lines.append(cmd["line"])
                        if errors and errors[0][0] == cmd["line"]:
                            await refuse(ws, cmd, errors.pop(0)[1])
                        else:
                            await ack(ws, cmd)
                    elif kind == "task.updated" and data["state"] in ("done", "stopped"):
                        return

    asyncio.run(run())
    seen.told = [call["messages"][-1].content for call in planner.calls]
    return seen


# ------------------------------------------------------------------ a reply that broke off after a say line
class Cut(FakeProvider):
    """Its first reply is a say line, and then breaks off in the way `how` names."""

    def __init__(self, how):
        super().__init__(script=["", "click 4 6\n", 'done "opened"\n'])
        self.how = how
        self.brain = None

    async def stream(self, messages, **kw):
        if self.calls:
            async for chunk in super().stream(messages, **kw):
                yield chunk
            return
        self.calls.append({"messages": messages})
        self.timing = StreamTiming()
        yield 'say "I will open the settings."\n'
        if self.how == "rejected":
            yield "click 900 900\n"  # outside the screenshot
        elif self.how == "cut at the token limit":
            self.timing.truncated = True
            yield "click 64"
        elif self.how == "connection lost":
            self.timing.failed = "connection lost"
        elif self.how == "stopped for a new plan":
            while not self.brain.said:
                await asyncio.sleep(0)
            self.brain.interrupt("needs_replan")
            yield "click 4 6\n"


@pytest.mark.parametrize("how", ["rejected", "cut at the token limit", "connection lost", "stopped for a new plan"])
def test_a_reply_that_broke_off_after_a_say_line_is_not_a_question_to_the_user(monkeypatch, how):
    """Say and nothing else means the model waits for the user. Here it meant to act, and the task ended as done."""
    planner = Cut(how)
    seen = to_the_end(monkeypatch, planner, on_brain=lambda brain: setattr(planner, "brain", brain))
    assert (seen.result.status, len(planner.calls)) == ("done", 3) and "click 4 6" in seen.lines


def test_a_say_line_alone_still_hands_the_turn_to_the_user(monkeypatch):
    seen = to_the_end(monkeypatch, ['say "Which account?"\n'])
    assert seen.result.status == "asked" and not seen.messages
