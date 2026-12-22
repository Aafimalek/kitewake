"""A done written in the reply that also acted is a claim: the next planner turn starts on the result as before,
and a faster check looks at the same screen meanwhile. Whichever answers first decides.

The planner writes such a done before any of its lines ran, and the offline decider answers 0.5 to every
step_done, so without this a save that failed or a dialog that opened after the last click was reported
as done (whole-task bench: 4 of 4). No network, no model, no OS input: the test plays the client.
"""

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from test_chatgpt_provider import FRAME, MemoryTransport, fake_codex, numbered_codex
from test_elements import client as app_client
from test_pause_resume import planner_for
from test_server import frame, send, until

from freefall.brain import done_check, loop
from freefall.brain.done_check import DoneCheck, Typed, commits, for_planner, reads_otherwise
from freefall.brain.prompt import DONE_IN_REPLY as ASKS
from freefall.commands import parse_line
from freefall.config import Config
from freefall.elements import parse_table
from freefall.providers import chatgpt
from freefall.providers.base import Message, ProviderError
from freefall.providers.fake import FakeProvider

ACT_AND_DONE = 'click 4 6\ndone "saved"\n'
SLOW = 5.0  # a second planner reply that never beats the check


class Check:
    """Answers in order; an exception is raised. `during` runs while the model looks."""

    def __init__(self, *answers, during=None):
        self.answers, self.during, self.asked, self.cancelled = list(answers), during, [], False
        self.brain = None
        self.offered, self.begun, self.turns = True, 0, 0
        self.planner_is_asked = asyncio.Event()
        self.planner_is_asked.set()

    def begin(self):
        self.begun += 1

    def available(self):
        return self.offered

    def next_turn(self):
        self.turns += 1

    async def planner_asked(self):
        await self.planner_is_asked.wait()

    async def shown(self, context, frame):
        self.asked.append((context, frame.seq))
        try:
            if self.during is not None:
                await self.during(len(self.asked))
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return ("it is on screen" if answer is True else answer) or ""


class Planner(FakeProvider):
    """Its second reply, the turn that runs beside the check, comes after `second_s`."""

    def __init__(self, script, second_s):
        super().__init__(script=script)
        self.second_s = second_s

    async def stream(self, *args, **kwargs):
        self.first_token_s = self.second_s if len(self.calls) == 1 else 0.0
        async for chunk in super().stream(*args, **kwargs):
            yield chunk


class Streamed(FakeProvider):
    """Its second reply is written piece by piece, as Codex streams it (#69): (seconds before it, text)."""

    def __init__(self, script, pieces):
        super().__init__(script=script)
        self.pieces = pieces

    async def stream(self, *args, **kwargs):
        if len(self.calls) != 1:
            async for chunk in super().stream(*args, **kwargs):
                yield chunk
            return
        self.calls.append({"messages": args[0]})
        for seconds, text in self.pieces:
            await asyncio.sleep(seconds)
            yield text


def els(*rows):
    """An element table's rows: (role, title, value)."""
    return [
        dict(
            n=n, role=role, x=4, y=2 + 9 * n, w=60, h=8, **{k: v for k, v in (("title", title), ("value", value)) if v}
        )
        for n, (role, title, value) in enumerate(rows, 1)
    ]


async def table(ws, rows, seq):
    await send(ws, "ax.elements", table=f"t{seq}", frame_seq=seq, frame=[128, 96], elements=rows)


def run_task(monkeypatch, script, check, second_s, still=False, before=None, after=None, shown=(), **config):
    """Run one Background task to its end; each action changes the screen, unless it is `still`. before, after: the
    app's elements when the task starts and with every frame since. shown: per press of an element, the typed
    lines whose field the client saw showing exactly their text right before it, or what it says of them."""
    fake = Streamed(script, second_s) if isinstance(second_s, list) else Planner(script, second_s)
    planner = planner_for(monkeypatch, fake)
    monkeypatch.setattr(done_check, "for_planner", lambda *_: check)
    seen = SimpleNamespace(planner=planner, lines=[], result=None)
    original = loop.Brain._run

    async def _run(self, task):
        check.brain = self
        vars(self.cfg).update(config)
        seen.result = await original(self, task)
        return seen.result

    monkeypatch.setattr(loop.Brain, "_run", _run)

    async def run():
        ids, presses = {}, iter(shown)
        async with app_client() as (ws, _):
            seq = 18
            if before is not None:
                await table(ws, before, 17)
            await send(ws, "input.text.append", text="save the form")
            async with asyncio.timeout(4):  # less than a SLOW reply: only the check can end such a task
                while True:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "confirm.request":  # typing where the client did not say what has focus
                        await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=True)
                    if kind == "computer.commands":
                        cmd = data["cmds"][0]
                        seen.lines.append(cmd["line"])
                        ids[cmd["line"]] = cmd["cmd_id"]
                        observed = {"via": "ax-press"}
                        if cmd["line"].startswith("press #") and (said := next(presses, ())):
                            named = [ids.get(line, line) for line in said] if isinstance(said, tuple) else said
                            observed["typed_shown"] = named
                        result = dict(cmd_id=cmd["cmd_id"], at=1, ok=True, observed=observed)
                        await send(ws, "computer.command.results", results=[result])
                        if not still and not cmd["line"].startswith("done"):
                            await asyncio.sleep(0.03)
                            await ws.send(frame(seq, ("gray", "navy", "olive", "teal")[seq % 4]))
                            if after is not None:
                                await table(ws, after, seq)
                            seq += 1
                    if kind == "task.updated" and data["state"] in ("done", "stopped"):
                        return

    asyncio.run(run())
    return seen


def context(planner, call):
    return planner.calls[call]["messages"][-1].content


def test_a_confirmed_claim_ends_the_task_and_the_planners_turn_never_acts(monkeypatch):
    check = Check(True)
    seen = run_task(monkeypatch, [ACT_AND_DONE, "click 9 9\n"], check, SLOW)
    assert (seen.result.status, seen.result.summary, seen.result.turns) == ("done", "saved", 1)
    assert seen.lines == ["click 4 6", 'done "saved"']
    [(asked, seq)] = check.asked
    assert seq == 18  # the screen after the click, not the one it was planned on
    assert asked.startswith("Task: save the form") and "click 4 6 (ok)" in asked


