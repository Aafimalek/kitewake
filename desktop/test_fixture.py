"""Opt-in end-to-end test on an isolated interactive Windows runner.

Only an exact match for the worker we spawned and the unique fixture name
can receive a simulated Yes. All model calls are local scripted fixtures.
"""

import asyncio
import contextlib
import json
import os
import shutil
import uuid
from pathlib import Path

import pytest
from engine import Desktop, Request

from freefall.brain.loop import TOOK_OVER
from freefall.providers.fake import FakeProvider
from freefall.server import session

pytestmark = pytest.mark.skipif(os.getenv("FREEFALL_DESKTOP_FIXTURE") != "1", reason="requires a disposable desktop")


async def allow_fixture(worker_pid, target, mode):
    import win32con
    import win32gui
    import win32process

    while True:
        await asyncio.sleep(0.1)
        hwnd = win32gui.FindWindow("#32770", "Kitewake • Allow this task?")
        if not hwnd or win32process.GetWindowThreadProcessId(hwnd)[1] != worker_pid:
            continue
        texts = []
        win32gui.EnumChildWindows(hwnd, lambda h, _, texts=texts: texts.append(win32gui.GetWindowText(h)), None)
        message = " ".join(texts)
        if target not in message:
            continue  # The dialog may still be initializing. Never approve a partial match.
        effect = {"background": "BACKGROUND", "drive": "DRIVE"}.get(mode, "No mouse or keyboard input")
        assert target in message and "lmstudio:fixture" in message and effect in message
        win32gui.PostMessage(win32gui.GetDlgItem(hwnd, win32con.IDYES), win32con.BM_CLICK, 0, 0)
        return


@pytest.mark.parametrize("case", ["type", "routine", "guide"])
def test_native_private_task(tmp_path, monkeypatch, case):
    async def check():
        target = "ff-test-" + uuid.uuid4().hex[:12]
        fixture = tmp_path / (target + ".exe")
        shutil.copyfile(Path("clients/target/debug/freefall-fixture.exe"), fixture)
        spawn = asyncio.create_subprocess_exec
        fx = await spawn(str(fixture), "--background-only", stdout=asyncio.subprocess.PIPE)
        try:
            assert (await fx.stdout.readline()).startswith(b"ready pid=")
            model = FakeProvider()
            monkeypatch.setattr(session, "get_provider", lambda *a, **kw: model)
            original = session.Session.receive

            async def record(self, msg):
                if isinstance(msg, bytes):
                    from io import BytesIO

                    from PIL import Image

                    from freefall.server.session import HEADER

                    with Image.open(BytesIO(msg[HEADER.size :])) as frame:
                        self.fixture_image = frame.copy()
                if (
                    isinstance(msg, str)
                    and (ev := json.loads(msg))["type"] == "ax.elements"
                    and ev["data"].get("elements")
                ):
                    els = ev["data"]["elements"]
                    assert "fixture-secret" not in msg
                    (name,) = [e for e in els if e["role"] == "field"]
                    field = name["n"]
                    # The fixture is DPI virtualized. Its password edit is 40
                    # layout units below the 26-unit-high public edit.
                    x = name["x"] + name["w"] * 3 // 4
                    y = name["y"] + name["h"] // 2
                    image = self.fixture_image
                    assert min(image.getpixel((x, y))) > 190
                    assert max(image.getpixel((x, y + round(name["h"] * 40 / 26)))) < 10
                    button = next(e["n"] for e in els if e.get("title") == "Press me")
                    model.scripts = [
                        f'type #{field} "hello from kitewake"\npress #{button}\ndone "typed and pressed"\n'
                    ]
                    if case == "routine":
                        model.scripts = [f'press #{button}\ndone "Pressed"\n']
                    elif case == "guide":
                        model.scripts = [f'circle #{button} color=orange\nanswer "Select the button"\ndone "Guided"\n']
                await original(self, msg)

            monkeypatch.setattr(session.Session, "receive", record)
            pid = asyncio.get_running_loop().create_future()

            async def launch(*args, **kwargs):
                p = await spawn(*args, **kwargs)
                pid.set_result(p.pid)
                return p

            monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)

            async def allow():
                await allow_fixture(await pid, target, req.mode)

            events = []

            def notify(kind, data):
                events.append((kind, data))
                if kind == "desktop.draw":
                    desktop.session.resolve(data["cmds"][0]["cmd_id"], dict(ok=True))

            req = Request(
                "fill in the name and press the button" if case == "type" else "Use the button",
                "lmstudio:fixture",
                "guide" if case == "guide" else "background",
                target,
                drawing=True,
                memory="Use concise instructions.",
            )
            desktop = Desktop(req, notify)
            result, _ = await asyncio.gather(desktop.run(), allow())
            assert result == "Done"

            async def expect_press(name=b""):
                # Never include input field contents in an assertion or CI log.
                line = await fx.stdout.readline()
                if line.strip() != b"pressed name=" + name:
                    pytest.fail("Unexpected fixture field content. Check desktop isolation.", pytrace=False)

            if case == "type":
                await expect_press(b"hello from kitewake")
            elif case == "routine":
                plan = next(d["routine"] for k, d in events if k == "task.updated" and "routine" in d)
                assert plan["steps"] == [dict(action="press", role="button", label="Press me")]
                await expect_press()
                events.clear()
                pid = asyncio.get_running_loop().create_future()
                req = Request(
                    "run example",
                    "lmstudio:fixture",
                    "background",
                    target,
                    routines=({"name": "example", "plan": plan},),
                    routine_only=True,
                )
                desktop = Desktop(req, notify)
                result, _ = await asyncio.gather(desktop.run(), allow())
                assert result == "Done"
                await expect_press()
            else:
                assert [d["cmds"][0]["drawing"]["shape"] for k, d in events if k == "desktop.draw"] == [
                    "circle",
                    "answer",
                ]
        finally:
            if fx.returncode is None:
                fx.kill()
            await fx.wait()

    asyncio.run(asyncio.wait_for(check(), 45))


