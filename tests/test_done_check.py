"""A done written in the reply that also acted counts only when a check sees the result on screen.

The planner writes such a done before any of its lines ran, and the offline decider answers 0.5 to every
step_done, so without the check a save that failed or a dialog that opened after the last click was reported
as done (whole-task bench: 4 of 4). No network, no model, no OS input: the test plays the client.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from test_chatgpt_provider import FRAME, MemoryTransport, numbered_codex
from test_elements import client as app_client
from test_pause_resume import planner_for
from test_server import frame, send, until

from freefall.brain import done_check, loop
from freefall.brain.done_check import DoneCheck, for_planner
from freefall.brain.prompt import system_prompt
from freefall.config import Config
from freefall.providers import chatgpt
from freefall.providers.fake import FakeProvider

ACT_AND_DONE = 'click 4 6\ndone "saved"\n'
ASKS = "end the same reply with done"


class Check:
    """Answers in order; an exception is raised. `during` runs while the model looks."""

    def __init__(self, *answers, during=None):
        self.answers, self.during, self.asked = list(answers), during, []

    def prepare(self):
        pass

    async def shown(self, context, frame):
        self.asked.append((context, frame.seq))
        if self.during is not None:
            await self.during(len(self.asked))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def run_task(monkeypatch, script, check):
    """Run one Background task to its end; each click changes the screen."""
    planner = planner_for(monkeypatch, FakeProvider(script=script))
    monkeypatch.setattr(done_check, "for_planner", lambda *_: check)
    seen = SimpleNamespace(planner=planner, state=None)

    async def run():
        async with app_client() as (ws, _):
            seq = 18
            await send(ws, "input.text.append", text="save the form")
            async with asyncio.timeout(10):
                while seen.state is None:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "computer.commands":
                        cmd = data["cmds"][0]
                        await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True)])
                        if not cmd["line"].startswith("done"):  # the click changes the screen
                            await asyncio.sleep(0.03)
                            await ws.send(frame(seq, ("gray", "navy", "olive", "teal")[seq % 4]))
                            seq += 1
                    if kind == "task.updated" and data["state"] in ("done", "stopped"):
                        seen.state = data["state"]

    asyncio.run(run())
    return seen


def running_brain(monkeypatch):
    """The brain, once it asks its check."""
    brains, original = [], loop.Brain._result_shown

    async def shown(self):
        brains.append(self)
        return await original(self)

    monkeypatch.setattr(loop.Brain, "_result_shown", shown)
    return brains


def context(planner, call):
    return planner.calls[call]["messages"][-1].content


def test_a_confirmed_done_ends_the_task_without_another_planner_turn(monkeypatch):
    check = Check(True)
    seen = run_task(monkeypatch, [ACT_AND_DONE], check)
    assert seen.state == "done" and len(seen.planner.calls) == 1
    [(asked, seq)] = check.asked
    assert seq == 18  # the screen after the click, not the one it was planned on
    assert asked.startswith("Task: save the form") and "click 4 6 (ok)" in asked


def test_a_result_the_check_does_not_see_gets_a_planner_turn(monkeypatch):
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "saved"\n'], check := Check(False))
    assert seen.state == "done" and len(seen.planner.calls) == 2
    assert "did not see the finished task" in context(seen.planner, 1)
    assert len(check.asked) == 1  # done alone: the planner wrote it looking at the result


def test_a_check_that_fails_gives_the_planner_its_turn_and_is_not_asked_again(monkeypatch):
    script = [ACT_AND_DONE, 'click 8 9\ndone "saved"\n']
    seen = run_task(monkeypatch, script, check := Check(RuntimeError("model is not supported")))
    assert len(check.asked) == 1 and len(seen.planner.calls) == 2
    prompts = [call["messages"][0].content for call in seen.planner.calls]
    assert ASKS in prompts[0] and ASKS not in prompts[1]  # nothing checks such a done any more


def test_a_screen_that_changes_during_the_check_is_looked_at_again(monkeypatch):
    brains = running_brain(monkeypatch)

    async def late_dialog(look):
        if look == 1:
            await brains[0].executor.s.receive(frame(30, "red"))

    check = Check(True, False, during=late_dialog)
    out = run_task(monkeypatch, [ACT_AND_DONE, 'done "saved"\n'], check)
    assert [seq for _, seq in check.asked] == [18, 30]
    assert len(out.planner.calls) == 2  # the yes was on the screen before the dialog


def test_a_frame_the_ring_dropped_counts_as_a_change():
    """A check slower than the ring (8 frames, about 3 s) once missed a dialog that opened meanwhile."""
    still = [SimpleNamespace(seq=n, changed=False) for n in range(10, 18)]
    brain = SimpleNamespace(ring=SimpleNamespace(latest=lambda n: still[-n:]))
    assert loop.Brain._changed_since(brain, SimpleNamespace(seq=9))
    assert not loop.Brain._changed_since(brain, SimpleNamespace(seq=10))


def test_an_update_during_the_check_drops_its_verdict(monkeypatch):
    brains = running_brain(monkeypatch)

    async def steer(look):
        assert brains[0].steer("and close it")

    planner = planner_for(monkeypatch, FakeProvider(script=[ACT_AND_DONE, 'done "saved"\n']))
    check = Check(True, during=steer)
    monkeypatch.setattr(done_check, "for_planner", lambda *_: check)

    async def run():
        async with app_client() as (ws, _):
            await send(ws, "input.text.append", text="save the form")
            click = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=click["cmd_id"], at=1, ok=True)])
            await asyncio.sleep(0.03)
            await ws.send(frame(18, "gray"))
            done = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=done["cmd_id"], at=1, ok=True)])
            while not brains or not brains[0].updates:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            await ws.send(frame(19, "navy"))
            done = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=done["cmd_id"], at=1, ok=True)])
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    assert len(planner.calls) == 2 and "and close it" in context(planner, 1)


# ------------------------------------------------------------ who may be asked, and what a yes is
def test_only_a_chatgpt_planner_with_the_offline_decider_gets_a_check():
    cfg = Config()
    planner = chatgpt.ChatGPTProvider("")
    assert for_planner(planner, "local", cfg).model == cfg.codex_check_model
    assert for_planner(FakeProvider(), "local", cfg) is None  # never another company than the user's choice
    assert for_planner(planner, "openai:gpt-6-luna", cfg) is None  # that decider judges the screen itself
    assert for_planner(chatgpt.ChatGPTProvider(cfg.codex_check_model), "local", cfg) is None
    assert for_planner(planner, "local", Config(codex_check_model="")) is None


@pytest.mark.parametrize("platform", ["macos", "windows", "linux"])
def test_the_prompt_asks_for_such_a_done_only_when_it_is_checked(platform):
    assert ASKS in system_prompt(platform=platform, done_in_reply=True)
    assert ASKS not in system_prompt(platform=platform)
    assert ASKS not in system_prompt(platform=platform, guide=True, done_in_reply=True)


@pytest.mark.parametrize(
    "reply, yes",
    [
        ('done "yes"\n', True),
        ('say "no"\n', False),
        ('done "Saved."\n', False),
        ('done "yes"\nsay "no"\n', False),
        ("", False),
    ],
)
def test_only_the_exact_yes_confirms(reply, yes):
    class Model:
        async def stream(self, messages, *, images, max_tokens):
            yield reply

    async def go():
        check = DoneCheck(None, "gpt-6-luna")
        check._ready = asyncio.ensure_future(asyncio.sleep(0, Model()))
        return await check.shown("Task: save", FRAME)

    assert asyncio.run(go()) is yes


def test_the_check_keeps_its_own_spare_thread_beside_the_planners():
    """One spare per app-server would be dropped by every check, and the next step would wait for Codex again."""

    async def go():
        t = MemoryTransport()
        peer = asyncio.create_task(numbered_codex(t, (), (), ()))
        planner = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        try:
            await planner.prepare("PLAN")
            await planner.with_model("gpt-6-luna").prepare("CHECK")
            client = await planner._client()
            return [await task for task in client.spares.values()], [
                m["params"] for m in t.sent if m.get("method") == "thread/start"
            ]
        finally:
            peer.cancel()
            await chatgpt.close_all()

    spares, (plan, check) = asyncio.run(go())
    assert len(spares) == 2 and "model" not in plan and check["model"] == "gpt-6-luna"
    locked = {k: v for k, v in plan.items() if k != "baseInstructions"}
    assert locked == {k: v for k, v in check.items() if k not in ("baseInstructions", "model")}  # the same lockdown
