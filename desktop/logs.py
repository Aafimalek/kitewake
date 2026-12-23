"""Kitewake's own log: a small rotating file under %LOCALAPPDATA%\\Kitewake\\logs.

A port of app/Sources/FreefallCore/BrainLogs.swift, which stopped each start from erasing the error that
ended the last one. Python rotates by size instead: kitewake.log up to CAP, then kitewake.log.1 … .3.

What goes in: errors and how each task ended. What never goes in: prompts, keys, frames, element values and
anything a model wrote about the screen. Every line still passes through freefall.redact on its way to the
file, so a key echoed back inside an error cannot land there.

main() opens the log. Tests and --self-test leave it closed, or point it at a tmp directory.
"""

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from engine import secrets

from freefall.redact import redact

NAME = "kitewake.log"
CAP = 128 * 1024  # bytes per file
KEPT = 3  # kitewake.log.1 … kitewake.log.3

log = logging.getLogger("kitewake")
log.propagate = False  # only this file's handler sees it, so no other logger can widen where it goes


def folder():
    return Path(os.environ["LOCALAPPDATA"]) / "Kitewake" / "logs"


class Redacted(logging.Formatter):
    """The formatter every line goes through, so nothing reaches the file unscrubbed. The saved keys go with
    it: between tasks they are in Credential Manager only, where freefall.redact cannot find them."""

    def format(self, record):
        return redact(super().format(record), secrets())


def start(directory=None):
    """Open the rotating log and return its path. Called once from main(); calling it again reopens it. None when
    Windows refuses it, such as while another program holds the file: Kitewake then runs without a log."""
    stop()
    directory = Path(directory) if directory else folder()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(directory / NAME, maxBytes=CAP, backupCount=KEPT, encoding="utf8")
    except OSError:
        return None
    handler.setFormatter(Redacted("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return Path(handler.baseFilename)


def opened():
    """The handler writing the log, or None. Only ours: a test runner may add handlers of its own."""
    return next((h for h in log.handlers if isinstance(h, RotatingFileHandler)), None)


def stop():
    """Close the log. Windows keeps an open file undeletable, so tests end here."""
    while handler := opened():
        log.removeHandler(handler)
        handler.close()


def tail(count):
    """The last `count` lines written, oldest last. Empty while the log is closed or still empty."""
    handler = opened()
    if handler is None:
        return []
    with open(handler.baseFilename, encoding="utf8", errors="replace") as file:
        return file.read().splitlines()[-count:]
