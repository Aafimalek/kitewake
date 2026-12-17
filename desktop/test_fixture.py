"""Opt-in end-to-end test on an isolated interactive Windows runner.

Only an exact match for the worker we spawned and the unique fixture name
can receive a simulated Yes. All model calls are local scripted fixtures.
"""

import asyncio
import json
import os
import shutil
import uuid
from pathlib import Path

import pytest
from engine import Desktop, Request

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
        assert (
            target in message
            and "lmstudio:fixture" in message
            and ("BACKGROUND" if mode == "background" else "No mouse or keyboard input") in message
        )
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
