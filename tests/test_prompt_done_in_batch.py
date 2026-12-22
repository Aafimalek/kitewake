"""The planner writes done in the reply whose lines finish the task.

Whole-task bench (7 simulated apps, ChatGPT planner): the model batched a
task's actions in one reply, then spent a whole planner turn (about 3 s)
writing only done. The prompt now asks for done at the end of that same
reply. A refused or failed line still cancels the done (server/dispatch.py).
The offline decider cannot tell a wrong done: it answers 0.5 for every
step_done, which is the threshold.
"""

import pytest

from freefall.brain.prompt import system_prompt


@pytest.mark.parametrize("platform", ["macos", "windows", "linux"])
@pytest.mark.parametrize("app_client", [False, True])
def test_prompt_asks_for_done_in_the_reply_that_finishes_the_task(platform, app_client):
    p = system_prompt(platform=platform, app_client=app_client)
    assert "end the same reply with done" in p
    assert "A line that is refused or fails cancels that done" in p
    # Unchanged limits: at most 6 lines a turn, and a turn ends after a big screen change.
    assert "(at most 6)" in p
    assert "End the turn after anything that changes the screen a lot" in p
    assert "end the same reply with done" not in system_prompt(platform=platform, guide=True)
