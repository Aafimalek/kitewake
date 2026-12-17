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


async def allow_fixture(worker_pid, target):
    import win32con
    import win32gui
    import win32process

    while True:
        await asyncio.sleep(0.1)
        hwnd = win32gui.FindWindow("#32770", "Freefall • Allow this task?")
        if not hwnd or win32process.GetWindowThreadProcessId(hwnd)[1] != worker_pid:
            continue
        texts = []
        win32gui.EnumChildWindows(hwnd, lambda h, _, texts=texts: texts.append(win32gui.GetWindowText(h)), None)
        message = " ".join(texts)
        assert target in message and "lmstudio:fixture" in message and "BACKGROUND" in message
        win32gui.PostMessage(win32gui.GetDlgItem(hwnd, win32con.IDYES), win32con.BM_CLICK, 0, 0)
        return


def test_native_private_task(tmp_path, monkeypatch):
    async def check():
        target = "ff-test-" + uuid.uuid4().hex[:12]
        fixture = tmp_path / (target + ".exe")
        shutil.copyfile(Path("clients/target/debug/freefall-fixture.exe"), fixture)
        spawn = asyncio.create_subprocess_exec
        fx = await spawn(str(fixture), stdout=asyncio.subprocess.PIPE)
        try:
            assert (await fx.stdout.readline()).startswith(b"ready pid=")
            model = FakeProvider()
            monkeypatch.setattr(session, "get_provider", lambda *a, **kw: model)
            original = session.Session.receive

            async def record(self, msg):
                if (
                    isinstance(msg, str)
                    and (ev := json.loads(msg))["type"] == "ax.elements"
                    and ev["data"].get("elements")
                ):
                    els = ev["data"]["elements"]
                    assert "fixture-secret" not in msg
                    (field,) = [e["n"] for e in els if e["role"] == "field"]
                    button = next(e["n"] for e in els if e.get("title") == "Press me")
                    model.scripts = [
                        f'type #{field} "hello from freefall"\npress #{button}\ndone "typed and pressed"\n'
                    ]
                await original(self, msg)

            monkeypatch.setattr(session.Session, "receive", record)
            pid = asyncio.get_running_loop().create_future()

            async def launch(*args, **kwargs):
                p = await spawn(*args, **kwargs)
                pid.set_result(p.pid)
                return p

            monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)

            async def allow():
                await allow_fixture(await pid, target)

            req = Request("fill in the name and press the button", "lmstudio:fixture", "background", target)
            desktop = Desktop(req, lambda *_: None)
            result, _ = await asyncio.gather(desktop.run(), allow())
            assert result == "Done"
            assert b"pressed name=hello from freefall" in await fx.stdout.readline()
        finally:
            if fx.returncode is None:
                fx.kill()
            await fx.wait()

    asyncio.run(asyncio.wait_for(check(), 45))