def test_a_claim_the_check_does_not_see_waits_for_the_planner(monkeypatch):
    check = Check(False)
    seen = run_task(monkeypatch, [ACT_AND_DONE, "click 9 9\n", 'done "saved"\n'], check, 0.3)
    assert seen.lines == ["click 4 6", 'done "saved"', "click 9 9", 'done "saved"']
    assert "done" not in check.asked[0][0].partition("Commands that ran:")[2]  # the claim is no evidence for itself


def test_the_planner_beside_the_check_reads_exactly_what_it_reads_without_one(monkeypatch):
    """With the premature done in its history and a note on it, the planner once wrote done on a screen where
    it otherwise acted again."""

    def second_prompt(check, first_reply):
        with monkeypatch.context() as m:
            seen = run_task(m, [first_reply, 'done "saved"\n'], check, 0.2)
        system, user = (message.content for message in seen.planner.calls[1]["messages"])
        return system, re.sub(r"captured at t=[0-9.]+s|#[0-9]{9,} ", "", user)  # the frame's time, the task's id

    beside, plain = Check(False), Check()
    plain.offered = False
    assert second_prompt(beside, ACT_AND_DONE) == second_prompt(plain, "click 4 6\n")
    assert len(beside.asked) == 1


def test_the_invitation_leaves_the_system_prompt_alone(monkeypatch):
    """Codex threads are set up ahead for one system prompt. A second one would cost the next step its 0.5 s."""
    seen = run_task(monkeypatch, [ACT_AND_DONE, "click 9 9\n", 'done "saved"\n'], Check(False), 0.2)
    assert len({call["messages"][0].content for call in seen.planner.calls}) == 1
    assert [ASKS in context(seen.planner, i) for i in range(3)] == [True, False, True]  # not beside the check


def test_the_check_waits_until_the_planner_beside_it_was_asked(monkeypatch):
    """Whatever holds the planner's request up, the check's never goes out before it."""
    check = Check(True)
    check.planner_is_asked.clear()
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "looked"\n'], check, 0.3)
    assert check.asked == [] and check.turns == 1 and seen.result.summary == "looked"


def test_a_done_without_a_summary_reports_what_the_check_saw(monkeypatch):
    seen = run_task(monkeypatch, ["click 4 6\ndone\n"], Check("Contact added.\n3 contacts"), SLOW)
    assert (seen.result.status, seen.result.summary) == ("done", "Contact added. 3 contacts")


@pytest.mark.parametrize("check_ends", ["no", "error", "cancelled"])
def test_a_done_judged_before_a_late_dialog_opened_gets_one_more_look(monkeypatch, check_ends):
    """The dialog opens after the planner's frame was taken and before its done arrives."""

    async def dialog_opens(look):
        if look == 1:
            await check.brain.executor.s.receive(frame(30, "red"))
        if check_ends == "cancelled":
            await asyncio.sleep(60)

    answers = {"no": [False, False], "error": [RuntimeError("no answer")], "cancelled": []}[check_ends]
    check = Check(*answers, during=dialog_opens)
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "stale"\n', 'say "Restart now?"\n'], check, 0.3)
    assert (seen.result.status, seen.result.summary) == ("asked", "Restart now?")
    assert "stale" not in context(seen.planner, 2)


def test_on_the_last_turn_a_done_judged_before_a_late_dialog_is_unverified(monkeypatch):
    async def dialog_opens(look):
        await check.brain.executor.s.receive(frame(30, "red"))

    check = Check(False, False, during=dialog_opens)
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "stale"\n'], check, 0.3, max_turns=2)
    assert seen.result.status == "unverified"


KEYS = ("release shift", 'type "x"')


@pytest.mark.parametrize("line", ["wait 10", "move 4 6", "release shift", 'type "x"', "click 4 6"])
def test_a_done_after_any_line_that_can_change_the_screen_gets_a_look(monkeypatch, line):
    """wait, move and release are not in MUTATING, and their done was once taken without a look."""
    check = Check(False)
    seen = run_task(monkeypatch, [f'{line}\ndone "blind"\n', 'done "looked"\n'], check, 0.1)
    assert seen.result.summary == "looked" and len(check.asked) == (line not in KEYS)  # the planner's look, or both


FORM = els(("field", "City", ""), ("button", "Save", ""))


@pytest.mark.parametrize(
    "lines",
    [
        'type #1 "Arlington"',  # the recorded screen: the check said "Arlington is entered" of an empty field, 3 of 3
        'click 4 6\ntype "Water plants"',  # a note: there is nothing to save, so nothing else would show it is missing
        'click 4 6\ntype "Water plants"\npress return',  # only a new line there
        'type #1 "Arlington"\npress tab',
        'type "Water plants"\nwait 10',
        'type "Water plants"\nmove 4 6',
        "press ctrl+s",
        "press ctrl+v\nclick 4 6",  # a paste can miss its field as well
        'type #1 "Arlington"\npress #2',  # a form saved without the city says "Contact saved" as well
        'type #1 "Arlington"\nclick 4 6\nscroll 4 6 0 120',
        "hold shift",
        "click 4 6\nrelease shift",
    ],
)
def test_after_any_typing_or_key_press_the_planner_looks_itself(monkeypatch, lines):
    """The check reads the commands along with the screen, and took typed text for text on the screen."""
    check = Check(True)  # what it might say, wrongly
    seen = run_task(monkeypatch, [f"{lines}\ndone\n", 'done "looked"\n'], check, 0.1, before=FORM, after=FORM)
    assert check.asked == [] and seen.result.summary == "looked"


@pytest.mark.parametrize("line", ["press #2", "click 4 6", "scroll 4 6 0 120", "click 4 6\npress #2"])
def test_after_a_click_or_an_element_press_the_check_looks(monkeypatch, line):
    seen = run_task(monkeypatch, [f"{line}\ndone\n"], Check("Saved"), SLOW, before=FORM, after=FORM)
    assert seen.result.summary == "Saved"


