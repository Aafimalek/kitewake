"""The first-run flow, who receives data and the consent. Ported from app/Tests/FreefallCoreTests/OnboardingFlowTests.swift."""

import dataclasses
import itertools

import pytest
from engine import DEMO
from onboarding import (
    SWITCHES,
    TABS,
    Consent,
    Facts,
    Flow,
    Step,
    disclosure,
    listed,
    microphone_allowed,
    new_line,
    recipient,
    recipients,
)
from prefs import scratch

NO_CONSENT = Facts(consent_covered=False)
CONSENT = Facts(consent_covered=True)
ALLOWED = Facts(consent_covered=True, permissions_granted=True)


def moved(flow, move, facts):
    return flow.back() if move == "back" else getattr(flow, move)(facts)


def test_three_steps_then_an_optional_practice():
    assert list(Step) == [Step.AGENT, Step.SHARE, Step.PERMISSIONS, Step.VOICE, Step.PRACTICE]
    assert [s for s in Step if s.gate] == [Step.SHARE, Step.PERMISSIONS]
    assert TABS == ("Agent", "Permissions", "Voice")
    assert [s.tab for s in Step] == [1, 1, 2, 3, None]
    assert [s.title for s in Step] == ["Agent", "What is sent", "Permissions", "Voice", "Practice"]
    assert Flow(Step.SHARE).position == "Step 1 of 3"
    assert Flow(Step.VOICE).position == "Step 3 of 3"
    assert Flow(Step.PRACTICE).position == "Practice, optional"
    for s in Step:
        assert Step.from_key(s.key) == s
    assert Step.from_key("welcome") is None


def test_continue_stops_at_the_disclosure_until_consent():
    f = Flow()
    assert f.next(NO_CONSENT) and f.step == Step.SHARE
    for _ in range(5):
        assert not f.next(NO_CONSENT)
    assert f.step == Step.SHARE
    assert not f.may_send(NO_CONSENT)
    assert f.next(CONSENT) and f.step == Step.PERMISSIONS


@pytest.mark.parametrize("facts", [NO_CONSENT, Facts(consent_covered=False, permissions_granted=True)])
def test_nothing_can_be_sent_before_consent_from_any_path_or_step(facts):
    """Every reachable state, by every move, without consent: no sending, nothing past the disclosure."""
    frontier, visited = [Flow()], []
    while frontier:
        f = frontier.pop()
        if f in visited:
            continue
        visited.append(f)
        assert not f.may_send(facts)
        assert f.step <= Step.SHARE
        assert not f.finished
        for move in ("next", "back", "skip", "review"):
            g = dataclasses.replace(f, seen=set(f.seen))
            if moved(g, move, facts):
                frontier.append(g)
    assert any(f.step == Step.SHARE for f in visited)


def test_skip_never_skips_consent_or_the_permission_check():
    agent = Flow()
    assert agent.skip_target() == Step.SHARE
    assert agent.skip(NO_CONSENT) and agent.step == Step.SHARE
    assert not Flow(Step.SHARE).can_skip
    assert not Flow(Step.PERMISSIONS).can_skip
    share = Flow(Step.SHARE)
    assert not share.skip(CONSENT) and share.step == Step.SHARE
    f = Flow()
    assert f.skip(NO_CONSENT) and f.step == Step.SHARE
    assert f.next(CONSENT) and f.step == Step.PERMISSIONS
    assert not f.skip(CONSENT) and f.step == Step.PERMISSIONS
    assert f.next(CONSENT) and f.step == Step.VOICE
    assert f.skip(CONSENT) and f.step == Step.PRACTICE  # practice is offered, and Done finishes without it
    assert {Step.SHARE, Step.PERMISSIONS} <= f.seen
    assert not f.can_skip
    assert not f.skip(CONSENT) and not f.finished
    assert f.next(CONSENT) and f.finished
    voice = Flow.walked(Step.VOICE)  # a later page added a company: Skip from Voice is refused
    assert not voice.skip(NO_CONSENT) and voice.step == Step.VOICE


def test_allowed_permissions_are_not_asked_again():
    f = Flow(Step.SHARE)
    assert f.next(ALLOWED) and f.step == Step.VOICE  # passed over, counted as shown
    assert Step.PERMISSIONS in f.seen
    assert f.next(ALLOWED) and f.step == Step.PRACTICE
    assert f.can_finish(CONSENT)
    assert f.back() and f.back() and f.step == Step.PERMISSIONS  # Back still reaches it, to look
    g = Flow(Step.SHARE)
    assert not g.next(Facts(consent_covered=False, permissions_granted=True))


