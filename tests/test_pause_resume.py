"""A takeover pauses a planner task until the user resumes it (Kitewake's Resume), over real WebSocket frames.

The client below plays the Windows worker: on a takeover it sends computer.input.nack, then fails what it
had in flight as interrupted. Only a client that declares the `pause` capability gets a pause; the others
still stop (test_server.py::test_nack_stops_pending_and_requires_fresh_frame).
"""

import asyncio
import json

import pytest

from test_server import client, frame, send, until

from freefall.brain.loop import TOOK_OVER
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider

INTERRUPTED = "bad_command: interrupted by the user"  # what the worker answers for a line it dropped


@pytest.fixture(autouse=True)
def no_grace(monkeypatch):
    monkeypatch.setattr("freefall.server.session.RESUME_GRACE_S", 0.0)


def planner_for(monkeypatch, planner):
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    return planner


async def take_over(ws, cmd):
    """The user moves the mouse while `cmd` is in flight."""
    await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[cmd["cmd_id"]])
    await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=False, error=INTERRUPTED)])
    await until(ws, "computer.label.updated", label="Paused")


async def quiet(ws, seconds):
    """For `seconds`: no command, no label but Paused, and the task neither stops nor ends."""
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while (left := end - loop.time()) > 0:
        try:
            async with asyncio.timeout(left):
                event = json.loads(await ws.recv())
        except TimeoutError:
            return
        kind, data = event["type"], event["data"]
        assert kind != "computer.commands", event
        assert kind != "computer.label.updated" or data["label"] == "Paused", event
        assert kind != "task.updated" or data["state"] not in ("done", "stopped"), event


async def resume(ws, s):
    assert await s.resume()
    await until(ws, "computer.label.updated", label="Resuming")
    await until(ws, "computer.label.updated", label="Thinking")
    # The ring stamps frames with SessionClock.now(), which on Windows only
    # ticks every ~15.6 ms: wait one tick so this frame is newer than the resume.
    await asyncio.sleep(0.02)
    await ws.send(frame(18))


async def finish(ws):
    done = (await until(ws, "computer.commands"))["cmds"][0]
    assert done["line"] == 'done "ok"' and done["seq"] == 18  # planned on the frame from after the resume
    await send(ws, "computer.command.results", results=[dict(cmd_id=done["cmd_id"], at=1, ok=True)])
    return await until(ws, "task.updated", state="done")


def test_a_takeover_pauses_and_resume_plans_a_fresh_turn_told_the_user_had_control(monkeypatch):
    planner = planner_for(monkeypatch, FakeProvider(script=["click 4 6\nclick 8 9\n", 'done "ok"\n']))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click both squares")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"] == "click 4 6"
            await take_over(ws, first)
            # Paused, not stopped: the task stays active, nothing more is sent
            # (`click 8 9` never ran), no label says the agent works (a late
            # confirmation answer says Working), and no turn goes to the model.
            await s.label("Working")
            await quiet(ws, 0.5)
            assert s.paused and not s.job.done() and len(planner.calls) == 1
            await resume(ws, s)
            await finish(ws)
            assert len(planner.calls) == 2
            context = planner.calls[1]["messages"][-1].content
            assert TOOK_OVER in context and "click 4 6" in context  # the run kept its earlier steps

    asyncio.run(run())


def test_the_lines_of_a_reply_still_streaming_never_run_after_the_takeover(monkeypatch):
    more = asyncio.Event()

    class Planner(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages})
            if len(self.calls) == 1:
                yield "click 4 6\n"
                await more.wait()  # the rest of the reply arrives after the user took over
                yield "click 8 9\n"
                yield 'done "too soon"\n'
            else:
                yield 'done "ok"\n'

    planner = planner_for(monkeypatch, Planner())

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click both squares")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            await take_over(ws, first)
            more.set()
            await quiet(ws, 0.3)
            await resume(ws, s)
            await finish(ws)  # its `done` was dropped too: the task ended on the fresh turn's own done
            assert len(planner.calls) == 2

    asyncio.run(run())


def test_nothing_says_the_agent_works_until_the_resumed_task_plans_again(monkeypatch):
    """Resumed while the cut turn still winds down: a Working label then would
    turn the client's takeover watch back on during the grace."""
    more = asyncio.Event()

    class Planner(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages})
            if len(self.calls) == 1:
                yield "click 4 6\n"
                await more.wait()  # still writing when the user takes over and resumes
                yield "click 8 9\n"
            else:
                yield 'done "ok"\n'

    planner_for(monkeypatch, Planner())

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click both squares")
            await take_over(ws, (await until(ws, "computer.commands"))["cmds"][0])
            assert await s.resume()
            await until(ws, "computer.label.updated", label="Resuming")
            await s.label("Working")  # what a confirmation answered late says
            more.set()
            labels = [(await until(ws, "computer.label.updated"))["label"]]
            assert labels == ["Thinking"]

    asyncio.run(run())