CONTACT = [("field", "Name", ""), ("field", "City", ""), ("button", "Save", ""), ("text", "2 contacts", "")]
NAME, CITY = 'type #1 "Grace Hopper"', 'type #2 "Arlington"'
SAVE = f"{NAME}\n{CITY}\npress #3\ndone\n"
SAVED = els(*CONTACT[:3], ("text", "Contact saved", ""))  # the form is empty again


def test_a_form_whose_texts_were_in_their_fields_when_it_was_saved_gets_a_check(monkeypatch):
    seen = run_task(
        monkeypatch, [SAVE], Check("Contact saved"), SLOW, before=els(*CONTACT), after=SAVED, shown=[(NAME, CITY)]
    )
    assert (seen.result.status, seen.result.summary) == ("done", "Contact saved")


def test_a_proved_form_is_looked_at_again_when_its_row_appears_late(monkeypatch):
    async def row_appears(look):
        if look == 1:
            await check.brain.executor.s.receive(frame(30, "red"))
            rows = els(*CONTACT[:3], ("row", "Grace Hopper", ""))
            check.brain.elements.receive(dict(table="t30", frame_seq=30, frame=[128, 96], elements=rows))

    check = Check(False, "Contact saved", during=row_appears)
    seen = run_task(monkeypatch, [SAVE], check, SLOW, before=els(*CONTACT), after=SAVED, shown=[(NAME, CITY)])
    assert len(check.asked) == 2 and seen.result.summary == "Contact saved"


@pytest.mark.parametrize(
    "shown",
    [
        (),  # an older client, or one that saw neither text in its field
        (NAME,),  # the country typed after the city cleared it, or the city became "Old Arlington"
        (CITY,),
        "all",
        ["", None, 1],
        {"typed": True},
        True,
    ],
)
def test_a_form_saved_without_proof_for_every_text_is_left_to_the_planner(monkeypatch, shown):
    script, check = [SAVE, 'done "looked"\n'], Check("Contact saved")
    seen = run_task(monkeypatch, script, check, 0.1, before=els(*CONTACT), after=SAVED, shown=[shown])
    assert check.asked == [] and seen.result.summary == "looked"


KEYS_X = 'type "x"'


@pytest.mark.parametrize(
    "lines, shown",
    [
        ([NAME, "press #3", CITY, "press #3"], [(NAME,), (CITY,)]),  # the last press proves its own form only
        ([NAME, CITY, "press #3", "click 4 6"], [(NAME, CITY)]),  # and something else came last
        ([NAME, CITY, "press #3", "scroll 4 6 0 120"], [(NAME, CITY)]),
        ([NAME, CITY, "click 34 33"], []),  # a pixel on Save: the client reads no field before a click
        ([NAME, "press tab", CITY, "press #3"], [(NAME, CITY)]),  # any other key, as without proof
        ([NAME, KEYS_X, "press #3"], [(NAME, KEYS_X, "")]),  # keys go to no known field, whatever a client says
        ([NAME, CITY], []),
    ],
)
def test_a_proof_is_for_typing_into_elements_and_then_pressing_the_button(monkeypatch, lines, shown):
    script, check = ["\n".join([*lines, "done\n"]), 'done "looked"\n'], Check("Contact saved")
    seen = run_task(monkeypatch, script, check, 0.1, before=els(*CONTACT), after=SAVED, shown=shown)
    assert check.asked == [] and seen.result.summary == "looked"


def test_a_wait_after_the_button_keeps_the_proof(monkeypatch):
    script = [f"{NAME}\npress #3\nwait 10\ndone\n"]
    seen = run_task(
        monkeypatch, script, Check("Contact saved"), SLOW, before=els(*CONTACT), after=SAVED, shown=[(NAME,)]
    )
    assert seen.result.summary == "Contact saved"


def test_a_form_left_by_another_button_is_left_to_the_planner(monkeypatch):
    form = els(*CONTACT[:2], ("button", "Start over", ""))
    script, check = [SAVE, 'done "looked"\n'], Check("The form is empty")
    seen = run_task(monkeypatch, script, check, 0.1, before=form, after=form, shown=[(NAME, CITY)])
    assert check.asked == [] and seen.result.summary == "looked"


def pressed(role="button", **names):
    row = dict(els((role, "", ""))[0], **names)
    return parse_line("press #1", elements=parse_table(dict(table="t", frame_seq=1, frame=[128, 96], elements=[row])))


@pytest.mark.parametrize(
    "name",
    ["Save", "SAVE", "Save changes", "Save & close", "Add", "Add contact", "Add to cart", "Submit", "Submit order"]
    + ["Send", "Send message", "Create account", "Apply", "Apply now", "OK", "Ok", "Okay", "Done"],
)
def test_a_button_whose_name_says_it_commits_the_form(name):
    assert commits(pressed(title=name)) and commits(pressed(label=name))


@pytest.mark.parametrize(
    "name",
    [
        "Start over",
        "Refresh",
        "×",
        "Leeren",
        "删除",
        "Clear",
        "Reset",
        "Cancel",
        "Close",
        "Next",
        "Speichern",
        "保存",
        "",
    ]
    + ["Add new", "Create new contact", "Add another", "Send nothing", "Save as...", "Don't save", "Do not save"]
    + [
        "Save without contact",
        "Apply and reset",
        "Discard",
        "Saved items",
        "Address",
        "Sender",
        "OK, clear it",
        "Done?",
    ],
)
def test_any_other_name_proves_nothing(name):
    assert not commits(pressed(title=name))


def test_what_else_a_button_says_can_take_the_proof_back():
    assert commits(pressed(title="Save", label="Save this contact (Ctrl+S)"))
    assert commits(pressed(title="OK", dialog="New contact Name City"))
    assert not commits(pressed(title="Done", label="Discard this contact"))
    assert not commits(pressed(title="OK", dialog="Discard changes? They will be lost."))
    assert not commits(pressed(title="OK", dialog="Leave page? Your changes are not saved."))
    assert not commits(pressed(title="×", label="Save"))
    assert not commits(pressed(id="save"))  # nobody reads an id
    for role in ("link", "menuitem", "checkbox", "tab", "text"):
        assert not commits(pressed(role, title="Save"))
    assert not commits(parse_line("click 4 6", width=128, height=96))


def table_of(*rows):
    return parse_table(dict(table="t", frame_seq=1, frame=[128, 96], elements=els(*rows)))


