"""What each step of a running task does, in plain words for the companion pill: "Clicking Save", "Typing"."""

import re
from urllib.parse import urlsplit

from freefall.commands import Command, parse_line
from freefall.open_links import SCHEME, instant_link

NAME_CHARS = 40
FOLDER = re.compile(r"^(?:[a-zA-Z]:)?[\\/]")  # "C:\Users", "\\server\share": a path, not a link with the scheme "c"
SWITCH = "@switch "  # freefall/instant.py: "switch to Notepad"; the client reads it in any case


def plain(text):
    """Whether the pill may show this name: letters, digits, spaces and . - _ ' ( ) + only, as app, folder and site
    names have. Anything else (a path, a query, an address, an escape) can carry a token, so it is never shown."""
    return bool(text) and all(ch.isalnum() or ch in " .-_'()+" for ch in text)


# The brain's canonical key names (freefall/act/keys.py) as a Windows keyboard labels them. On Windows "cmd" is the
# Windows key and "delete" is Backspace.
KEYS = {
    "control": "Ctrl",
    "option": "Alt",
    "cmd": "Win",
    "rightcontrol": "Right Ctrl",
    "rightoption": "Right Alt",
    "rightcmd": "Right Win",
    "rightshift": "Right Shift",
    "return": "Enter",
    "escape": "Esc",
    "delete": "Backspace",
    "forwarddelete": "Delete",
    "pageup": "Page Up",
    "pagedown": "Page Down",
    "capslock": "Caps Lock",
    "volumeup": "Volume Up",
    "volumedown": "Volume Down",
}


def one_line(text, limit=NAME_CHARS):
    """Untrusted text as one short line: line breaks become spaces, other control and format characters go."""
    text = " ".join("".join(ch if ch.isprintable() or ch.isspace() else "" for ch in text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def key(name):
    return KEYS.get(name, name.upper() if len(name) == 1 else name.capitalize())


def scrolling(a, name):
    dx, dy = a["dx"], a["dy"]
    if abs(dy) >= abs(dx):
        way = "down" if dy > 0 else "up" if dy < 0 else ""
    else:
        way = "right" if dx > 0 else "left"
    return f"Scrolling {way}".strip()


def opening(a, name):
    """An app by its name, a folder by its last part, a web link by its site, read the way the brain reads them
    (freefall/open_links.py: with or without a scheme, and "Brave <link>"). A name that is not plain is never shown."""
    text = " ".join(a["text"].split())
    if text[: len(SWITCH)].lower() == SWITCH:
        target = text[len(SWITCH) :]
        return f"Switching to {one_line(target)}" if plain(target) else "Switching apps"
    browser = ""
    if text[:6].lower() == "brave " and SCHEME.match(text[6:]):
        text, browser = text[6:], " in Brave"
    if FOLDER.match(text):
        last = re.split(r"[\\/]", text.rstrip("\\/"))[-1]
        return f"Opening {one_line(last)}" if plain(last) else "Opening a folder"
    if (link := instant_link(text)) is None:
        return f"Opening {one_line(text)}" if plain(text) else "Opening a link"
    scheme = link.partition(":")[0].lower()
    if scheme == "mailto":
        return "Opening an email draft"
    try:
        site = urlsplit(link).hostname if scheme in ("http", "https") else None
    except ValueError:
        site = None
    return f"Opening {one_line(site)}{browser}" if site and plain(site) else f"Opening a link{browser}"


# Each verb the brain sends to the client (Command.verb, freefall/commands.py) and what the pill says while it
# runs, from the line's arguments and the name of the element it acts on. Verbs not listed (say, done, note, task,
# wait, point, drawings, release) leave the pill as it is. Typing never says what it types.
STEPS = {
    "move": lambda a, name: "Moving the pointer",
    "click": lambda a, name: (
        "Right-clicking" if a["button"] == "right" else "Double-clicking" if a["count"] == 2 else "Clicking"
    ),
    "double": lambda a, name: "Double-clicking",
    "drag": lambda a, name: "Dragging",
    "scroll": scrolling,
    "type": lambda a, name: "Typing",
    # A lone letter or digit is typing (a PIN key by key); a key with modifiers is a shortcut.
    "press": lambda a, name: (
        "Typing" if len(ks := a["keys"]) == 1 and len(ks[0]) == 1 else "Pressing " + "+".join(map(key, ks))
    ),
    "hold": lambda a, name: "Holding the mouse button" if a["key"] == "mouse" else "Holding " + key(a["key"]),
    "open": opening,
    "copy": lambda a, name: "Copying part of the screen",
    "inspect": lambda a, name: "Looking closer",
    "el_press": lambda a, name: f"Clicking {name}".strip(),
    "el_focus": lambda a, name: f"Selecting {name}".strip(),
    "el_type": lambda a, name: "Typing",
}


def narrate(cmd):
    """What one computer.commands entry does, or None when the pill should keep what it says.

    `name` is the name of the element the line acts on (`press #12`), which engine.Desktop adds; it comes from the
    target app, so it is cut to one short line.
    """
    ref = cmd.get("element")
    # An element line parses only against a table: give it one with an empty element under the line's id.
    parsed = parse_line(cmd["line"], elements={ref["n"]: {}} if ref else None)
    step = STEPS.get(parsed.verb) if isinstance(parsed, Command) else None
    return step(parsed.args, one_line(cmd.get("name", ""))) if step else None