def test_a_takeover_while_the_model_plans_replans_that_turn_without_spending_it(monkeypatch):
    thinking = asyncio.Event()
    answer = asyncio.Event()

    class Planner(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages})
            if len(self.calls) == 1:
                thinking.set()
                await answer.wait()
                yield "click 4 6\n"
            else:
                yield 'done "ok"\n'

    planner = planner_for(monkeypatch, Planner())

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            await thinking.wait()
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            answer.set()  # the reply planned before the takeover: none of it runs
            await quiet(ws, 0.3)
            brain = s.planning
            await resume(ws, s)
            await finish(ws)
            context = planner.calls[1]["messages"][-1].content
            assert TOOK_OVER in context and "no valid command lines" not in context
            assert "Turn 1 of" in context  # the cut turn was not counted
            assert brain.paused_s > 0.25

    asyncio.run(run())


def test_resume_does_not_wait_for_the_reply_the_takeover_made_useless(monkeypatch):
    """The panel said Resuming until the old request had answered, up to its 90 s, and none of that answer was used."""
    ended = []

    class Planner(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages})
            if len(self.calls) == 1:
                try:
                    await asyncio.sleep(60)  # a reasoning model, long before its first line
                finally:
                    ended.append(len(self.calls))
            yield 'done "ok"\n'

    planner = planner_for(monkeypatch, Planner())

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            async with asyncio.timeout(3):
                while not planner.calls:
                    await asyncio.sleep(0.01)
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            await quiet(ws, 0.1)
            assert ended == [1]
            await resume(ws, s)
            await finish(ws)

    asyncio.run(run())


def test_a_takeover_while_done_is_judged_pauses_instead_of_ending_the_task(monkeypatch):
    judging, verdict = asyncio.Event(), asyncio.Event()

    class Decider(FakeDecider):
        async def decide(self, questions, **kw):
            if any(q.name == "step_done" for q in questions) and not verdict.is_set():
                judging.set()
                await verdict.wait()
            return await super().decide(questions, **kw)

    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: Decider({"step_done": 0.99}))
    planner = planner_for(monkeypatch, FakeProvider(script=['click 4 6\ndone "clicked"\n', 'done "ok"\n']))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            for line in ("click 4 6", 'done "clicked"'):
                cmd = (await until(ws, "computer.commands"))["cmds"][0]
                assert cmd["line"] == line
                await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True)])
            await judging.wait()
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            verdict.set()  # "done", on a screen the user now controls: not the task's result
            await quiet(ws, 0.3)
            assert s.paused and not s.job.done()
            await resume(ws, s)
            await finish(ws)
            assert len(planner.calls) == 2

    asyncio.run(run())


def test_no_frame_goes_to_the_decider_while_paused(monkeypatch):
    more = asyncio.Event()
    paused_at, seen = {}, []  # the session, and whether it was paused at each decider call with a frame

    class Planner(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages})
            if len(self.calls) == 1:
                yield "click 4 6\n"
                await more.wait()  # a reasoning model: its next chunk is a while away
                yield "click 8 9\n"
            else:
                yield 'done "ok"\n'

    class Decider(FakeDecider):
        async def decide(self, questions, **kw):
            if kw.get("images"):
                seen.append(bool(paused_at["s"].paused))
            return await super().decide(questions, **kw)

    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: Decider({"needs_replan": 0.1}))
    planner_for(monkeypatch, Planner())
    # Drive and Background run the replan watch; the scripted planner runs in dry-run, so turn it on as they do.
    import functools

    from freefall.server import session as S

    monkeypatch.setattr(S, "BrainConfig", functools.partial(S.BrainConfig, replan_check=True))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            paused_at["s"] = s
            await send(ws, "input.text.append", text="click both squares")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=first["cmd_id"], at=1, ok=True)])
            await asyncio.sleep(0.1)
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            await asyncio.sleep(1.2)  # the user works on their own screen, past the agent's last line
            for seq, color in ((18, "black"), (19, "red"), (20, "blue")):
                await ws.send(frame(seq, color))
                await send(ws, "media.frame.meta", seq=seq, display=7)
                await asyncio.sleep(0.4)
            more.set()
            await s.stop()
            assert True not in seen, "the decider got the user's screen while the task was paused"

    asyncio.run(run())