@pytest.mark.parametrize(
    "after, otherwise",
    [
        ([("field", "Quantity", "")], False),  # cleared by the save
        ([("field", "Quantity", "5")], False),
        ([("text", "Saved", "")], False),  # the form closed
        ([("field", "Quantity", "15")], True),  # raised when the field lost the focus
        ([("field", "Quantity", "5 pcs")], True),
        ([("field", "Quantity", "•")], True),
        ([("text", "Not saved", ""), ("field", "Quantity", "15")], True),  # it moved
        ([("field", "Quantity: at least 15", "15")], True),  # it has another name, in the same place
    ],
)
def test_a_field_that_reads_otherwise_after_the_save(after, otherwise):
    typed = [Typed(table_of(("field", "Quantity", "")).get(1), "5")]
    assert reads_otherwise(typed, table_of(*after)) is otherwise


def test_only_line_breaks_and_spaces_the_table_folds_may_differ_after_the_save():
    typed = [Typed(table_of(("field", "Note", "")).get(1), "Two\n  lines")]
    assert not reads_otherwise(typed, table_of(("field", "Note", "Two\r\n  lines")))
    assert reads_otherwise(typed, table_of(("field", "Note", "two lines")))


@pytest.mark.parametrize("city", ["ARLINGTON", "Arling"])
def test_a_yes_does_not_count_when_the_app_changed_a_text_on_the_save(monkeypatch, city):
    after = els(CONTACT[0], ("field", "City", city), CONTACT[2], ("text", "Contact saved", ""))
    script, check = [SAVE, 'done "looked"\n'], Check("Contact saved")
    seen = run_task(monkeypatch, script, check, 0.3, before=els(*CONTACT), after=after, shown=[(NAME, CITY)])
    assert len(check.asked) == 1 and seen.result.summary == "looked"


def test_a_yes_after_typing_waits_for_the_apps_elements_after_the_save(monkeypatch):
    """The client sent none since, so whether the app changed a text is not known."""
    script, check = [SAVE, 'done "looked"\n'], Check("Contact saved")
    seen = run_task(monkeypatch, script, check, 0.8, before=els(*CONTACT), shown=[(NAME, CITY)])
    assert len(check.asked) == 1 and seen.result.summary == "looked"


def test_on_the_last_turn_a_done_after_typing_is_unverified(monkeypatch):
    check = Check(True)
    seen = run_task(monkeypatch, ['click 4 6\ntype "Water plants"\ndone\n'], check, SLOW, max_turns=1)
    assert check.asked == [] and seen.result.status == "unverified"


@pytest.mark.parametrize("line", ['say "Saved."', 'note "saved"', "inspect 0 0 40 40"])
def test_a_done_after_lines_that_change_nothing_was_written_looking_at_the_result(monkeypatch, line):
    check = Check()
    seen = run_task(monkeypatch, [f'{line}\ndone "saved"\n'], check, 0.0)
    assert seen.result.status == "done" and len(seen.planner.calls) == 1 and check.asked == []


def test_a_done_after_a_skipped_third_copy_of_the_same_actions_does_not_count(monkeypatch):
    """The repeat guard skips the actions, so nothing of that reply ran, and its done was taken without a look."""
    script = ['type "x"\ndone "blind"\n'] * 3
    seen = run_task(monkeypatch, script, Check(False, False, False), 0.05, still=True, app_response_timeout_s=0.05)
    assert len(seen.planner.calls) == 3 and seen.result.status == "stuck"


@pytest.mark.parametrize("done", ['finish "saved"', 'Done "saved"', "- done saved"])
def test_every_spelling_of_done_is_taken_back(monkeypatch, done):
    check = Check(False)
    seen = run_task(monkeypatch, [f"click 4 6\n{done}\n", 'done "looked"\n'], check, 0.1)
    assert "saved" not in check.asked[0][0]
    assert "saved" not in context(seen.planner, 1) and "click 4 6 (ok)" in context(seen.planner, 1)


def test_the_planner_decides_when_it_replies_before_the_check(monkeypatch):
    """A slow check never makes the task slower than the planner's own look at the result."""
    check = Check(True, during=lambda look: asyncio.sleep(60))
    seen = run_task(monkeypatch, [ACT_AND_DONE, "click 9 9\n", 'done "saved"\n'], check, 0.2)
    assert seen.lines[2:] == ["click 9 9", 'done "saved"'] and check.cancelled


def test_after_a_failed_check_a_claimed_done_still_gets_a_planner_look(monkeypatch):
    script = [ACT_AND_DONE, 'click 8 9\ndone "saved"\n', 'done "looked"\n']
    seen = run_task(monkeypatch, script, check := Check(RuntimeError("no answer")), 0.2)
    assert len(check.asked) == 1  # not asked again in this run
    assert seen.result.summary == "looked" and len(seen.planner.calls) == 3
    assert [ASKS in context(seen.planner, i) for i in range(3)] == [True, False, False]


def test_a_claim_nobody_invited_is_not_sent_to_a_model_codex_does_not_offer(monkeypatch):
    """The planner can write such a done unasked. The next turn then looks at the result alone."""
    check = Check()
    check.offered = False
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "looked"\n'], check, 0.1)
    assert check.asked == [] and seen.result.summary == "looked"


def test_a_model_codex_refused_in_this_run_is_not_asked_again(monkeypatch):
    async def refused(look):
        check.offered = False

    check = Check(False, during=refused)
    script = [ACT_AND_DONE, 'click 8 9\ndone "saved"\n', 'done "looked"\n']
    seen = run_task(monkeypatch, script, check, 0.2)
    assert len(check.asked) == 1 and seen.result.summary == "looked"


def test_on_the_last_turn_the_user_reads_what_the_check_saw(monkeypatch):
    seen = run_task(monkeypatch, ["click 4 6\ndone\n"], Check("Contact added. 3 contacts"), SLOW, max_turns=1)
    assert (seen.result.status, seen.result.summary) == ("done", "Contact added. 3 contacts")


