"""A streamed plan never runs the same action twice: repeated and reordered
chunks, a reply that starts over (reconnect, retried turn), a tool call
delivered again (Codex, Live) each run a line once."""

import asyncio

import pytest

from freefall.brain.stream_guard import StreamGuard
from freefall.live.base import LiveEvent
from freefall.providers.base import Delta
from freefall.providers.fake import FakeProvider, unreliable
from test_brain import _clicks, _live

PLAN = 'click 100 200\ntype "cats"\nclick 300 400\npress return\ndone "searched"\n'


def _typed(backend):
    return [e.text for e in backend.posted if e.kind == "unicode"]


# ------------------------------------------------------------- the guard alone


def _through(chunks):
    g = StreamGuard()
    return "".join(g.feed(c) for c in chunks), g


@pytest.mark.parametrize("seed", range(40))
def test_unreliable_delivery_comes_out_once_and_in_order(seed):
    chunks = unreliable(PLAN, 4, seed)
    assert "".join(chunks) != PLAN  # the fake really repeats or reorders
    text, g = _through(chunks)
    assert text == PLAN and g.missing == 0 and g.diverged is None
    assert g.repeats + g.reordered > 0


@pytest.mark.parametrize("seed", range(20))
def test_a_reply_started_over_runs_only_what_is_new(seed):
    chunks = unreliable(PLAN, 4, seed, restart_after=6)
    text, g = _through(chunks)
    assert text == PLAN and g.restarts == 1 and g.diverged is None


def test_a_restart_with_other_lines_is_not_trusted():
    first = [Delta("click 100 200\n", 0), Delta("type ", 14)]
    again = [Delta("click 999 999\n", 0, attempt=1)]
    text, g = _through(first + again)
    assert text == "click 100 200\ntype "  # nothing of the second plan
    assert g.diverged and "different lines" in g.diverged


def test_the_same_offset_with_other_text_is_not_trusted():
    text, g = _through([Delta("click 1 1\n", 0), Delta("click 2 2\n", 0)])
    assert text == "click 1 1\n" and g.diverged


def test_a_gap_that_never_fills_holds_back_what_follows():
    text, g = _through([Delta("click 1 1\n", 0), Delta("click 3 3\n", 20)])
    assert text == "click 1 1\n" and g.missing == 1


def test_late_chunks_from_a_replaced_attempt_are_dropped():
    text, g = _through([Delta("click 1 1\n", 0, 1), Delta("click 1 1\n", 0, 0)])
    assert text == "click 1 1\n" and g.repeats == 1


def test_plain_text_passes_through_including_intended_repeats():
    text, _ = _through(["scroll 1 1 0 300\n", "scroll 1 1 0 300\n"])
    assert text == "scroll 1 1 0 300\nscroll 1 1 0 300\n"


def test_pending_chunks_are_bounded():
    g = StreamGuard()
    for i in range(300):
        g.feed(Delta("x", 10 + i))
    assert g.diverged == "too many chunks out of order"


# --------------------------------------------------------- through the brain


@pytest.mark.parametrize("seed", range(12))
def test_the_brain_runs_each_line_once_from_an_unreliable_provider(seed):
    brain, provider, backend, _ = _live(PLAN, max_turns=1)
    provider.unreliable_seed = seed
    result = asyncio.run(brain.run("search for cats"))
    assert _clicks(backend) == 2 and _typed(backend) == ["cats"]
    assert [t.command for t in result.timings] == [
        "click 100 200",
        'type "cats"',
        "click 300 400",
        "press return",
        'done "searched"',
    ]


def test_a_reply_that_starts_over_does_not_click_again():
    brain, provider, backend, _ = _live(PLAN, max_turns=1)
    provider.unreliable_seed, provider.restart_after = 3, 10
    asyncio.run(brain.run("search for cats"))
    assert _clicks(backend) == 2 and _typed(backend) == ["cats"]


def test_a_reply_that_starts_over_with_another_plan_stops_the_turn():
    class Restarting(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages, "images": 0})
            if len(self.calls) == 1:
                yield Delta("click 100 200\n", 0)
                yield Delta("click 999 999\n", 0, attempt=1)  # a retry chose another plan
                yield Delta('type "never"\n', 14, attempt=1)
            else:
                yield 'done "ok"\n'

    brain, _, backend, _ = _live(PLAN, max_turns=2)
    brain.provider = Restarting()
    asyncio.run(brain.run("search"))
    assert _clicks(backend) == 1 and _typed(backend) == []
    feedback = brain.provider.calls[1]["messages"][1].content
    assert "started over with different lines" in feedback


def test_lines_after_a_lost_chunk_never_run():
    class Lossy(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages, "images": 0})
            yield Delta("click 100 200\n", 0)
            yield Delta('type "late"\n', 30)  # 14..30 never arrives

    brain, _, backend, _ = _live(PLAN, max_turns=1)
    brain.provider = Lossy()
    asyncio.run(brain.run("search"))
    assert _clicks(backend) == 1 and _typed(backend) == []


