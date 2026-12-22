"""Copy diagnostic report: what a person can paste into an issue so "it does not work" arrives with evidence.

A port of app/Sources/FreefallCore/DiagnosticReport.swift. It holds only facts the app already shows: the
versions, what this PC has, which planner is selected and how Kitewake is set up, plus the last lines of
Kitewake's own log (desktop/logs.py), which never carries a prompt.

It never holds a key, the text of a request, a note, a frame or anything read off the screen. The planner is
named by its vendor and model, never by its key, and every log line is run through freefall.redact with the
saved keys added, then has its quoted text blanked, so a line that echoed a request or a key cannot survive.
"""

import os
import re
import sys

from engine import credential, secrets, worker_path
from identity import VERSION
from PySide6.QtWidgets import QApplication

import logs
from freefall.redact import redact

LINES = 40  # log lines kept, newest last
LIMIT = 300  # characters per line

# Quoted text is the one shape that can carry a request or a typed line, so it is blanked whole. An unclosed
# quote blanks to the end of the line, so a cut-off line never leaks its tail.
QUOTED = [
    (re.compile(r'"(?:[^"\\]|\\.?)*(?:"|$)'), '"…"'),
    (re.compile(r"“[^”]*(?:”|$)"), "“…”"),
    (re.compile(r"(^|[\s(\[=:])'(?:[^'\\]|\\.?)*(?:'|$)"), r"\1'…'"),
]

HEADER = "Kitewake report (no keys, no request text, no screen content)"


def scrub(line, keys):
    """One log line, safe to paste: keys out, the home folder shortened, quoted text blanked, and cut."""
    text = redact(line, keys)
    home = os.environ.get("USERPROFILE", "")
    if home:
        text = text.replace(home, "%USERPROFILE%")
    for pattern, blank in QUOTED:
        text = pattern.sub(blank, text)
    return text[: LIMIT - 1] + "…" if len(text) > LIMIT else text


def facts(prefs, mode):
    """The settings and states the app already shows, as "Name: value" lines."""
    screens = QApplication.screens()
    displays = ", ".join(f"{s.size().width()}x{s.size().height()} at {s.devicePixelRatio():g}x" for s in screens)
    switches = ("draw", "buddy", "drive", "speak", "autorun", "hotkey", "updates")
    return [
        f"Kitewake: {VERSION}",
        f"Windows: {'.'.join(str(n) for n in sys.getwindowsversion()[:3])}",
        f"Python: {sys.version.split()[0]}",
        f"Displays: {len(screens)} ({displays})" if screens else "Displays: none",
        f"Worker: {'present' if worker_path().is_file() else 'missing'}",
        f"Speech helper: {'present' if worker_path().with_name('KitewakeSpeech.exe').is_file() else 'missing'}",
        f"Planner: {prefs['model']}, key {'saved' if credential(prefs['model'].partition(':')[0]) else 'none'}",
        f"ChatGPT speed: {prefs['chatgpt_speed']}",
        f"Safety decisions: {prefs['decision']}",
        f"Speech: {prefs['speech']}, live {prefs['live']}",
        f"Mode: {mode}, theme {prefs['theme']}, confirmation waits {prefs['countdown']} s",
        "Switches: " + ", ".join(f"{name} {'on' if prefs[name] else 'off'}" for name in switches),
    ]


def text(prefs, mode):
    """The whole report, ready for the clipboard."""
    keys = secrets()
    kept = [scrub(line, keys) for line in logs.tail(LINES)]
    body = [HEADER, "", *facts(prefs, mode), "", f"--- log: {len(kept)} lines ---", *kept]
    return "\n".join(body) + "\n"
