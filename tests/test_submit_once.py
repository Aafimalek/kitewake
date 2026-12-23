"""A form that was saved is not filled and saved again.

After a correct save the form is empty and the new row gives every element after it another number. gpt-6.1-terra
took that for a form still to fill: 4 copies of one contact in one task. No network, no model, no OS input.
"""

import pytest

from test_done_check import Check, context, els, run_task

FILL = 'type #1 "Grace"\ntype #2 "Hopper"\npress #3\ndone\n'
FILL_AGAIN = 'type #1 "Grace"\ntype #3 "Hopper"\npress #4\ndone\n'
FORM = els(("field", "First name", ""), ("field", "Last name", ""), ("button", "Add contact", ""))
SAVED = els(
    ("field", "First name", ""), ("row", "Grace Hopper", ""), ("field", "Last name", ""), ("button", "Add contact", "")
)
SHOWS = 'done "Grace Hopper is listed"\n'


def fill(monkeypatch, *script, before=FORM, after=SAVED, **config):
    check = Check()
    check.offered = False
    return run_task(monkeypatch, list(script), check, 0.0, before=before, after=after, **config)


def presses(seen):
    return [line for line in seen.lines if line.startswith(("press", "click"))]


def test_the_planner_reads_what_its_last_turn_did_by_name(monkeypatch):
    seen = fill(monkeypatch, FILL, SHOWS)
    assert "Already done" not in context(seen.planner, 0)
    [told] = [line for line in context(seen.planner, 1).splitlines() if line.startswith("Already done")]
    assert 'type "Hopper" in field "Last name"; press button "Add contact".' in told and "#" not in told


def test_the_same_form_is_not_saved_twice(monkeypatch):
    seen = fill(monkeypatch, FILL, FILL_AGAIN, SHOWS)
    assert presses(seen) == ["press #3"]
    assert (seen.result.status, seen.result.summary, seen.result.turns) == ("done", "Grace Hopper is listed", 3)
    assert 'press button "Add contact" and the rest of that turn did not run' in context(seen.planner, 2)


def test_a_planner_that_looked_and_writes_it_again_is_not_held_back_a_second_time(monkeypatch):
    seen = fill(monkeypatch, FILL, FILL_AGAIN, FILL_AGAIN, SHOWS)
    assert presses(seen) == ["press #3", "press #4"]


@pytest.mark.parametrize(
    "second",
    [
        "press #4\n",  # a retry of the button alone, after an error that kept the form
        'type #1 "Ada"\ntype #3 "Lovelace"\npress #4\n',  # the next contact
        'type #1 "Grace"\ntype #3 "Hopper"\npress #2\n',  # another control
    ],
)
def test_other_text_or_another_button_runs(monkeypatch, second):
    seen = fill(monkeypatch, FILL, second, SHOWS)
    assert len(presses(seen)) == 2


def test_two_equal_entries_in_one_reply_both_run(monkeypatch):
    """The planner wrote both on purpose: it had seen neither result."""
    seen = fill(monkeypatch, FILL.replace("done\n", "") * 2, SHOWS)
    assert presses(seen) == ["press #3", "press #3"]


@pytest.mark.parametrize("sends", ["press return", "click 40 50"])
def test_text_sent_with_return_or_a_click_is_not_sent_twice(monkeypatch, sends):
    message = f'type "On my way"\n{sends}\n'
    seen = fill(monkeypatch, message, f"wait 10\n{message}", SHOWS, before=None, after=None)
    assert presses(seen) == [sends]


def test_the_same_button_clicked_a_few_pixels_off_is_the_same_button(monkeypatch):
    seen = fill(
        monkeypatch,
        'type "On my way"\nclick 43 50\n',
        'type "On my way"\nclick 45 51\n',
        SHOWS,
        before=None,
        after=None,
    )
    assert presses(seen) == ["click 43 50"]


@pytest.mark.parametrize("to_next", ["click 10 40", "press return", "press #2"])
def test_a_move_to_the_next_field_sends_nothing(monkeypatch, to_next):
    """Two people with one surname are two entries, also where the first field is left with a click or Return."""
    entry = 'type "Smith"\n{}\ntype "{}"\nclick 100 90\n'
    seen = fill(
        monkeypatch, entry.format(to_next, "John"), entry.format(to_next, "Mary"), SHOWS, before=FORM, after=FORM
    )
    assert seen.lines.count("click 100 90") == 2 and 'type "Mary"' in seen.lines


def test_a_button_pressed_between_two_texts_did_send_the_first(monkeypatch):
    two = 'type #1 "Get milk"\npress #3\ntype #1 "Call Sam"\npress #3\n'
    seen = fill(monkeypatch, two, two, SHOWS, before=FORM, after=FORM)
    assert presses(seen) == ["press #3", "press #3"]


def test_a_retry_runs_also_when_nothing_changed_on_screen(monkeypatch):
    """The held back line is no repeat for the other guard, which would end the run as stuck."""
    send = 'type "Grace"\npress return\n'
    check = Check()
    check.offered = False
    seen = run_task(monkeypatch, [send, send, send, SHOWS], check, 0.0, still=True, app_response_timeout_s=0.05)
    assert presses(seen) == ["press return"] * 2 and seen.result.status != "stuck"


def test_the_user_may_ask_for_the_same_once_more(monkeypatch):
    from freefall.brain import loop
    from freefall.server.dispatch import SessionBrain

    real, said = loop.Brain._settle, []

    async def settle(self):
        still = await real(self)
        if not said:
            said.append(self.steer("add the same contact once more"))  # while the save settles
        return still

    monkeypatch.setattr(loop.Brain, "_settle", settle)
    monkeypatch.setattr(SessionBrain, "_take_update", loop.Brain._take_update)  # this client sends no newer frame
    seen = fill(monkeypatch, FILL.replace("done\n", ""), FILL_AGAIN, SHOWS)
    assert said == [True] and presses(seen) == ["press #3", "press #4"]


def test_a_line_that_failed_was_not_sent(monkeypatch):
    """Only lines the app accepted count: a refused save may be written again at once."""
    from freefall.brain import loop

    real, tried = loop.Brain._note_ran, []

    def first_press_fails(self, cmd, submits):
        if cmd.verb == "el_press" and not tried:
            tried.append(cmd)  # as when the client answers with an error: nothing is noted
            return
        real(self, cmd, submits)

    monkeypatch.setattr(loop.Brain, "_note_ran", first_press_fails)
    seen = fill(monkeypatch, FILL, FILL_AGAIN, SHOWS)
    assert presses(seen) == ["press #3", "press #4"]