def test_walked_flow_passes_every_gate():
    f = Flow.walked(Step.PRACTICE)
    assert f.step == Step.PRACTICE
    assert f.seen == set(Step)
    assert f.can_finish(CONSENT)


def test_finishing_needs_consent_and_the_permissions_page():
    direct = Flow(Step.PRACTICE)  # opened at the last page: no gate was shown
    assert not direct.can_finish(CONSENT)
    assert not direct.next(CONSENT)
    assert not direct.skip(CONSENT)
    assert not direct.finished
    f = Flow()
    while f.step != Step.PRACTICE:
        assert f.next(CONSENT)
    assert f.can_finish(CONSENT)
    assert not f.can_finish(NO_CONSENT)  # the planner changed to a new company: ask again first
    assert not f.next(NO_CONSENT)
    assert f.next(CONSENT) and f.finished
    assert not f.back()


def test_changing_the_agent_after_consent_blocks_sending_until_asked_again():
    f = Flow()
    while f.step != Step.PRACTICE:
        assert f.next(CONSENT)
    assert f.may_send(CONSENT)
    while f.step != Step.AGENT:
        assert f.back()
    assert f.can_enter(Step.PRACTICE, CONSENT)
    assert not f.can_enter(Step.PRACTICE, NO_CONSENT)
    assert not f.can_enter(Step.VOICE, NO_CONSENT)
    assert f.skip(NO_CONSENT) and f.step == Step.SHARE
    assert not f.next(NO_CONSENT)
    assert not f.may_send(NO_CONSENT)
    assert f.next(CONSENT) and f.step == Step.PERMISSIONS
    assert not f.skip(CONSENT)
    while f.step != Step.PRACTICE:
        assert f.next(CONSENT)
    assert f.may_send(CONSENT)


def test_a_later_page_that_adds_a_company_goes_back_to_the_disclosure():
    """Cloud dictation picked on Voice: Continue is refused, and review returns to the share page."""
    f = Flow.walked(Step.VOICE)
    assert not f.next(NO_CONSENT) and f.step == Step.VOICE
    assert f.review(NO_CONSENT) and f.step == Step.SHARE
    assert not f.review(NO_CONSENT)  # already there
    assert f.next(CONSENT) and f.next(CONSENT) and f.step == Step.VOICE
    assert not f.review(CONSENT)  # covered: nothing to review
    assert not Flow().review(NO_CONSENT)


def test_back_goes_to_every_earlier_page():
    f = Flow()
    assert not f.can_go_back
    assert not f.back()
    for _ in range(2):
        assert f.next(CONSENT)
    assert f.step == Step.PERMISSIONS
    assert f.back() and f.step == Step.SHARE
    assert f.back() and f.step == Step.AGENT
    assert f.can_skip


def test_a_relaunch_resumes_where_the_first_run_left_off():
    back = Flow.resume("permissions", CONSENT)
    assert back.step == Step.PERMISSIONS
    assert {Step.AGENT, Step.SHARE, Step.PERMISSIONS} <= back.seen
    assert back.may_send(CONSENT)
    assert Flow.resume("permissions", ALLOWED).step == Step.VOICE
    assert Flow.resume("voice", CONSENT).step == Step.VOICE
    assert Flow.resume("practice", CONSENT).can_finish(CONSENT)
    assert Flow.resume("voice", NO_CONSENT).step == Step.SHARE
    assert Flow.resume("", CONSENT).step == Step.AGENT
    assert Flow.resume("firstTry", CONSENT).step == Step.AGENT
    assert Flow.resume("done", CONSENT).step == Step.AGENT


@pytest.mark.parametrize(
    "spec, name",
    [
        (DEMO, None),
        ("local", None),
        ("Windows offline", None),
        ("whisper-local:whisper-1", None),
        ("ollama:qwen3-vl:8b", None),
        ("lmstudio:local-model", None),
        ("chatgpt:default", "OpenAI"),
        ("openai:gpt-6-luna", "OpenAI"),
        ("openai-realtime:gpt-realtime", "OpenAI"),
        ("anthropic:claude-sonnet-4-6", "Anthropic"),
        ("gemini:gemini-3.1-flash-lite", "Google"),
        ("gemini-live:gemini-live-1", "Google"),
        ("deepseek:asr", "DeepSeek"),
        ("openrouter:anthropic/claude-haiku-5.5", "OpenRouter (Anthropic model)"),
        ("openrouter:openrouter/auto", "OpenRouter"),
        ("vercel:google/gemini-3.1-flash-lite", "Vercel (Google model)"),
        ("openrouter:openai/gpt-6", "OpenRouter (OpenAI model)"),
        ("mystery:model-1", "mystery"),  # the planner box is editable: an unknown vendor is still named
    ],
)
def test_who_a_spec_sends_to(spec, name):
    assert recipient(spec) == name