@pytest.mark.parametrize("how", ["update", "takeover"])
def test_the_user_is_heard_before_codex_has_the_planners_request(monkeypatch, how):
    """The check waits for that request. The user's words must not wait with it."""
    waited = []

    async def never_accepted():
        began = asyncio.get_running_loop().time()
        later.append(asyncio.create_task(user_acts()))
        try:
            await asyncio.sleep(60)
        finally:
            waited.append(asyncio.get_running_loop().time() - began)

    async def user_acts():
        await asyncio.sleep(0.1)
        if how == "update":
            assert check.brain.steer("and close it")
        else:
            check.brain.interrupt("user input")
        await asyncio.sleep(0.05)
        await check.brain.executor.s.receive(frame(30, "red"))

    later, check = [], Check()
    check.planner_asked = never_accepted
    run_task(monkeypatch, [ACT_AND_DONE, 'done "saved"\n', 'done "again"\n'], check, 1.5)
    assert check.asked == [] and waited[0] < 0.6  # not the 1.5 s the planner's reply took


def test_without_the_model_the_run_is_as_without_a_check(monkeypatch):
    check = Check()
    check.offered = False
    seen = run_task(monkeypatch, ["click 4 6\n", 'done "saved"\n'], check, 0.0)
    assert check.asked == [] and seen.lines == ["click 4 6", 'done "saved"']
    assert not any(ASKS in context(seen.planner, i) for i in range(2))


@pytest.mark.parametrize("planner_ms", [0, 5, 10, 15, 20, 30, 45, 60])
def test_a_yes_and_a_first_planner_line_that_meet_never_both_act(monkeypatch, planner_ms):
    check = Check(True, during=lambda look: asyncio.sleep(0.02))
    script = [ACT_AND_DONE, "click 9 9\n", 'done "planner"\n']
    seen = run_task(monkeypatch, script, check, planner_ms / 1000)
    outcome = (seen.result.summary, "click 9 9" in seen.lines)
    assert outcome in (("saved", False), ("planner", True))


def test_the_first_streamed_line_decides_and_a_yes_during_the_rest_is_ignored(monkeypatch):
    check = Check(True, during=lambda look: asyncio.sleep(0.15))
    pieces = [(0.05, "move 9 9\n"), (0.3, "click 9 9\n")]
    seen = run_task(monkeypatch, [ACT_AND_DONE, "", 'done "planner"\n'], check, pieces)
    assert seen.lines[2:4] == ["move 9 9", "click 9 9"] and seen.result.summary == "planner"
    assert check.cancelled


def test_a_yes_during_the_first_streamed_line_ends_the_task_and_that_line_never_runs(monkeypatch):
    check = Check(True, during=lambda look: asyncio.sleep(0.15))
    pieces = [(0.05, "click 9"), (3.0, " 9\n")]
    seen = run_task(monkeypatch, [ACT_AND_DONE, ""], check, pieces)
    assert seen.result.summary == "saved" and len(seen.lines) == 2


@pytest.mark.parametrize("line_ms", [5, 10, 15, 20, 25, 30, 40])
def test_a_yes_that_meets_a_streamed_line_never_acts_beside_it(monkeypatch, line_ms):
    check = Check(True, during=lambda look: asyncio.sleep(0.02))
    pieces = [(line_ms / 1000, "click 9 9\n"), (0.05, "wait 10\n")]
    seen = run_task(monkeypatch, [ACT_AND_DONE, "", 'done "planner"\n'], check, pieces)
    assert (seen.result.summary, "click 9 9" in seen.lines) in (("saved", False), ("planner", True))


@pytest.mark.parametrize("winner, loser", [("planner", "check"), ("check", "planner")])
def test_the_first_answer_is_the_only_one(winner, loser):
    async def go():
        first = loop.FirstAnswer()
        return first.take(winner), first.take(loser), first.take(winner), first.taken.is_set()

    assert asyncio.run(go()) == (True, False, True, True)


def test_a_screen_that_changes_during_the_check_is_looked_at_again(monkeypatch):
    async def late_dialog(look):
        if look == 1:
            await check.brain.executor.s.receive(frame(30, "red"))

    check = Check(True, False, during=late_dialog)
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "saved"\n'], check, 0.4)
    assert [seq for _, seq in check.asked] == [18, 30]
    assert len(seen.planner.calls) > 1 and len(seen.lines) > 2  # the yes was on the screen before the dialog


def test_a_yes_on_a_screen_that_keeps_changing_does_not_count(monkeypatch):
    """The second look is the last one, and its screen is gone too by the time it answers."""

    async def another_window(look):
        await check.brain.executor.s.receive(frame(29 + look, ("red", "blue")[look - 1]))

    check = Check(True, True, during=another_window)
    seen = run_task(monkeypatch, [ACT_AND_DONE], check, SLOW, max_turns=1)
    assert len(check.asked) == 2 and seen.result.status == "unverified"


def test_a_frame_the_ring_dropped_counts_as_a_change():
    """A check slower than the ring (8 frames, about 3 s) once missed a dialog that opened meanwhile."""
    still = [SimpleNamespace(seq=n, changed=False) for n in range(10, 18)]
    brain = SimpleNamespace(ring=SimpleNamespace(latest=lambda n: still[-n:]))
    assert loop.Brain._changed_since(brain, SimpleNamespace(seq=9))
    assert not loop.Brain._changed_since(brain, SimpleNamespace(seq=10))


def test_an_update_during_the_check_voids_the_claim(monkeypatch):
    later = []

    async def newer_frame():  # the turn with the update waits for one
        await asyncio.sleep(0.1)
        await check.brain.executor.s.receive(frame(30, "red"))

    async def steer(look):
        later.append(asyncio.create_task(newer_frame()))  # the update cancels this check
        assert check.brain.steer("and close it")
        await asyncio.sleep(0.01)

    check = Check(True, during=steer)
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "saved"\n', 'done "saved and closed"\n'], check, 0.5)
    assert seen.result.summary == "saved and closed"
    assert "and close it" in context(seen.planner, 2)


def test_a_takeover_during_the_check_voids_the_claim(monkeypatch):
    async def take_over(look):
        check.brain.interrupt("user input")

    check = Check(True, during=take_over)
    seen = run_task(monkeypatch, [ACT_AND_DONE, 'done "saved"\n', 'done "checked"\n'], check, 0.5)
    assert seen.result.summary == "checked"  # planned again on the user's screen