def user_key(vk):
    """Press and release `vk` as the user would: without the worker's tag, so its hooks take it for the user's."""
    import win32api
    import win32con

    win32api.keybd_event(vk, 0, 0, 0)
    win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)


def f24():
    import win32con

    user_key(win32con.VK_F24)  # a key no app on the runner acts on


class DriveRun:
    """A Drive task on the fixture app, planned by a scripted model, as the panel and the pill see it."""

    def __init__(self, model):
        self.model = model
        self.events = []  # (kind, data) the panel and the pill were told
        self.pressed = []  # one per press of the fixture's button: True when its Name field was empty
        self.button = None  # the button's element number in the newest table
        self.worker = self.desktop = self.task = None

    def notify(self, kind, data):
        self.events.append((kind, data))
        if kind == "confirm.request":
            self.desktop.session.resolve(data["confirm_id"], True)  # the user says Yes

    def seen(self, kind, events=None):
        return [d for k, d in (self.events if events is None else events) if k == kind]

    def paused(self):
        """Each time the panel and the pill were told the user has control and the task waits for Resume."""
        return [d for d in self.seen("computer.label.updated") if d["paused"]]

    def lines(self):
        return [c["line"] for d in self.seen("computer.commands") for c in d["cmds"]]

    def where(self):
        """What the user saw so far, for a failure message. Never field contents or element tables."""
        labels = " > ".join(d["label"] + " (paused)" * d["paused"] for d in self.seen("computer.label.updated"))
        if self.task is None or not self.task.done():
            run = "running"
        else:
            run = "cancelled" if self.task.cancelled() else repr(self.task.exception() or self.task.result())
        return (
            f"labels: {labels}; steps: {self.lines()}; tasks: {[d['state'] for d in self.seen('task.updated')]}; "
            f"errors: {[d.get('message') for d in self.seen('error')]}; model requests: {len(self.model.calls)}; "
            f"presses: {len(self.pressed)}; worker exit: {self.worker and self.worker.returncode}; run: {run}"
        )

    async def until(self, what, done, seconds, running=True):
        """Wait for `done()`. Fails at once, saying what happened, when the task ends first (`running`)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while not done():
            if loop.time() > end or (running and self.task is not None and self.task.done()):
                pytest.fail(f"{what}: {self.where()}", pytrace=False)
            await asyncio.sleep(0.05)

    async def result(self, seconds):
        """What the panel shows when the task ends: Done, Stopped or Failed."""
        await asyncio.wait({self.task}, timeout=seconds)
        if not self.task.done():
            pytest.fail(f"the task did not end: {self.where()}", pytrace=False)
        return self.task.result()

    async def take_over(self):
        """The user presses a key, again every 250 ms, until Kitewake shows the task paused."""
        before = len(self.paused())
        loop = asyncio.get_running_loop()
        end = loop.time() + 10
        while len(self.paused()) == before:
            if loop.time() > end or self.task.done():
                pytest.fail(f"the user's key did not pause the task: {self.where()}", pytrace=False)
            f24()
            await asyncio.sleep(0.25)

    async def quiet(self, seconds):
        """While the task is paused, and the user presses another key: for `seconds`, no model request, no step,
        no label but Paused, the task neither ends nor stops, and the worker keeps running."""
        asked, mark = len(self.model.calls), len(self.events)
        f24()  # the user works while the task waits: that takes over nothing
        await asyncio.sleep(seconds)
        later = self.events[mark:]
        assert len(self.model.calls) == asked, f"the model was asked while paused: {self.where()}"
        assert not self.seen("computer.commands", later), f"a step went to the worker while paused: {self.where()}"
        assert {d["label"] for d in self.seen("computer.label.updated", later)} <= {"Paused"}, self.where()
        assert not self.task.done(), f"the paused task ended: {self.where()}"
        assert self.worker.returncode is None, f"the worker exited while paused: {self.where()}"


@contextlib.asynccontextmanager
async def drive_on_fixture(tmp_path, monkeypatch, model, first, talk=""):
    """Start a Drive task on a private copy of the fixture app and allow it. `first(button)` is the model's first
    reply, written once the fixture's button has an element number. `talk`: the push-to-talk shortcut (Request.talk)."""
    target = "ff-test-" + uuid.uuid4().hex[:12]
    fixture = tmp_path / (target + ".exe")
    shutil.copyfile(Path("clients/target/debug/freefall-fixture.exe"), fixture)
    spawn = asyncio.create_subprocess_exec
    fx = await spawn(str(fixture), "--background-only", stdout=asyncio.subprocess.PIPE)
    run = DriveRun(model)
    tasks = []
    try:
        assert (await fx.stdout.readline()).startswith(b"ready pid=")

        async def presses():
            while line := await fx.stdout.readline():
                if line.startswith(b"pressed "):
                    run.pressed.append(line.strip() == b"pressed name=")  # never the field's text

        tasks.append(asyncio.create_task(presses()))
        monkeypatch.setattr(session, "get_provider", lambda *a, **kw: model)
        original = session.Session.receive

        async def record(self, msg):
            if isinstance(msg, str) and (ev := json.loads(msg))["type"] == "ax.elements" and ev["data"].get("elements"):
                run.button = next(e["n"] for e in ev["data"]["elements"] if e.get("title") == "Press me")
                if not model.calls:
                    model.scripts = [first(run.button)]
            await original(self, msg)

        monkeypatch.setattr(session.Session, "receive", record)
        pid = asyncio.get_running_loop().create_future()

        async def launch(*args, **kwargs):
            run.worker = await spawn(*args, **kwargs)
            pid.set_result(run.worker.pid)
            return run.worker

        monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
        run.desktop = Desktop(Request("Use the button", "lmstudio:fixture", "drive", target, talk=talk), run.notify)
        run.task = asyncio.create_task(run.desktop.run())
        tasks.append(run.task)

        async def allow():
            await allow_fixture(await pid, target, "drive")

        allowed = asyncio.create_task(allow())
        tasks.append(allowed)
        await run.until("Allow this task? never came for the Drive task", allowed.done, 30)
        allowed.result()
        yield run
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if fx.returncode is None:
            fx.kill()
        await fx.wait()


