"""A global shortcut as Windows registers it, and which shortcuts Kitewake may take.

The Windows counterpart of app/Sources/FreefallCore/Shortcuts.swift (Shortcut and ShortcutRules). Saved as
text, "Ctrl + Shift + Space", the form the four fixed choices of earlier versions already used.
"""

from dataclasses import dataclass

# Win32 RegisterHotKey modifier bits and each modifier's virtual key, in the order Windows writes them.
MODIFIERS = {"Win": (0x8, 0x5B), "Ctrl": (0x2, 0x11), "Alt": (0x1, 0x12), "Shift": (0x4, 0x10)}
NAMED = {
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x13: "Pause",
    0x1B: "Esc",
    0x20: "Space",
    0x21: "Page Up",
    0x22: "Page Down",
    0x23: "End",
    0x24: "Home",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
    0x2C: "Print Screen",
    0x2D: "Insert",
    0x2E: "Delete",
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}
KEYS = (
    NAMED
    | {vk: chr(vk) for vk in range(0x30, 0x3A)}  # 0-9
    | {vk: chr(vk) for vk in range(0x41, 0x5B)}  # A-Z
    | {0x70 + n: f"F{n + 1}" for n in range(24)}  # F1-F24
)
VK = {name: vk for vk, name in KEYS.items()}
ESC = 0x1B


@dataclass(frozen=True)
class Shortcut:
    modifiers: frozenset  # names from MODIFIERS
    vk: int

    @classmethod
    def parse(cls, text):
        """ "Ctrl + Shift + Space" -> Shortcut, or None for text that is not one modifier set and one key."""
        parts = [p.strip() for p in text.split("+")] if text.strip() else []
        if text.strip().endswith("+"):  # "Ctrl + +" is not a key Kitewake offers
            return None
        mods = parts[:-1]
        if not parts or parts[-1] not in VK or any(m not in MODIFIERS for m in mods) or len(set(mods)) < len(mods):
            return None
        return cls(frozenset(mods), VK[parts[-1]])

    @property
    def text(self):
        return " + ".join([m for m in MODIFIERS if m in self.modifiers] + [KEYS.get(self.vk, f"Key {self.vk}")])

    @property
    def bits(self):
        """The fsModifiers of RegisterHotKey, without MOD_NOREPEAT."""
        return sum(MODIFIERS[m][0] for m in self.modifiers)

    @property
    def keys(self):
        """Every virtual key held for this shortcut, the modifiers first."""
        return tuple(MODIFIERS[m][1] for m in MODIFIERS if m in self.modifiers) + (self.vk,)

    @property
    def function_key(self):
        return 0x70 <= self.vk <= 0x87


@dataclass(frozen=True)
class Conflict:
    message: str
    blocking: bool  # refused in Settings; a warning keeps the shortcut


# What Windows and nearly every app already do with these keys.
WINDOWS = {
    "Alt + Tab": "switching windows",
    "Alt + Shift + Tab": "switching windows",
    "Alt + F4": "closing the window",
    "Alt + Esc": "switching windows",
    "Ctrl + Esc": "the Start menu",
    "Ctrl + Shift + Esc": "Task Manager",
    "Ctrl + Alt + Delete": "the security screen",
    "Ctrl + Alt + Tab": "switching windows",
    "Win + L": "locking the PC",
    "Win + D": "showing the desktop",
    "Win + E": "File Explorer",
    "Win + R": "Run",
    "Win + Tab": "Task View",
    "Win + Space": "switching the keyboard layout",
    "Win + V": "clipboard history",
    "Win + Shift + S": "taking a screenshot",
    **{
        f"Ctrl + {k}": f"{name} in most apps"
        for k, name in {
            "A": "Select all",
            "C": "Copy",
            "F": "Find",
            "N": "New",
            "O": "Open",
            "P": "Print",
            "S": "Save",
            "T": "New tab",
            "V": "Paste",
            "W": "Close",
            "X": "Cut",
            "Y": "Redo",
            "Z": "Undo",
        }.items()
    },
}
# Kept with a warning: earlier versions offered them, or only some keyboards use them.
SOFT = {
    "Alt + Space": "opening the window menu in most apps",
    "Ctrl + Space": "switching the input method on some Chinese, Japanese and Korean keyboards",
}


def conflict(shortcut, others=()):
    """None when the shortcut is fine. others: Kitewake's other shortcuts (talk, open, stop)."""
    if shortcut.vk == ESC:
        return Conflict("Esc is kept for stopping: Esc twice always stops everything.", True)
    if shortcut in others:
        return Conflict(f"{shortcut.text} is already a Kitewake shortcut. Each one needs its own keys.", True)
    if not shortcut.modifiers - {"Shift"} and not shortcut.function_key:
        return Conflict("Add Ctrl, Alt or Win so normal typing never triggers it.", True)
    if use := WINDOWS.get(shortcut.text):
        return Conflict(f"{shortcut.text} is used by Windows for {use}.", True)
    if use := SOFT.get(shortcut.text):
        return Conflict(f"{shortcut.text} is also used for {use}.", False)
    return None
