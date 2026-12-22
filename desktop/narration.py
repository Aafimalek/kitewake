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


# With none of these held, a character key types its character: Shift+A types "A", and so does a chord of letters.
COMMAND_KEYS = {"control", "option", "cmd", "rightcontrol", "rightoption", "rightcmd"}


def pressing(a, name):
    """A shortcut by its keys. Keys that type characters (a letter alone, with Shift, or several letters at once) are
    only "Typing", so a password pressed key by key never shows."""
    ks = a["keys"]
    chars = sum(len(k) == 1 for k in ks)
    if chars > 1 or chars and not COMMAND_KEYS & set(ks):
        return "Typing"
    return "Pressing " + "+".join(map(key, ks))


def holding(a, name):
    if a["key"] == "mouse":
        return "Holding the mouse button"
    return "Typing" if len(a["key"]) == 1 else "Holding " + key(a["key"])


def element_name(name):
    """The name of the element a step acts on, when the pill may show it: a plain name with at least two letters.
    A title can hold an address or a path, and an on-screen keypad's "4" would spell a PIN click by click."""
    name = one_line(name, limit=len(name))  # line breaks and invisible characters go; nothing is cut
    return one_line(name) if plain(name) and sum(map(str.isalpha, name)) >= 2 else ""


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
    browser, raw = "", a["text"].strip()
    if raw.startswith("Brave ") and SCHEME.match(raw[6:]):  # exactly as link_error reads it: "Brave " with one space
        text, browser = raw[6:], " in Brave"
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
        site = site and site.encode("idna").decode()  # a lookalike letter shows as xn--, never as the site it mimics
    except ValueError:  # UnicodeError included: a label too long for a site name
        site = None
    return f"Opening {one_line(site)}{browser}" if site and plain(site) else f"Opening a link{browser}"


# Each verb the brain sends to the client (Command.verb, freefall/commands.py) and what the pill says while it
# runs, from the line's arguments and the name of the element it acts on. Verbs not listed (say, done, note, task,
# wait, point, drawings, release, and copy, which engine.Desktop hands the panel separately) leave the pill as it
# is. Typing never says what it types.
STEPS = {
    "move": lambda a, name: "Moving the pointer",
    "click": lambda a, name: (
        "Right-clicking" if a["button"] == "right" else "Double-clicking" if a["count"] == 2 else "Clicking"
    ),
    "double": lambda a, name: "Double-clicking",
    "drag": lambda a, name: "Dragging",
    "scroll": scrolling,
    "type": lambda a, name: "Typing",
    "press": pressing,
    "hold": holding,
    "open": opening,
    "inspect": lambda a, name: "Looking closer",
    "el_press": lambda a, name: f"Clicking {name}".strip(),
    "el_focus": lambda a, name: f"Selecting {name}".strip(),
    "el_type": lambda a, name: "Typing",
}


LABEL_CHARS = 80


def pointing(cmd):
    """The label a Guide point shows beside the kite: "" for none, or None when the line is not a point.

    Only `point X Y "label"` and `point #N "label"` have one; the model wrote it as the instruction to show. A
    `point #N` without a label shows the element's name, when it is plain. Typing never reaches it."""
    ref = cmd.get("element")
    parsed = parse_line(cmd["line"], elements={ref["n"]: {}} if ref else None)
    if not isinstance(parsed, Command) or parsed.verb not in ("point_at", "el_point"):
        return None
    label = one_line(parsed.args["label"], limit=LABEL_CHARS)
    return label or (element_name(cmd.get("name", "")) if parsed.verb == "el_point" else "")


def narrate(cmd):
    """What one computer.commands entry does, or None when the pill should keep what it says.

    `name` is the title of the element the line acts on (`press #12`), which engine.Desktop adds. It comes from the
    target app, so only a plain name shows.
    """
    ref = cmd.get("element")
    # An element line parses only against a table: give it one with an empty element under the line's id.
    parsed = parse_line(cmd["line"], elements={ref["n"]: {}} if ref else None)
    step = STEPS.get(parsed.verb) if isinstance(parsed, Command) else None
    return step(parsed.args, element_name(cmd.get("name", ""))) if step else None
