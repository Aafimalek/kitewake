"""Every preference Kitewake keeps, with its default. Each value has its default's type."""

from engine import DEMO, LIVE, SPEECH
from PySide6.QtCore import QSettings

PREFS = {
    "model": DEMO,
    "decision": "local",
    "speech": SPEECH[0],
    "live": LIVE[0],
    "microphone": "",
    "language": "",
    "theme": "System",
    "hotkey": False,
    "binding": "Ctrl + Space",
    "draw": True,
    "buddy": True,
    "drive": False,
    "speak": False,
    "autorun": False,
}


class Prefs:
    """Typed preferences over a QSettings-like store. A key missing from PREFS raises KeyError."""

    def __init__(self, store):
        self.store = store

    def __getitem__(self, key):
        default = PREFS[key]
        return self.store.value(key, default, type=type(default))

    def __setitem__(self, key, value):
        if key not in PREFS:
            raise KeyError(key)
        self.store.setValue(key, value)


class Unsaved(dict):
    """A store that is forgotten on exit."""

    def value(self, key, default, type=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


def saved():
    """The signed-in user's preferences, still under the registry key Freefall for Windows used."""
    return Prefs(QSettings("FreefallWindows", "Desktop"))


def scratch():
    """Defaults in Light, in memory, so tests and the self-test never touch the user's preferences."""
    return Prefs(Unsaved(theme="Light"))
