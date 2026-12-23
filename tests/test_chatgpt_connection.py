"""`chatgpt:` when the network or the Codex process goes away during a task.

What Codex 0.179 does then (codex-rs/core/src/responses_retry.rs and
model-provider-info): it waits 5 minutes for a connection that died without a
word, and tries again for as long as the turn runs when it cannot connect. It
says so with an `error` it will retry after. No real Codex, model or network:
an in-memory transport, on a clock that jumps ahead whenever nothing is left to do.
"""

import asyncio
import selectors
import sys

import pytest

from freefall.config import Config
from freefall.providers import chatgpt
from freefall.providers.base import ProviderError, blip_delay, next_step
from test_chatgpt_provider import MSGS, MemoryTransport, message, note, usage

OFFLINE = note(
    "error",
    error={
        "message": "Reconnecting... waiting for network",
        "codexErrorInfo": {"responseStreamDisconnected": {"httpStatusCode": None}},
        "additionalDetails": "Connection failed: error sending request",
    },
    willRetry=True,
)
ASKED = note("item/started", item={"type": "userMessage", "id": "u"})
THINKING = note("item/started", item={"type": "reasoning", "id": "r"})


class _Skip(selectors.SelectSelector):
    """Waits no real time: the loop's clock jumps to the next timer."""

    now = 0.0

    def select(self, timeout=None):
        assert timeout is not None, "nothing will ever happen: this would hang"
        self.now += max(0.0, timeout)
        return super().select(0)


def run(*turns, consume=None, effort="low", account=None):
    """Each turn sends its events: a message, or a number of seconds to wait. Returns consume(provider), the seconds
    it took, what the user was told and everything sent to Codex."""
    clock = _Skip()
    loop = asyncio.SelectorEventLoop(clock)
    loop.time = lambda: clock.now
    loop._clock_resolution = 1e-6
    plans = list(turns)
    told, sent = [], []

    async def codex(t):
        threads = 0
        while True:
            msg = await t.to_codex.get()
            method, rid = msg.get("method"), msg.get("id")
            if method == "thread/start":
                threads += 1
                await t.from_codex.put({"id": rid, "result": {"thread": {"id": f"T{threads}"}}})
            elif method == "turn/start":
                tid = msg["params"]["threadId"]
                await t.from_codex.put({"id": rid, "result": {"turn": {"id": "U"}}})
                for event in plans.pop(0):
                    if isinstance(event, (int, float)):
                        await asyncio.sleep(event)
                    elif event is None:
                        await t.from_codex.put(None)
                    else:
                        await t.from_codex.put({**event, "params": {**event["params"], "threadId": tid}})
            elif method == "account/read":
                await t.from_codex.put({"id": rid, **(account or {"result": {"account": {"type": "chatgpt"}}})})
            elif rid is not None:
                await t.from_codex.put({"id": rid, "result": {"data": []}})

    async def go():
        peers = []

        def factory(argv, cwd):
            t = MemoryTransport()
            t.sent = sent
            peers.append(asyncio.create_task(codex(t)))
            return t

        p = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=factory, effort=effort)
        p.on_notice = told.append
        try:
            return await (consume or lines)(p), loop.time()
        finally:
            await asyncio.sleep(0.1)  # what the end of the turn sends
            for peer in peers:
                peer.cancel()
            await chatgpt.close_all()

    chatgpt._RECENT.clear()
    try:
        out, took = loop.run_until_complete(go())
    finally:
        loop.close()
    return out, took, told, sent


async def lines(p):
    return [c async for c in p.stream(MSGS)]


async def failure(p):
    with pytest.raises(ProviderError) as caught:
        await lines(p)
    return caught.value


def threads(sent):
    return [m["params"]["threadId"] for m in sent if m.get("method") == "turn/start"]


def test_a_connection_that_died_ends_the_turn_after_30_silent_seconds():
    exc, took, _, sent = run([ASKED, THINKING, 1000], consume=failure)
    assert took == pytest.approx(30, abs=0.1)
    assert "sent nothing for 30 s" in str(exc)
    assert blip_delay(exc) == 1.0  # nothing ran, so the brain asks once more
    assert next_step(exc) == "Check your connection or proxy, then try again."
    assert any(m.get("method") == "turn/interrupt" for m in sent)


def test_the_next_try_does_not_use_a_thread_whose_connection_died_too():
    async def twice(p):
        await failure(p)
        return await lines(p)

    out, _, _, sent = run([ASKED, 40], [ASKED, *message("press tab"), usage()], consume=twice)
    assert out == ["press tab\n"]
    assert threads(sent) == ["T1", "T3"]  # T2 was started ahead during the turn that hung


def test_a_slow_answer_that_shows_signs_of_life_is_never_cut():
    start, *rest = message("press tab\npress return")
    slow = [part for event in rest for part in (15, event)]
    out, took, told, _ = run([ASKED, 25, THINKING, 25, start, *slow[:4], *rest[2:], usage()])
    assert out == ["press tab\n", "press return\n"]
    assert took == 80 and told == []


