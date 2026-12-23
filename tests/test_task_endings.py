"""How a task ends, or goes on, when something in it did not go to plan: no silent stop and no wrong done.

No network, no model, no OS input: real WebSocket frames against a scripted planner, and the test plays the client.
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain_host import as_brain_host
from test_background_recovery import refuse
from test_elements import FIELD, payload
from test_server import ack, client, send

from freefall.brain import loop
from freefall.providers.base import StreamTiming
from freefall.providers.fake import FakeProvider
from freefall.server.dispatch import KEYS_HELD, NEEDS_DRIVE, REFUSED_BEFORE_POST, STOP_REASONS, TYPED_OVER


def to_the_end(
    monkeypatch,
    planner,
    *,
    mode="background",
    errors=(),
    approve=True,
    on_brain=None,
    table=None,
    text="fill in the page",
    **create,
):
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
            await send(ws, "input.text.append", text=text)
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


# ------------------------------------------------------------------ refusals the task goes on after
OPEN_HERE = "bad_command: this client cannot open apps or folders yet"


@pytest.mark.parametrize(
    ("mode", "line", "error"),
    [
        ("background", "click 4 6", "off_target_window"),  # the user's own window lies over the spot
        ("background", 'type "Ada"', "off_target_window"),
        ("background", 'open "FixtureApp"', OPEN_HERE),  # the shared app itself
        ("background", 'type #1 "Ada"', "bad_command: the field is read-only"),
        ("background", 'type #1 "Ada"', "bad_command: element takes no text"),
        ("background", 'type #1 "Ada"', "bad_command: could not read the current field value"),
        (
            "background",
            'type #1 "Ada"',
            "bad_command: the field holds 9000 characters and UI Automation reads 4096; nothing was written",
        ),
        ("drive", "press #1", "element_disabled"),
        ("drive", 'type #1 "Ada"', "bad_command: the field is read-only"),
        ("drive", "press ctrl+/", "key '/' needs a modifier on the target's keyboard layout; use type \"/\""),
        ("drive", "press ctrl+/", "key '/' is not on the target's keyboard layout"),
        ("drive", "press fn", "unsupported Windows key: fn"),
        # Holding the talk shortcut to say an update to the task is no takeover, but the worker sends nothing then.
        ("drive", "click 4 6", KEYS_HELD),
        ("drive", 'type "Ada"', TYPED_OVER),
    ],
)
def test_a_refusal_the_planner_can_work_around_does_not_end_the_task(monkeypatch, mode, line, error):
    monkeypatch.setattr("freefall.server.dispatch.HANDS_OFF_S", 0.0, raising=False)
    script = [f"{line}\npress return\n", "wait 10\n", 'done "ok"\n']
    seen = to_the_end(monkeypatch, script, mode=mode, errors=[(line, error)], table=payload(FIELD))
    assert seen.result.status == "done" and not seen.messages
    assert "press return" not in seen.lines  # planned on the refused line having run
    assert "did not run" in seen.told[1]


def test_refusals_are_the_clients_own_words():
    clients = Path(__file__).parents[1] / "clients"
    source = "".join(
        p.read_text(encoding="utf-8") for crate in ("windows", "core") for p in (clients / crate / "src").rglob("*.rs")
    )
    # Made in dispatch.py, in the desktop, by err("post") and by format!("key {c:?} ...").
    elsewhere = {"no acknowledgement", "copy refused", "post:", "key '"}
    for start in {*REFUSED_BEFORE_POST, *STOP_REASONS} - elsewhere:
        assert f'"{start}' in source, start


# ------------------------------------------------------------------ refusals that end it say what to do
@pytest.mark.parametrize(
    ("mode", "line", "error", "says"),
    [
        ("drive", "click 4 6", "off_target_window", "FixtureApp"),
        ("drive", "press return", "off_target_window: the target app is not in front", "FixtureApp"),
        (
            "drive",
            'type "Ada"',
            "input: SendInput was blocked part way (UIPI or a secure desktop); held keys released",
            "administrator",
        ),
        ("background", "click 4 6", "post: Access is denied. (0x80070005)", "administrator"),
        (
            "background",
            'type #1 "Ada"',
            "insert_unverified: the field did not show the text within 200 ms of the write; the text may or may not "
            "be in the field and was not written again",
            "Check the field",
        ),
        ("background", "press #1", "uia: the target app exited", "closed"),
        ("drive", 'type "Ada"', KEYS_HELD, "Let go"),
        ("background", "click 4 6", "something new", "something new"),
    ],
)
def test_a_refusal_that_ends_the_task_tells_the_user_what_to_do(monkeypatch, mode, line, error, says):
    monkeypatch.setattr("freefall.server.dispatch.HANDS_OFF_S", 0.0, raising=False)
    others = [line, line.replace("Ada", "Eve"), line.replace("Ada", "Bob")]  # past the refusals a task goes on after
    script = [f"{text}\n" for text in others] + ['done "ok"\n']
    errors = [(text, error) for text in others]
    seen = to_the_end(monkeypatch, script, mode=mode, errors=errors, table=payload(FIELD))
    assert seen.result.status == "stopped"
    [message] = seen.messages
    assert says in message and "command failed or denied" not in message
    assert "Ada" not in message and "Eve" not in message  # never what was typed


def test_a_step_the_user_did_not_allow_says_so(monkeypatch):
    seen = to_the_end(monkeypatch, ["press return\n", 'done "ok"\n'], approve=False)
    assert seen.confirms and seen.result.status == "stopped"
    assert "not allowed" in seen.messages[0]


def test_an_instant_command_that_was_refused_says_what_to_do(monkeypatch):
    seen = to_the_end(
        monkeypatch, [], text="scroll down", mode="drive", errors=[("scroll 64 48 0 360", "off_target_window")]
    )
    assert seen.lines == ["scroll 64 48 0 360"]
    assert "Bring it to the front" in seen.messages[0] and "off_target" not in seen.messages[0]


# ------------------------------------------------------------------ a key the client refused is not held
@pytest.mark.parametrize("line", ['type #1 "two words"', "press return"])
def test_a_hold_the_client_refused_does_not_make_later_lines_chords(monkeypatch, line):
    """The gate went on judging every line as if ctrl were down, and asked about ctrl+w for a typed w."""

    def confirms(first):
        with monkeypatch.context() as m:
            script = [f"{first}\n", f"{line}\n", 'done "ok"\n']
            seen = to_the_end(m, script, errors=[("hold ctrl", NEEDS_DRIVE)], table=payload(FIELD))
        assert seen.result.status == "done" and line in seen.lines
        return seen.confirms

    assert confirms("hold ctrl") == confirms("wait 10")


# ------------------------------------------------------------------ a done whose actions were skipped
def test_a_done_after_actions_that_were_only_skipped_does_not_count(monkeypatch):
    """The third copy of actions that changed nothing never runs, so its done is about nothing."""
    seen = to_the_end(monkeypatch, ["click 4 6\n", "click 4 6\n", 'click 4 6\ndone "saved"\n'])
    assert seen.lines.count("click 4 6") == 2 and seen.result.status == "stuck"


# ------------------------------------------------------------------ where the pointer is after skipped lines
def test_a_move_that_never_ran_is_not_where_a_button_goes_down(monkeypatch):
    """The gate judged the press by the element at 100 90 while the pointer was somewhere else."""
    script = ["press alt+x\nmove 100 90\n", "hold mouse\n", 'done "ok"\n']
    seen = to_the_end(monkeypatch, script, errors=[("press alt+x", NEEDS_DRIVE)])
    assert seen.lines == ["press alt+x"] and "needs a move or click first" in seen.messages[0]
