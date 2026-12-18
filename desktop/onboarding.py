"""The first run as a pure state machine, who receives data, and the consent that covers them.

The Windows counterpart of app/Sources/FreefallCore/Onboarding.swift and Disclosure.swift. Three steps
on screen (Agent, Permissions, Voice), then an optional practice run. The Agent step has two pages: pick
the planner, then what is sent and to whom, because who receives data depends on the planner.

Two pages are gates that Skip never passes:
- share: what is sent, and to whom. Nothing moves past it until the consent covers every company that
  would receive data.
- permissions: the Windows microphone switches. Continue works without them, because each one can be
  turned on later. When they are already on, the page is passed over and counted as shown.
The only thing that can send (a dry run on your own screen, from the practice page) comes after both.
"""

import json
from dataclasses import dataclass, field
from enum import IntEnum
from urllib.parse import urlsplit

from engine import DEMO, SPEECH, Config

from freefall.audio import local_speech
from freefall.config import _is_loopback


class Step(IntEnum):
    AGENT = 0
    SHARE = 1
    PERMISSIONS = 2
    VOICE = 3
    PRACTICE = 4

    @property
    def title(self):
        return {1: "What is sent"}.get(self, self.name.capitalize())

    @property
    def tab(self):
        """The number of the step this page belongs to; the practice page has none."""
        return {0: 1, 1: 1, 2: 2, 3: 3}.get(self)

    @property
    def key(self):
        """Saved between launches (Flow.resume). Stable words, not numbers."""
        return self.name.lower()

    @classmethod
    def from_key(cls, key):
        return next((s for s in cls if s.key == key), None)

    @property
    def gate(self):
        return self in (Step.SHARE, Step.PERMISSIONS)


TABS = ("Agent", "Permissions", "Voice")


@dataclass(frozen=True)
class Facts:
    """What the app knows right now. Read fresh on every move."""

    consent_covered: bool
    permissions_granted: bool = False


@dataclass
class Flow:
    step: Step = Step.AGENT
    seen: set = field(default_factory=set)
    finished: bool = False

    def __post_init__(self):
        self.seen.add(self.step)

    @property
    def position(self):
        """ "Step 2 of 3", or the practice page after the three steps."""
        return "Practice, optional" if self.step.tab is None else f"Step {self.step.tab} of {len(TABS)}"

    @property
    def can_go_back(self):
        return self.step != Step.AGENT and not self.finished

    @property
    def can_skip(self):
        """On the agent page (lands on the disclosure) and on Voice (lands on practice). Never on a gate."""
        return self.step in (Step.AGENT, Step.VOICE) and not self.finished

    def can_continue(self, f):
        if self.finished:
            return False
        if self.step == Step.SHARE:
            return f.consent_covered
        if self.step == Step.PRACTICE:
            return self.can_finish(f)
        return True

    def may_send(self, f):
        """Only after the share page was shown, and with the consent covering everyone now."""
        return f.consent_covered and Step.SHARE in self.seen and self.step > Step.SHARE

    def can_finish(self, f):
        return f.consent_covered and Step.SHARE in self.seen and Step.PERMISSIONS in self.seen

    def can_enter(self, step, f):
        """Everything after the share page needs the consent."""
        return step <= Step.SHARE or (f.consent_covered and Step.SHARE in self.seen)

    def go(self, step):
        self.step = step
        self.seen.add(step)

    def next(self, f):
        """Continue. On the last page it finishes. False when refused. Granted permissions are passed over."""
        if not self.can_continue(f):
            return False
        if self.step == Step.PRACTICE:
            self.finished = True
            return True
        n = Step(self.step + 1)
        if not self.can_enter(n, f):
            return False
        if n == Step.PERMISSIONS and f.permissions_granted:
            self.seen.add(Step.PERMISSIONS)
            n = Step.VOICE
        self.go(n)
        return True

    def back(self):
        if not self.can_go_back:
            return False
        self.go(Step(self.step - 1))
        return True

    def skip_target(self):
        """The next gate, else the practice page. Never past a gate."""
        if not self.can_skip:
            return None
        return next((s for s in Step if s > self.step and s.gate), Step.PRACTICE)

    def skip(self, f):
        target = self.skip_target()
        if target is None or not self.can_enter(target, f):
            return False
        self.go(target)
        return True

    def review(self, f):
        """Back to the disclosure when a later page added a company the consent does not cover."""
        if self.finished or self.step <= Step.SHARE or f.consent_covered:
            return False
        self.go(Step.SHARE)
        return True

    @classmethod
    def walked(cls, step):
        """A flow that reached step through every page before it, with the consent given."""
        flow = cls()
        while flow.step < step and flow.next(Facts(consent_covered=True)):
            pass
        return flow

    @classmethod
    def resume(cls, saved, f):
        """Where a first run left off, reached through the same moves and gates as by hand."""
        flow = cls()
        target = Step.from_key(saved or "")
        while target is not None and flow.step < target and flow.next(f):
            pass
        return flow


# Who receives data. Names are what people read, so the consent is kept by name.