@pytest.mark.parametrize("how", ["pause", "update"])
def test_the_user_ends_the_check_of_the_last_turn_at_once(monkeypatch, how):
    """No planner turn runs beside it there, so nothing else would have ended it before its timeout."""

    async def user_acts(look):
        assert check.brain.pause() if how == "pause" else check.brain.steer("and close it")
        await asyncio.sleep(60)

    check = Check(during=user_acts)
    seen = run_task(monkeypatch, [ACT_AND_DONE], check, SLOW, max_turns=1)  # ends within run_task's 4 s
    assert check.cancelled and seen.result.status != "done"


def test_a_pause_during_the_check_cancels_both_looks_until_resume(monkeypatch):
    """The client's NACK pauses the run: the check and the planner's request end, and no model is asked while paused."""
    looking = asyncio.Event()

    async def look_on(look):
        looking.set()
        await asyncio.sleep(60)

    check = Check(True, during=look_on)
    planner = planner_for(monkeypatch, Planner([ACT_AND_DONE, "click 9 9\n", 'done "ok"\n'], SLOW))
    closed = []
    stream = Planner.stream

    async def tracked(self, *args, **kwargs):
        try:
            async for chunk in stream(self, *args, **kwargs):
                yield chunk
        except (asyncio.CancelledError, GeneratorExit):
            closed.append(len(self.calls))
            raise

    monkeypatch.setattr(Planner, "stream", tracked)
    monkeypatch.setattr(done_check, "for_planner", lambda *_: check)
    monkeypatch.setattr("freefall.server.session.RESUME_GRACE_S", 0.0)

    async def run():
        async with app_client() as (ws, s):
            s.capabilities.add("pause")
            await send(ws, "input.text.append", text="save the form")
            for color in ("gray", None):
                cmd = (await until(ws, "computer.commands"))["cmds"][0]
                await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True)])
                if color:
                    await asyncio.sleep(0.03)
                    await ws.send(frame(17 + 1, color))
            await asyncio.wait_for(looking.wait(), 3)
            await asyncio.sleep(0.05)
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            await asyncio.sleep(0.2)
            assert check.cancelled and closed == [2]  # the check, and the planner's second request
            asked, calls = len(check.asked), len(planner.calls)
            await asyncio.sleep(0.3)
            assert (len(check.asked), len(planner.calls)) == (asked, calls) == (1, 2)
            assert await s.resume()
            await asyncio.sleep(0.05)
            await ws.send(frame(19, "navy"))
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["line"] == 'done "ok"'  # not the claim, nor a line of the cancelled turn
            await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True)])
            await until(ws, "task.updated", state="done")

    asyncio.run(run())


def test_a_stop_during_the_check_ends_both_looks(monkeypatch):
    async def stop(look):
        stopping.append(asyncio.create_task(check.brain.executor.s.stop()))
        await asyncio.sleep(60)

    stopping = []
    check = Check(True, during=stop)
    seen = run_task(monkeypatch, [ACT_AND_DONE, "click 9 9\n"], check, SLOW)
    assert check.cancelled and seen.result is None  # stopped, never done
    assert "click 9 9" not in seen.lines


def test_on_the_last_turn_an_unconfirmed_claim_is_unverified(monkeypatch):
    seen = run_task(monkeypatch, [ACT_AND_DONE], Check(False), SLOW, max_turns=1)
    assert seen.result.status == "unverified" and len(seen.planner.calls) == 1


# ------------------------------------------------------------ who may be asked, and what a yes is
def test_only_a_chatgpt_planner_with_the_offline_decider_gets_a_check():
    cfg = Config()
    planner = chatgpt.ChatGPTProvider("")
    assert for_planner(planner, "local", cfg).model == cfg.codex_check_model
    assert for_planner(FakeProvider(), "local", cfg) is None  # never another company than the user's choice
    assert for_planner(planner, "openai:gpt-6-luna", cfg) is None  # that decider judges the screen itself
    assert for_planner(chatgpt.ChatGPTProvider(cfg.codex_check_model), "local", cfg) is None
    assert for_planner(planner, "local", Config(codex_check_model="")) is None


def test_the_fast_speeds_plan_with_the_checks_model_and_get_no_check():
    fast = SimpleNamespace(codex_check_model="gpt-6-luna", codex_speed="fast")
    assert for_planner(chatgpt.ChatGPTProvider(""), "local", fast) is None
    assert for_planner(chatgpt.ChatGPTProvider("gpt-6.3-astra"), "local", fast) is not None  # the user's own pick


@pytest.mark.parametrize(
    "reply, yes",
    [
        ('done "yes: Settings applied"\n', True),
        ('done "yes"\n', False),  # nothing named: it took a ticked box for a pressed Apply
        ('done "yes: "\n', False),
        ('say "no: No changes applied is still shown"\n', False),
        ('done "Saved."\n', False),
        ('done "yes: Saved"\nsay "no: an error"\n', False),
        ('done "yes: Saved" "no"\n', False),
        ('done "yes: Saved" but the dialog is open"\n', False),
        # Seen from gpt-6-luna on a screen where the button did nothing:
        ('done "yes: E9 is selected, but Choose seat has not visibly taken effect"\n', False),
        ('done "yes: the form is filled; no confirmation yet"\n', False),
        ('done "yes: Seat E9 chosen is shown"\n', True),
        ("", False),
    ],
)
def test_only_a_yes_that_names_what_shows_it_confirms(reply, yes):
    class Model:
        async def stream(self, messages, *, images, max_tokens):
            yield reply

    async def go():
        check = DoneCheck(None, "gpt-6-luna")
        check.provider = Model()
        return await check.shown("Task: save", FRAME)

    assert bool(asyncio.run(go())) is yes


def codex(listed, steps):
    """Run `steps(planner, client, transport)` against an in-memory Codex that lists these models."""

    async def go():
        t = MemoryTransport()
        send_message = t.send

        async def answer(msg):
            await send_message(msg)
            if msg.get("method") == "model/list":
                tiers = [dict(id="priority")]
                rows = [dict(model=m, inputModalities=["text", "image"], serviceTiers=tiers) for m in listed]
                await t.from_codex.put({"id": msg["id"], "result": {"data": rows}})

        t.send = answer
        peer = asyncio.create_task(numbered_codex(t, (), (), ()))
        planner = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        try:
            return await steps(planner, await planner._client(), t)
        finally:
            peer.cancel()
            await chatgpt.close_all()

    return asyncio.run(go())