def test_a_model_call_that_fails_after_a_line_ran_plans_the_next_turn_once():
    """The provider ends the stream and says why (StreamTiming.failed). The line is not run again."""
    from freefall.providers.base import StreamTiming

    class Broken(FakeProvider):
        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages, "images": 0})
            self.timing = StreamTiming()
            if len(self.calls) == 1:
                yield "click 100 200\n"
                self.timing.failed = "connection lost"
            else:
                yield 'done "ok"\n'

    brain, _, backend, _ = _live(PLAN, max_turns=3)
    brain.provider = Broken()
    result = asyncio.run(brain.run("search"))
    assert result.status != "error" and _clicks(backend) == 1
    assert "Your last reply broke off" in brain.provider.calls[1]["messages"][1].content


# ----------------------------------------------------------------- Live calls


def test_a_live_tool_call_delivered_again_runs_once():
    from freefall.live.agent import LiveAgent

    ran, replies = [], []

    class Backend:
        async def send_tool_result(self, call_id, name, result):
            replies.append((call_id, result))

    agent = LiveAgent.__new__(LiveAgent)
    agent.backend = Backend()
    agent.tasks = set()
    agent._tool_tasks, agent._cancelled_calls, agent._answered = {}, set(), {}
    agent.repeated_calls = 0
    agent.trace = []
    agent.heard_stop, agent._barged = False, set()

    class S:
        class clock:
            @staticmethod
            def now():
                return 0.0

    agent.s = S()

    async def tool(ev):
        ran.append(ev.call_id)
        await agent._reply(ev, {"ok": True, "n": len(ran)})

    agent._tool = tool

    async def go():
        ev = LiveEvent("tool_call", name="act", args={"lines": ["click 1 1"]}, call_id="c1")
        await agent._on_event(ev)
        await agent._on_event(ev)  # resent while running
        await asyncio.sleep(0)
        await asyncio.gather(*agent.tasks)
        await agent._on_event(ev)  # resent after it answered

    asyncio.run(go())
    assert ran == ["c1"] and agent.repeated_calls == 2
    assert replies == [("c1", {"ok": True, "n": 1}), ("c1", {"ok": True, "n": 1})]


# ---------------------------------------------------------------- Codex replies


def _codex(*events):
    """What the brain runs from these Codex events, and the guard that decided."""
    from test_chatgpt_provider import MSGS, run_memory, send_all

    async def turn(t):
        await send_all(t, *events)

    async def consume(p):
        g = StreamGuard()
        out = []
        async for c in p.stream(MSGS):
            out.append(g.feed(c))
            if g.diverged is not None:
                break
        return "".join(out), g

    return run_memory(turn, consume)[0]


def _retry():
    from test_chatgpt_provider import note

    return note("error", error={"message": "stream reset"}, willRetry=True)


def test_a_codex_retry_that_writes_the_reply_again_runs_each_line_once():
    from test_chatgpt_provider import message, usage

    cut = message('type "a"\nclick 640 3')[:-1]  # the stream broke inside the second line
    text, guard = _codex(*cut, _retry(), *message('type "a"\nclick 640 300\nclick 640 300\ndone "ok"', "b"), usage())
    assert text == 'type "a"\nclick 640 300\nclick 640 300\ndone "ok"\n'  # the intended repeat still runs
    assert guard.diverged is None


def test_a_codex_retry_with_another_plan_stops_the_turn():
    from test_chatgpt_provider import message, usage

    text, guard = _codex(
        *message('type "a"\npress ret')[:-1], _retry(), *message('type "b"\npress return', "b"), usage()
    )
    assert text == 'type "a"\n'
    assert "started its reply over" in guard.diverged


def test_a_codex_retry_before_any_line_ran_starts_clean():
    from test_chatgpt_provider import message, usage

    text, guard = _codex(*message("click 640 3")[:-1], _retry(), *message("press tab", "b"), usage())
    assert text == "press tab\n" and guard.diverged is None


def test_a_codex_message_that_differs_from_what_was_streamed_stops_the_turn():
    """A piece was lost and `type "ac"` ran for `type "abc"`. Nothing after it runs."""
    from test_chatgpt_provider import message, note, usage

    started, *_, whole = message('type "abc"\npress return')
    lost = [note("item/agentMessage/delta", itemId="a", delta=d) for d in ('type "a', 'c"\n', "press return")]
    text, guard = _codex(started, *lost, whole, usage())
    assert text == 'type "ac"\n' and guard.diverged is not None


def test_a_codex_message_sent_whole_runs_once():
    from test_chatgpt_provider import message, usage

    text, guard = _codex(message("press tab\npress tab")[-1], usage())  # no pieces at all
    assert text == "press tab\npress tab\n" and guard.diverged is None