COMPANIES = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "openai-realtime": "OpenAI",
    "chatgpt": "OpenAI",  # the ChatGPT plan: screenshots go to OpenAI through Codex
    "anthropic": "Anthropic",
    "gemini": "Google",
    "gemini-live": "Google",
    "deepseek": "DeepSeek",
    "vercel": "Vercel",
}
ROUTED = {
    "google": "Google",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "meta-llama": "Meta",
    "meta": "Meta",
    "mistralai": "Mistral",
    "mistral": "Mistral",
    "qwen": "Alibaba Cloud",
    "x-ai": "xAI",
    "xai": "xAI",
    "deepseek": "DeepSeek",
    "moonshotai": "Moonshot AI",
    "z-ai": "Zhipu AI",
    "amazon": "Amazon",
    "microsoft": "Microsoft",
    "cohere": "Cohere",
}
SELF_HOSTED = {"ollama": "Ollama", "lmstudio": "LM Studio", "vllm": "vLLM", "openai-compatible": "model"}
# Specs that send nothing: the offline safety check, the scripted Demo, the loopback-only Whisper server.
OFFLINE = {"local", "fake", "whisper-local"}


def recipient(spec):
    """Who a provider:model spec sends data to, as people read it. None when it stays on this PC.

    A router names the model's company too ("OpenRouter (Anthropic model)"). A server the user runs
    is named only when its address is not loopback. A vendor this list does not know is named by its id.
    """
    vendor, _, model = spec.strip().partition(":")
    vendor = vendor.strip().lower()
    if not vendor or vendor in OFFLINE or spec == SPEECH[0] or local_speech.is_local(spec):
        return None
    if label := SELF_HOSTED.get(vendor):
        url = Config().base_url_unchecked(vendor)
        host = urlsplit(url).hostname
        return None if not url or _is_loopback(host) else f"the {label} server at {host or url}"
    company = COMPANIES.get(vendor)
    if company is None:
        return vendor
    routed = ROUTED.get(model.split("/")[0].strip().lower()) if "/" in model else None
    return f"{company} ({routed} model)" if routed and routed != company else company


@dataclass(frozen=True)
class Recipients:
    """Who receives what while a task runs, from the saved preferences."""

    screen: tuple  # the screen, the text of the app in use and the task
    voice: tuple  # hold-to-talk audio
    live: str | None  # Live voice's company, which hears the microphone once Live is started

    @property
    def names(self):
        """Everyone the consent must cover, in order, without Live (named again when it starts)."""
        return tuple(dict.fromkeys(self.screen + self.voice))


def recipients(prefs):
    """Who receives data with these preferences. The Demo planner keeps everything here (Panel.load)."""
    demo = prefs["model"] == DEMO
    screen = [] if demo else [recipient(prefs["model"]), recipient(prefs["decision"])]
    voice = [] if demo else [recipient(prefs["speech"])]
    return Recipients(
        tuple(dict.fromkeys(filter(None, screen))),
        tuple(filter(None, voice)),
        None if demo else recipient(prefs["live"]),
    )


def listed(names):
    """ "OpenAI", "OpenAI and Google", "OpenRouter, Google and OpenAI"."""
    names = list(names)
    return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]


def disclosure(r):
    """The share page, one paragraph per line."""
    lines = []
    if r.screen:
        lines.append(
            f"While a task runs, Kitewake sends your screen, the text of the app you use and your request to {listed(r.screen)}."
        )
    else:
        lines.append("Your screen and the text of the app you use stay on this PC: the planner runs here.")
    if r.voice:
        lines.append(f"Hold to talk sends your voice to {listed(r.voice)} to turn it into text.")
    else:
        lines.append("Hold to talk turns your voice into text on this PC.")
    if r.live:
        lines.append(
            f"Live voice, when you start it, streams your microphone and the shared screen or app to {r.live}."
        )
    lines.append(
        "Your recent tasks and stated preferences, and notes you save in Memory, are sent with your tasks. "
        "By default, Kitewake asks before each task. Change task access in Settings > Safety. "
        "Private shares one app instead of the screen. Press Esc twice to stop at any time."
    )
    return lines


@dataclass(frozen=True)
class Consent:
    """The companies the user accepted on the share page. None before the first acceptance."""

    accepted: frozenset | None = None

    @classmethod
    def load(cls, stored):
        """From the "consent" preference: a JSON list of names, or "" before the first acceptance."""
        try:
            names = json.loads(stored) if stored else None
        except ValueError:
            return cls()
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            return cls()
        return cls(frozenset(names))

    @property
    def stored(self):
        return "" if self.accepted is None else json.dumps(sorted(self.accepted))

    def unaccepted(self, names):
        return [n for n in names if n not in (self.accepted or ())]

    def covers(self, names):
        """Accepted once, and covering everyone. An empty list (nothing leaves this PC) still needs it once."""
        return self.accepted is not None and not self.unaccepted(names)

    def accept(self, names):
        return Consent((self.accepted or frozenset()) | frozenset(names))


def new_line(consent, names):
    """Under the disclosure when it comes back: who is new since the user last agreed."""
    new = consent.unaccepted(names) if consent.accepted is not None else []
    return f"New since you last agreed: {listed(new)}." if new else ""


# The Windows switches a desktop app needs to hear the microphone (Settings > Privacy > Microphone).
MICROPHONE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
SWITCHES = (
    ("HKLM", MICROPHONE),  # Microphone access for this device
    ("HKCU", MICROPHONE),  # Microphone access for this user
    ("HKCU", MICROPHONE + r"\NonPackaged"),  # Let desktop apps access your microphone
)


def registry(root, path):
    """One switch's Value, or None when Windows never wrote it (the default, on)."""
    import winreg

    hive = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[root]
    try:
        with winreg.OpenKey(hive, path) as key:
            return winreg.QueryValueEx(key, "Value")[0]
    except OSError:
        return None


def microphone_allowed(read=registry):
    """No microphone switch is off. A missing one is on, as Windows treats it."""
    return all(read(root, path) != "Deny" for root, path in SWITCHES)
