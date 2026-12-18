"""A small memory of the user's recent tasks and stated preferences, sent with each request.

The Windows counterpart of app/Sources/FreefallCore/Memory.swift. It lives in the encrypted library
(library.Library.recall) and leaves the PC only inside the request to the planner the user chose, where
the brain fences it as untrusted data (freefall.server.session.memory_hint).
"""

import time

from freefall import instant

MAX_TASKS = 12
MAX_PREFERENCES = 12
MAX_ENTRY_CHARS = 200
MAX_CONTEXT_CHARS = 1500  # with notes up to 990 characters, still under the brain's 2000
SECRET_WORDS = ("password", "passcode", "api key", "secret", "token")
REMEMBER = ("remember that ", "remember: ", "remember ")
STATED = ("i prefer ", "i always ", "i never ", "i like ", "i use ", "call me ", "always ", "never ", "my name is ")


def empty():
    return {"tasks": [], "preferences": []}


def looks_secret(word):
    """A long run of letters and digits, as keys and tokens are."""
    core = word.strip(".,;:!?'\"()[]{}")
    allowed = set("-_./+=")
    return (
        len(core) >= 20
        and all(c.isalnum() or c in allowed for c in core)
        and any(c.isdigit() for c in core)
        and any(c.isalpha() for c in core)
    )


def clean(text):
    """One line, capped, with anything that looks like a key or password left out. None when nothing is left."""
    if any(word in text.lower() for word in SECRET_WORDS):
        return None
    line = " ".join(w for w in text.split() if not looks_secret(w))
    return line[:MAX_ENTRY_CHARS] or None


def stated_preference(text):
    """ "Remember that I use Arc", "I prefer dark mode", "always reply in French"."""
    t = text.strip()
    lower = t.lower()
    for prefix in REMEMBER:
        if lower.startswith(prefix):
            return t[len(prefix) :]
    return t if lower.startswith(STATED) else None


def add(entries, text, now, limit):
    entries[:] = [e for e in entries if e["text"].casefold() != text.casefold()]
    entries.insert(0, {"text": text, "at": now})
    del entries[limit:]


def record(contents, task, now=None):
    """Remember a task the user asked for, and the preference it states, if any."""
    if (intent := instant.match(task, platform="windows")) and intent.kind == "type":
        return  # Literal text belongs in the focused field, not a later planner request.
    now = time.time() if now is None else now
    if not (text := clean(task)):
        return
    add(contents["tasks"], text, now, MAX_TASKS)
    if (stated := stated_preference(task)) and (preference := clean(stated)):
        add(contents["preferences"], preference, now, MAX_PREFERENCES)


def context(contents):
    """What the planner gets: "" when nothing is remembered."""
    lines = []
    if contents["preferences"]:
        lines.append("Stated preferences: " + " | ".join(e["text"] for e in contents["preferences"]))
    if contents["tasks"]:
        lines.append("Recent tasks (newest first): " + " | ".join(e["text"] for e in contents["tasks"]))
    return "\n".join(lines)[:MAX_CONTEXT_CHARS]


def valid(data):
    """A stored memory from the library, or an empty one when it is missing or malformed."""
    try:
        return {
            key: [{"text": str(e["text"]), "at": float(e["at"])} for e in data[key]] for key in ("tasks", "preferences")
        }
    except (KeyError, TypeError, ValueError):
        return empty()