def test_a_user_takeover_pauses_a_drive_task_until_resume(tmp_path, monkeypatch):
    """The user presses a key while a Drive step runs: the task pauses with the worker alive and nothing of that
    reply runs. Resume plans again, telling the model the user had control, and the task finishes."""

    async def check():
        model = FakeProvider()

        def first(button):
            return f'wait 4000\npress #{button}\ndone "pressed before the takeover"\n'

        async with drive_on_fixture(tmp_path, monkeypatch, model, first) as run:
            await run.until("the first step never reached the worker", lambda: "wait 4000" in run.lines(), 30)
            await run.take_over()
            # Longer than what was left of the wait: unpaused, the press after it would have run by now.
            await run.quiet(5)
            assert run.pressed == [], f"a line of the interrupted reply ran: {run.where()}"

            model.scripts = [f'press #{run.button}\ndone "Pressed after the user handed back control"\n']
            asked, mark = len(model.calls), len(run.events)
            run.desktop.resume()  # what Resume on the pill and the panel posts (Panel.resume_task)
            assert await run.desktop.resuming, run.where()
            await run.until("no planner request after Resume", lambda: len(model.calls) > asked, 15)
            labels = [d["label"] for d in run.seen("computer.label.updated", run.events[mark:])]
            assert labels[:2] == ["Resuming", "Thinking"], run.where()
            assert TOOK_OVER in model.calls[asked]["messages"][-1].content
            assert not any(TOOK_OVER in c["messages"][-1].content for c in model.calls[:asked])
            assert await run.result(30) == "Done", run.where()
            await run.until("the fixture never reported the press", lambda: run.pressed, 5, running=False)
            assert run.pressed == [True], f"the button ran {len(run.pressed)} times: {run.where()}"

    asyncio.run(asyncio.wait_for(check(), 120))