def test_the_time_limit_stops_counting_while_paused(monkeypatch):
    planner_for(monkeypatch, FakeProvider(script=["click 4 6\n", 'done "ok"\n']))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            s.cfg.max_seconds = 1.0
            await send(ws, "input.text.append", text="click the square")
            await take_over(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await quiet(ws, 1.5)  # paused longer than the whole budget: no timeout
            await resume(ws, s)
            await finish(ws)

    asyncio.run(run())


@pytest.mark.parametrize("how", ["esc twice", "stop"])
def test_esc_twice_or_stop_ends_a_paused_task(monkeypatch, how):
    planner_for(monkeypatch, FakeProvider(script=["click 4 6\n", 'done "ok"\n']))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            await take_over(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await quiet(ws, 0.2)
            assert s.paused
            if how == "stop":
                await s.call("stop")
            else:
                await send(ws, "computer.input.nack", scope="escape", cmd_ids=[])
            await until(ws, "task.updated", state="stopped")
            assert s.job.done() and not s.paused and not await s.resume()

    asyncio.run(run())


def test_a_task_paused_too_long_stops_and_says_why(monkeypatch):
    monkeypatch.setattr("freefall.server.session.MAX_PAUSE_S", 0.5)
    planner_for(monkeypatch, FakeProvider(script=["click 4 6\n", 'done "ok"\n']))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            await take_over(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await quiet(ws, 0.3)
            assert s.paused
            stopped = await until(ws, "task.updated", state="stopped")
            assert any(n.startswith("Stopped: paused for") and n.endswith("without Resume") for n in stopped["notes"])
            assert s.job.done()

    asyncio.run(run())


def test_a_takeover_while_the_resumed_task_waits_for_its_frame_pauses_before_the_model_is_asked(monkeypatch):
    planner = planner_for(monkeypatch, FakeProvider(script=["click 4 6\n", 'done "ok"\n']))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            await take_over(ws, (await until(ws, "computer.commands"))["cmds"][0])
            assert await s.resume()
            await until(ws, "computer.label.updated", label="Thinking")
            # No newer frame yet, so the next turn waits for one, and the user takes over again.
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            await asyncio.sleep(0.02)
            await ws.send(frame(18))
            await quiet(ws, 0.3)
            assert len(planner.calls) == 1
            await resume(ws, s)
            await ws.send(frame(19))
            done = (await until(ws, "computer.commands"))["cmds"][0]
            assert done["line"] == 'done "ok"' and len(planner.calls) == 2

    asyncio.run(run())


def test_a_takeover_while_the_next_turn_is_set_up_sends_the_model_nothing(monkeypatch):
    from freefall.server.dispatch import SessionBrain as Brain

    planner = planner_for(monkeypatch, FakeProvider(script=["click 4 6\n", 'done "ok"\n', 'done "ok"\n']))
    setting_up, go_on = asyncio.Event(), asyncio.Event()
    original = Brain.front_bundle
    turns = []

    async def front_bundle(self):
        turns.append(1)
        if len(turns) == 2:  # the second turn, after the click ran: the user takes over meanwhile
            setting_up.set()
            await go_on.wait()
        return await original(self)

    monkeypatch.setattr(Brain, "front_bundle", front_bundle)

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=first["cmd_id"], at=1, ok=True)])
            await asyncio.sleep(0.02)
            await ws.send(frame(18))
            await setting_up.wait()
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            go_on.set()
            await quiet(ws, 0.3)
            assert len(planner.calls) == 1  # the turn set up before the takeover never asked the model
            await resume(ws, s)
            await ws.send(frame(19))
            done = (await until(ws, "computer.commands"))["cmds"][0]
            assert done["line"] == 'done "ok"' and len(planner.calls) == 2
            context = planner.calls[1]["messages"][-1].content
            assert TOOK_OVER in context and "no valid command lines" not in context

    asyncio.run(run())


def test_resume_waits_a_moment_before_the_agent_moves_again(monkeypatch):
    """The hand that pressed Resume can leave the mouse: until Thinking, the client does not count it as a takeover."""
    monkeypatch.setattr("freefall.server.session.RESUME_GRACE_S", 0.4)
    planner_for(monkeypatch, FakeProvider(script=["click 4 6\n", 'done "ok"\n']))

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="click the square")
            await take_over(ws, (await until(ws, "computer.commands"))["cmds"][0])
            assert await s.resume()
            await until(ws, "computer.label.updated", label="Resuming")
            loop = asyncio.get_running_loop()
            resumed = loop.time()
            await until(ws, "computer.label.updated", label="Thinking")
            assert loop.time() - resumed >= 0.35

    asyncio.run(run())


def test_a_takeover_never_moves_the_pointer_back_to_let_go(monkeypatch):
    """The worker let go of the mouse when the user took over, and it acts on
    what it is sent once it says Paused: a move back and release from the
    brain would drag the user's pointer."""
    rest = asyncio.Event()

    class Planner(FakeProvider):
        async def stream(self, messages, **kw):
            yield "move 4 6\nhold mouse left\n"
            await rest.wait()  # still planning the drag when the user takes over
            yield "move 10 10\n"

    planner_for(monkeypatch, Planner())

    async def run():
        async with client(capabilities=["pause"]) as (ws, s):
            await send(ws, "input.text.append", text="drag the square")
            for line in ("move 4 6", "hold mouse left"):
                cmd = (await until(ws, "computer.commands"))["cmds"][0]
                assert cmd["line"] == line
                await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True)])
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            await send(ws, "computer.input.nack", scope="escape", cmd_ids=[])
            await until(ws, "task.updated", state="stopped")  # fails on a computer.commands before it

    asyncio.run(run())