def thread_starts(t):
    return [m["params"] for m in t.sent if m.get("method") == "thread/start"]


async def planner_step(planner, prompt="THE PLANNER'S PROMPT"):
    messages = [Message("system", prompt), Message("user", "Task: save")]
    return [str(line) async for line in planner.stream(messages, images=[FRAME])]


async def set_up(client):
    """Codex answered every thread/start sent so far."""
    await asyncio.sleep(0.05)
    for task in client.spares.values():
        await task


def test_the_next_steps_run_on_the_threads_set_up_during_the_first():
    """How Codex is told to answer changed once (#69). A thread prepared with the old words was never used, and the
    check failed to get ready, which only looked like an account without the model."""

    async def steps(planner, client, t):
        await planner.warm()
        check = DoneCheck(planner, "gpt-6-luna")
        check.begin()
        await planner_step(planner)
        await set_up(client)
        started = thread_starts(t)
        await planner_step(planner)
        await check.shown("Task: save", FRAME)
        assert not check.provider.cut_claims and check.provider.on_asked is None  # the planner's, not the check's
        return started, [m["params"]["threadId"] for m in t.sent if m.get("method") == "turn/start"]

    (first, plan, check), turns = codex(["gpt-6-luna"], steps)
    assert turns == ["T1", "T2", "T3"]  # the planner's and the check's next turns: the two set up during the first
    assert plan == first and "model" not in plan and check["model"] == "gpt-6-luna"
    locked = {k: v for k, v in plan.items() if k != "baseInstructions"}
    assert locked == {k: v for k, v in check.items() if k not in ("baseInstructions", "model")}  # the same lockdown


def test_nothing_for_the_check_is_asked_of_codex_before_the_planners_first_request():
    async def steps(planner, client, t):
        check = DoneCheck(planner, "gpt-6-luna")
        check.begin()
        assert not check.available()  # not known yet, and nobody waits to know it
        await planner_step(planner)
        await set_up(client)
        sent = [m.get("method") for m in t.sent]
        return sent[: sent.index("turn/start")], check.available()

    before, available = codex(["gpt-6-luna"], steps)
    assert "model/list" not in before and before.count("thread/start") == 1
    assert available  # from the next step on


def test_the_check_never_asks_for_the_priority_tier_the_user_chose_for_the_planner():
    """Fastest with a model the user picked: the planner's steps use the priority tier, the check does not."""

    async def steps(planner, client, t):
        planner.model, planner.speed = "gpt-6.3-astra", "fastest"
        check = DoneCheck(planner, "gpt-6-luna")
        check.begin()
        await planner_step(planner)
        await set_up(client)
        assert await check.provider._choose(client) == ("gpt-6-luna", "")
        assert planner.speed == "fastest"
        return [start for start in thread_starts(t) if start["model"] == "gpt-6-luna"]

    [start] = codex(["gpt-6-luna", "gpt-6.3-astra"], steps)
    assert "serviceTier" not in start


def test_a_model_the_account_does_not_list_or_codex_refused_is_never_asked():
    async def unlisted(planner, client, t):
        await planner.warm()
        check = DoneCheck(planner, "gpt-6-luna")
        check.begin()
        await planner_step(planner)
        await set_up(client)
        return check.available(), [start.get("model") for start in thread_starts(t)]

    assert codex(["gpt-6.3-astra"], unlisted) == (False, [None, None])

    async def refused(planner, client, t):
        await planner.warm()
        check = DoneCheck(planner, "gpt-6-luna")
        check.begin()
        assert check.available()

        async def refuse(*args, **kwargs):
            raise ProviderError("Codex turn failed: The 'gpt-6-luna' model is not supported with a ChatGPT account.")
            yield

        check._own().stream = refuse
        with pytest.raises(ProviderError):
            await check.shown("Task: save", FRAME)
        return DoneCheck(planner, "gpt-6-luna").available()  # the next task

    assert codex(["gpt-6-luna"], refused) is False


# ------------------------------------------------------------ what a claim costs
def streamed(text, cut_claims, size=4, phase="final_answer"):
    """(what went out, after how many characters) as `text` arrives in pieces, and whether it ended as a claim."""
    reply, out = chatgpt.ReplyLines(cut_claims), []
    reply.start({"id": "a", "phase": phase})
    for i in range(0, len(text), size):
        out += [(str(line).strip(), i + size) for line in reply.feed("a", text[i : i + size])]
        if reply.claimed:
            return out, True
    return out + [(str(line).strip(), len(text)) for line in reply.end()], False


@pytest.mark.parametrize("done", ['done "Added Grace Hopper"', 'finish "Added Grace Hopper"', 'Done "Added Grace"'])
def test_a_claim_goes_out_as_its_done_begins(done):
    """The summary of a claim is 0.3 to 0.5 s of writing about a screen the planner has not seen."""
    out, claimed = streamed(f"press #3\n{done}", True)
    assert claimed and [line for line, _ in out] == ["press #3", "done"]
    assert out[-1][1] <= len(f"press #3\n{done}") - len("Added Grace") + 4  # not the whole summary


def test_mouse_lines_go_out_together_once_done_begins():
    """They wait for the end of the reply (#69), and nothing after a done runs."""
    text = 'click 4 6\nclick 8 9\ndone "Seat chosen"'
    for cut_claims in (True, False):
        out, _ = streamed(text, cut_claims)
        assert [line for line, _ in out[:2]] == ["click 4 6", "click 8 9"]
        assert out[0][1] == out[1][1] <= len("click 4 6\nclick 8 9\ndone ") + 4


@pytest.mark.parametrize(
    "before",
    ["", 'say "Hi"\n', 'box 1 1 9 9 "here"\n', 'box #8 "here"\n', 'point 5 6 "here"\n', 'point #8 "here"\n']
    + ['badge 1 5 6 "here"\n', "rect 1 1 9 9\n", "task done 1\n", "```\n"],
)
def test_a_done_the_planner_wrote_looking_at_the_result_keeps_its_summary(before):
    out, claimed = streamed(before + 'done "Added"', True)
    assert not claimed and out[-1][0] == 'done "Added"'


