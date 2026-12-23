"""A menu in Background mode on Windows: the planner sees it open, and a shortcut that cannot work ends no task.

gpt-6.1-terra pressed a menu's name, got a frame in which only the name was lit up, pressed it again and so closed the
menu that had opened meanwhile. With the keyboard it wrote `press alt`, which the Windows client refuses in Background
mode, and that refusal stopped the task. No network, no model, no OS input.
"""

import asyncio
import time
from pathlib import Path

import pytest

from brain_host import as_brain_host
from freefall.brain.prompt import BACKGROUND_HINT, WINDOWS_BACKGROUND_HINT
from freefall.commands import parse_line
from freefall.elements import ElementStore, parse_table
from freefall.server.dispatch import NEEDS_DRIVE, NEEDS_DRIVE_HINT, recoverable
from freefall.types import Frame
from test_background_recovery import ack, planner, refuse
from test_brain import _live
from test_elements import client
from test_server import send, until

W, H = 1000, 800
STYLE = dict(n=1, role="menuitem", title="Style", x=100, y=30, w=60, h=26)
FONT_SIZE = dict(n=2, role="menuitem", title="Font size", x=100, y=60, w=200, h=30)
LIT, OPENED = [100, 30, 60, 26], [100, 30, 200, 180]  # what changed: the name, the menu


def table(seq, *els):
    return parse_table(dict(table=f"t{seq}", frame_seq=seq, frame=[W, H], elements=[dict(e) for e in els]))


def frame(brain, seq, rect):
    f = Frame(b"jpeg", W, H, brain.clock.now(), changed=bool(rect))
    f.meta["changed_rect"] = rect
    brain.ring.push(f)
    f.seq = seq
    return f


def waited(line, rect, *after, next_frame=True):
    """Seconds spent on one more frame after `line`, whose first frame changed `rect` and shows the elements `after`."""

    async def go():
        brain, *_ = _live("done\n")
        brain.elements = ElementStore()
        brain.elements.put(table(1, STYLE))
        brain._table_at_mutation = brain.elements.latest.elements
        cmd = parse_line(line, width=W, height=H, elements=brain.elements.latest)
        first = frame(brain, 10, rect)
        brain.elements.put(table(10, *after))
        if next_frame:
            asyncio.get_running_loop().call_later(0.1, frame, brain, 11, OPENED)
        start = time.perf_counter()
        await brain._past_highlight(cmd, first)
        return time.perf_counter() - start

    return asyncio.run(go())


@pytest.mark.parametrize("line", ["press #1", "click 130 43"])
def test_a_click_that_only_lit_up_its_target_waits_for_the_next_frame(line):
    assert 0.08 < waited(line, LIT, STYLE) < 0.45


def test_that_wait_ends_when_nothing_more_happens():
    assert waited("press #1", LIT, STYLE, next_frame=False) < 1.0


@pytest.mark.parametrize(
    ("line", "rect", "after"),
    [
        ("press #1", LIT, [STYLE, FONT_SIZE]),  # the menu is there
        ("press #1", LIT, [dict(STYLE, value="on")]),  # a ticked box: few pixels, and the result
        ("press #1", OPENED, [STYLE]),  # much changed, also when the elements do not say so
        ('type #1 "Ada"', LIT, [STYLE]),  # not a click
    ],
)
def test_a_result_on_the_first_frame_is_not_waited_for(line, rect, after):
    assert waited(line, rect, *after) < 0.08


def test_a_shortcut_in_background_is_explained_and_the_task_goes_on(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [["press alt", "press down"], ["click 10 10"], ['done "opened"']], seen)

    async def run():
        async with client("background", platform="windows") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="set the font size to 18 in the Style menu")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"].startswith("press ")
            await refuse(ws, first, NEEDS_DRIVE)
            second = (await until(ws, "computer.commands"))["cmds"][0]
            assert second["line"] == "click 10 10"  # not the key after it: that was written for an open menu
            await ack(ws, second)
            assert not s.stopped

    asyncio.run(run())
    assert WINDOWS_BACKGROUND_HINT in seen[0][1] and BACKGROUND_HINT not in seen[0][1]
    assert NEEDS_DRIVE_HINT in seen[1][1]


def test_that_refusal_is_the_clients_own_text_and_ends_a_drive_task_as_before():
    source = Path(__file__).parents[1] / "clients/windows/src/background.rs"
    assert f'"{NEEDS_DRIVE}"' in source.read_text(encoding="utf-8")
    assert recoverable(NEEDS_DRIVE, "background") == NEEDS_DRIVE_HINT
    assert recoverable(NEEDS_DRIVE, "drive") is None and recoverable("bad_command: no point", "background") is None