def test_a_server_the_user_runs_is_named_only_off_this_pc(monkeypatch):
    monkeypatch.setenv("FREEFALL_OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    assert recipient("ollama:qwen3-vl:8b") is None
    monkeypatch.setenv("FREEFALL_OLLAMA_BASE_URL", "https://gpu-box.lan:11434/v1")
    assert recipient("ollama:qwen3-vl:8b") == "the Ollama server at gpu-box.lan"
    monkeypatch.setenv("FREEFALL_VLLM_BASE_URL", "http://[::1]:8000/v1")
    assert recipient("vllm:local-model") is None


def test_recipients_follow_the_saved_preferences():
    prefs = scratch()
    demo = recipients(prefs)
    assert demo.names == () and demo.live is None  # the Demo planner and offline speech stay here
    prefs["model"] = "openrouter:anthropic/claude-haiku-5.5"
    prefs["decision"] = "openai:gpt-6-luna"
    prefs["speech"] = "openai:gpt-4o-mini-transcribe"
    r = recipients(prefs)
    assert r.screen == ("OpenRouter (Anthropic model)", "OpenAI")
    assert r.voice == ("OpenAI",)
    assert r.names == ("OpenRouter (Anthropic model)", "OpenAI")
    assert r.live == "Google"
    prefs["model"] = DEMO  # Panel.load: the Demo planner forces Windows offline dictation
    assert recipients(prefs).names == ()


def test_the_disclosure_names_everyone_and_what_they_get():
    prefs = scratch()
    lines = disclosure(recipients(prefs))
    assert lines[0].startswith("Your screen and the text of the app you use stay on this PC")
    assert lines[1] == "Hold to talk turns your voice into text on this PC."
    assert not any("Live" in line for line in lines)
    assert "Press Esc twice to stop" in lines[-1]
    prefs["model"] = "anthropic:claude-sonnet-4-6"
    prefs["speech"] = "deepseek:asr"
    lines = disclosure(recipients(prefs))
    assert "your request to Anthropic." in lines[0]
    assert lines[1] == "Hold to talk sends your voice to DeepSeek to turn it into text."
    assert lines[2] == "Live voice, when you start it, streams your microphone and the shared screen or app to Google."
    assert listed(["A"]) == "A" and listed(["A", "B"]) == "A and B" and listed("ABC") == "A, B and C"


def test_consent_covers_only_the_companies_accepted():
    none = Consent()
    assert not none.covers([])  # even when nothing leaves this PC, the page is accepted once
    assert none.stored == ""
    first = none.accept([])
    assert first.covers([]) and not first.covers(["OpenAI"])
    both = first.accept(["OpenAI", "Google"])
    assert both.covers(["Google"]) and both.covers(["OpenAI", "Google"])
    assert not both.covers(["OpenAI", "Anthropic"])
    assert both.unaccepted(["Anthropic", "OpenAI", "DeepSeek"]) == ["Anthropic", "DeepSeek"]
    assert Consent.load(both.stored) == both
    assert both.stored == '["Google", "OpenAI"]'
    assert new_line(both, ["OpenAI", "Anthropic"]) == "New since you last agreed: Anthropic."
    assert new_line(both, ["OpenAI"]) == ""
    assert new_line(none, ["OpenAI"]) == ""  # the first time, everyone is new
    for broken in ("{", "3", '{"a": 1}', '[1, "x"]', "null"):
        assert Consent.load(broken) == Consent()


def test_the_consent_survives_a_relaunch(tmp_path):
    from prefs import Prefs
    from PySide6.QtCore import QSettings

    store = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    Prefs(store)["consent"] = Consent().accept(["OpenAI", "OpenRouter (Anthropic model)"]).stored
    store.sync()
    again = Prefs(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    assert Consent.load(again["consent"]).covers(["OpenRouter (Anthropic model)", "OpenAI"])


@pytest.mark.parametrize("values", list(itertools.product([None, "Allow", "Deny"], repeat=len(SWITCHES))))
def test_the_microphone_is_allowed_unless_a_switch_is_off(values):
    switches = dict(zip(SWITCHES, values, strict=True))
    assert microphone_allowed(lambda root, path: switches[(root, path)]) == ("Deny" not in values)


def test_the_microphone_check_reads_this_pc():
    assert microphone_allowed() in (True, False)