def test_esc_twice_stops_a_paused_drive_task(tmp_path, monkeypatch):
    """Taken over while the model thinks, resumed, and taken over again while it thinks once more: the worker
    treats the user's key as a takeover again once the task plans again, and Esc twice stops the paused task."""

    async def check():
        import win32con

        model = FakeProvider(first_token_s=3)  # each reply takes 3 s to start: the user acts while the model thinks
        async with drive_on_fixture(tmp_path, monkeypatch, model, lambda b: f'press #{b}\ndone "pressed"\n') as run:
            await run.until("the model was never asked", lambda: model.calls, 30)
            await run.take_over()
            await run.quiet(4)  # the held reply arrives meanwhile, and none of it runs

            asked = len(model.calls)
            run.desktop.resume()
            assert await run.desktop.resuming, run.where()
            # The turn the takeover cut short before any line ran is planned again, and its reply is held too.
            await run.until("no planner request after Resume", lambda: len(model.calls) > asked, 15)
            await asyncio.sleep(0.5)
            await run.take_over()  # nothing in flight: only the label Thinking makes the user's key a takeover

            asked, mark = len(model.calls), len(run.events)
            user_key(win32con.VK_ESCAPE)
            await asyncio.sleep(0.15)
            user_key(win32con.VK_ESCAPE)
            assert await run.result(10) == "Stopped", run.where()
            stopped = [d for d in run.seen("task.updated", run.events[mark:]) if d["state"] == "stopped"]
            assert stopped, f"the panel was never told the task stopped: {run.where()}"
            assert not run.seen("error"), run.where()
            assert len(model.calls) == asked and run.pressed == [], run.where()

    asyncio.run(asyncio.wait_for(check(), 120))


def test_holding_the_talk_shortcut_in_drive_is_no_takeover_and_another_key_still_is(tmp_path, monkeypatch):
    """The user holds the talk shortcut, as they do to speak an update, while a Drive step runs: the task keeps
    running. Another key then takes over as before, and Esc twice stops the paused task."""

    async def check():
        import win32api
        import win32con

        def key(vk, up=False):
            win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP if up else 0, 0)  # untagged: the user's

        model = FakeProvider()

        def first(b):
            return f'wait 8000\npress #{b}\ndone "pressed"\n'

        async with drive_on_fixture(tmp_path, monkeypatch, model, first, talk="Ctrl + F23") as run:
            await run.until("the first step never reached the worker", lambda: "wait 8000" in run.lines(), 30)
            key(win32con.VK_CONTROL)
            await asyncio.sleep(0.2)
            key(win32con.VK_F23)
            for _ in range(5):  # held: Windows repeats the key while it is down
                await asyncio.sleep(0.1)
                key(win32con.VK_F23)
            key(win32con.VK_CONTROL, up=True)  # Ctrl first, then the key
            await asyncio.sleep(0.1)
            key(win32con.VK_F23, up=True)
            await asyncio.sleep(1.5)
            assert not run.paused(), f"holding the talk shortcut paused the task: {run.where()}"
            assert not run.task.done() and run.worker.returncode is None, run.where()

            await run.take_over()  # another key (F24) still pauses it
            user_key(win32con.VK_ESCAPE)
            await asyncio.sleep(0.15)
            user_key(win32con.VK_ESCAPE)
            assert await run.result(10) == "Stopped", run.where()
            assert run.pressed == [], f"a line ran after the takeover: {run.where()}"

    asyncio.run(asyncio.wait_for(check(), 120))
