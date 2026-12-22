"""Every preference Kitewake keeps, with its default. Each value has its default's type."""

from engine import ASK_EACH, DEMO, LIVE, SPEECH
from PySide6.QtCore import QSettings

from freefall.audio import local_speech

PREFS = {
    "model": DEMO,
    "chatgpt_speed": "Balanced",  # how the ChatGPT planner trades speed for care and plan use
    "decision": "local",
    "speech": SPEECH[0],
    "live": LIVE[0],
    "microphone": "",
    "language": "",
    "theme": "System",
    "hotkey": False,
    "binding": "Ctrl + Space",  # push to talk, a shortcuts.Shortcut text
    "open_binding": "Ctrl + Alt + Space",  # "" for none
    "stop_binding": "",
    "draw": True,
    "buddy": True,
    "drive": False,
    "speak": False,
    "voice": "",
    "voice_rate": "Normal",
    "autorun": False,
    "updates": False,
    "speed": "Normal",
    "pointer": "Standard",
    "countdown": 59,
    "confirmations": True,
    "task_access": ASK_EACH,
    "follow": True,
    "companion_speed": "Normal",
    "ink_seen": False,
    "self_seen": False,
    "recall": True,  # remember recent tasks and stated preferences (recall.py), as the Mac does by default
}

# Kept by the app and never shown in Settings. model_picked: Kitewake chose the planner, not the user.
# onboarding: "" before the first run, the page a first run left off on (onboarding.Step.key), or "done".
# consent: the companies accepted on the share page (onboarding.Consent.stored), "" before the first time.
# update_checked: when the last update check asked GitHub (time.time()), so the daily one asks once a day.
STATE = {"model_picked": False, "onboarding": "", "consent": "", "update_checked": 0.0}


class Prefs:
    """Typed preferences over a QSettings-like store. A key missing from PREFS and STATE raises KeyError."""

    def __init__(self, store):
        self.store = store
        self.defaults = PREFS | STATE
        if not self.stored("speech"):
            self.defaults["speech"] = local_speech.downloaded() or SPEECH[0]

    def __getitem__(self, key):
        default = self.defaults[key]
        return self.store.value(key, default, type=type(default))

    def __setitem__(self, key, value):
        if key not in self.defaults:
            raise KeyError(key)
        self.store.setValue(key, value)

    def stored(self, key):
        """True once a value was saved, even one equal to the default."""
        return self.store.contains(key)


class Unsaved(dict):
    """A store that is forgotten on exit."""

    def value(self, key, default, type=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value

    def contains(self, key):
        return key in self


def saved():
    """The signed-in user's preferences, still under the registry key Freefall for Windows used."""
    return Prefs(QSettings("FreefallWindows", "Desktop"))


def scratch():
    """Defaults in Light, in memory, so tests and the self-test never touch the user's preferences."""
    return Prefs(Unsaved(theme="Light"))