def test_a_done_after_prose_is_no_claim_and_lets_no_command_after_it_out():
    """What follows prose may quote the screen, so no command after it runs."""
    text = 'press #3\nThe page says:\nclick 4 6\ndone "Added"'
    out, claimed = streamed(text, True)
    assert not claimed and [line for line, _ in out if line.startswith(("click", "done"))] == []


def test_a_done_in_a_message_not_called_the_final_answer_is_no_claim():
    """It may turn out to be commentary, which is not the reply."""
    assert streamed('press #3\ndone "Added"', True, phase=None)[1] is False
    assert streamed('press #3\ndone "Added"', True, phase="commentary")[1] is False


@pytest.mark.parametrize(
    "text",
    [
        "press #3\ntask done 3",
        'press #3\nsay "done with it"',
        "press #3\nDone with the form",
        'press #3\n"Done" is grey now',
    ],
)
def test_only_a_done_line_is_a_claim(text):
    assert not streamed(text, True)[1]


def test_without_a_check_the_summary_is_waited_for():
    out, claimed = streamed('press #3\ndone "Added"', False)
    assert not claimed and out[-1][0] == 'done "Added"'


def test_a_claim_ends_the_step_and_stops_codex_there():
    async def go():
        t = MemoryTransport()

        async def on_turn(t):
            for kind in ("userMessage", "agentMessage"):
                item = {"type": kind, "id": "a", "phase": "final_answer"}
                await t.from_codex.put({"method": "item/started", "params": {"threadId": "T", "item": item}})
            delta = dict(threadId="T", itemId="a", delta='press #3\ndone "Ad')  # and the rest never comes
            await t.from_codex.put({"method": "item/agentMessage/delta", "params": delta})

        peer = asyncio.create_task(fake_codex(t, on_turn))
        planner = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        DoneCheck(planner, "gpt-6-luna").begin()
        planner.on_asked = None
        try:
            async with asyncio.timeout(3):
                lines = await planner_step(planner)
            await asyncio.sleep(0.05)
            return lines, [m.get("method") for m in t.sent]
        finally:
            peer.cancel()
            await chatgpt.close_all()

    lines, sent = asyncio.run(go())
    assert lines == ["press #3\n", "done\n"] and "turn/interrupt" in sent


async def answering_codex(t, reply):
    """Codex as far as the brain sees it: `reply(model, n)` is what the n-th turn on that model writes, piece by
    piece; None: it never gets to write anything."""
    threads, turns = {}, {}
    while True:
        msg = await t.to_codex.get()
        m, p, answer = msg.get("method"), msg.get("params") or {}, {}
        if m == "account/read":
            answer = {"account": {"type": "chatgpt", "planType": "plus"}}
        elif m == "mcpServerStatus/list":
            answer = {"data": [], "nextCursor": None}
        elif m == "model/list":
            answer = {"data": [{"model": "gpt-6-luna", "inputModalities": ["text", "image"]}]}
        elif m == "thread/start":
            tid = f"T{len(threads) + 1}"
            threads[tid] = p.get("model", "")
            answer = {"thread": {"id": tid}}
        elif m == "turn/start":
            answer = {"turn": {"id": "U", "status": "inProgress", "items": []}}
        if "id" in msg:
            await t.from_codex.put({"id": msg["id"], "result": answer})
        if m != "turn/start":
            continue
        tid, model = p["threadId"], threads[p["threadId"]]
        turns[model] = turns.get(model, 0) + 1

        async def say(method, tid=tid, **params):
            await t.from_codex.put({"method": method, "params": {"threadId": tid, **params}})

        await say("item/started", item={"type": "userMessage", "id": "u"})
        text = reply(model, turns[model])
        if text is None:
            continue
        item = {"type": "agentMessage", "id": "a", "phase": "final_answer"}
        await say("item/started", item=item)
        for i in range(0, len(text), 4):
            await say("item/agentMessage/delta", itemId="a", delta=text[i : i + 4])
        await say("item/completed", item={**item, "text": text})
        await say("turn/completed", turn={"id": "U", "status": "completed"})


@pytest.mark.parametrize(
    "verdict, summary", [('done "yes: Contact added"', "Contact added"), ('say "no: an error"', "")]
)
def test_the_whole_way_from_a_claim_to_the_checks_answer(monkeypatch, verdict, summary):
    """The brain, the ChatGPT provider and the check as they ship. Each part can work while the check never starts,
    and that looks like a check that says no."""
    said = {"": ['click 4 6\ndone "Saved the form"', None if summary else 'done "looked"'], "gpt-6-luna": [verdict]}
    seen = {}
    original = loop.Brain._run

    async def _run(self, task):
        seen["result"] = await original(self, task)
        return seen["result"]

    monkeypatch.setattr(loop.Brain, "_run", _run)

    async def run():
        t = MemoryTransport()
        peer = asyncio.create_task(answering_codex(t, lambda model, n: said[model][n - 1]))
        planner = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        planner_for(monkeypatch, planner)
        try:
            await planner.warm()
            async with app_client() as (ws, _), asyncio.timeout(5):
                await send(ws, "input.text.append", text="save the form")
                click = (await until(ws, "computer.commands"))["cmds"][0]
                await send(ws, "computer.command.results", results=[dict(cmd_id=click["cmd_id"], at=1, ok=True)])
                await asyncio.sleep(0.03)
                await ws.send(frame(18, "gray"))
                for _ in range(1 if summary else 2):
                    done = (await until(ws, "computer.commands"))["cmds"][0]
                    await send(ws, "computer.command.results", results=[dict(cmd_id=done["cmd_id"], at=1, ok=True)])
                await until(ws, "task.updated", state="done")
        finally:
            peer.cancel()
            await chatgpt.close_all()
        started = {f"T{i}": p.get("model", "") for i, p in enumerate(thread_starts(t), 1)}
        return [started[m["params"]["threadId"]] for m in t.sent if m.get("method") == "turn/start"]

    asked = asyncio.run(run())
    assert asked == ["", "", "gpt-6-luna"]  # the planner's look at the result, and only then the check's
    assert (seen["result"].status, seen["result"].summary) == ("done", summary or "looked")