def test_more_effort_may_think_in_silence():
    out, took, _, _ = run([ASKED, 80, *message("press tab"), usage()], effort="high")
    assert (out, took) == (["press tab\n"], 80)


def test_without_a_network_the_user_is_told_at_once_and_the_turn_ends_after_30_s():
    """Codex reports each try, so its reports are no sign that an answer is on its way."""
    times = []

    async def consume(p):
        p.on_notice = lambda text: times.append((asyncio.get_running_loop().time(), text))
        return await failure(p)

    exc, took, _, _ = run([ASKED, OFFLINE, 5, OFFLINE, 10, OFFLINE, 20, OFFLINE, 1000], consume=consume)
    [(when, text)] = times
    assert when == pytest.approx(0, abs=0.1) and "Check your internet connection" in text
    assert took == pytest.approx(30, abs=0.1) and "no connection for 30 s" in str(exc)
    assert blip_delay(exc) == 1.0


def test_a_network_that_comes_back_in_time_costs_only_the_wait():
    out, took, told, _ = run([ASKED, OFFLINE, 5, OFFLINE, 10, THINKING, 25, *message("press tab"), usage()])
    assert (out, took) == (["press tab\n"], 40)
    assert len(told) == 1


def test_a_connection_that_dies_after_a_line_ran_ends_the_step_and_not_the_task():
    async def consume(p):
        return await lines(p), p.timing.failed

    (out, failed), took, _, _ = run([ASKED, *message("press tab\npress ret")[:-1], 1000], consume=consume)
    assert out == ["press tab\n"] and "sent nothing" in failed
    assert took == pytest.approx(30, abs=0.1)


def test_a_task_that_starts_offline_says_so():
    """Recorded on this app: Codex answers account/read with only these words when it has no network."""
    offline = {"error": {"code": -32603, "message": "workspace routing discovery failed"}}
    exc, *_ = run(consume=failure, account=offline)
    assert "could not reach its service" in str(exc) and "routing" not in str(exc)
    assert blip_delay(exc) == 1.0 and next_step(exc).startswith("Check your connection")


@pytest.mark.parametrize("events", [[ASKED, None], [None]], ids=["during the reply", "before it"])
def test_a_codex_that_stops_before_any_line_ran_is_asked_once_more_on_a_new_one(events):
    async def twice(p):
        exc = await failure(p)
        assert blip_delay(exc) == 1.0 and next_step(exc) is None  # not the network: no advice about it
        return await lines(p)

    out, _, _, sent = run(events, [ASKED, *message("press tab"), usage()], consume=twice)
    assert out == ["press tab\n"]
    assert sum(m.get("method") == "initialize" for m in sent) == 2


def test_a_codex_the_store_updates_during_a_task_is_found_at_its_new_path(monkeypatch, tmp_path):
    old, new = tmp_path / "codex_1.exe", tmp_path / "codex_2.exe"
    old.touch()
    monkeypatch.setattr(chatgpt, "find_codex", lambda config: str(next(p for p in (new, old) if p.exists())))
    monkeypatch.setattr(chatgpt, "launch_argv", lambda codex, catalog=None: [codex, "app-server"])
    p = chatgpt.create("", Config(data_dir=str(tmp_path)))
    started = []

    async def client(argv, cwd, factory):
        started.append(argv[0])

    monkeypatch.setattr(chatgpt, "shared_client", client)
    asyncio.run(p._client())
    old.unlink()
    new.touch()
    asyncio.run(p._client())
    asyncio.run(p._client())
    assert started == [str(old), str(new), str(new)]


def dying(tmp_path):
    """A process that signs in like Codex and ends when it is asked for a thread."""
    script = tmp_path / "dying.py"
    script.write_text(
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m['method'] == 'thread/start':\n"
        "        os._exit(7)\n"
        "    if 'id' in m:\n"
        "        print(json.dumps({'id': m['id'], 'result': {'account': {'type': 'chatgpt'}, 'data': []}}), flush=True)\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


def test_the_exit_never_ends_another_program_that_got_a_dead_codex_process_id(tmp_path):
    """Windows gives the id of a process that ended to the next one, and _kill_leftovers() ends what has it."""

    async def go():
        p = chatgpt.ChatGPTProvider("", argv=dying(tmp_path))
        try:
            for _ in range(2):
                await failure(p)
            return len(chatgpt._LIVE_PIDS)
        finally:
            await chatgpt.close_all()

    before = len(chatgpt._LIVE_PIDS)
    assert asyncio.run(go()) == before + 1  # only the one that replaced the first
    assert len(chatgpt._LIVE_PIDS) == before


def test_a_message_with_a_strange_id_does_not_end_the_connection():
    async def twice(p):
        client = await p._client()
        for strange in ({"id": ["x"], "result": {}}, {"method": "x", "params": {"threadId": ["a"]}}):
            await client.t.from_codex.put(strange)
        return await lines(p)

    out, _, _, sent = run([ASKED, *message("press tab"), usage()], consume=twice)
    assert out == ["press tab\n"]
    assert sum(m.get("method") == "initialize" for m in sent) == 1
