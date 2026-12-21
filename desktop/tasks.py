"""What a finished task and each of its actions cost. The panel, History and the saved library share this record."""

import re
from dataclasses import dataclass, field
from datetime import datetime

from freefall.commands import VERB_ALIASES

# The brain reports these per command (clock.report). Freefall for Mac shows the same six, in this order.
CLOCKS = (("See", "obs"), ("Send", "net"), ("Think", "inf"), ("Act", "disp"), ("App", "app"), ("Check", "fb"))


def safe_line(line):
    """A command line with its text dropped, so no field value is ever shown, saved or copied.

    `type` takes its text quoted, single-quoted or bare (freefall/commands.py:416), so it goes by the verb, read as
    the brain reads it: any case, an alias such as `write`, and no space needed before a quote.
    """
    verb = re.match(r"[A-Za-z_]*", line).group().lower()
    if VERB_ALIASES.get(verb, verb) == "type":
        return "type text"
    return line.partition(' "')[0].partition(" '")[0][:180]


def shorten(text, limit=30):
    """A request narrow enough for a recent row, cut in the middle the way Freefall for Mac cuts it."""
    return text if len(text) <= limit else text[: limit // 2 - 1] + "…" + text[-limit // 2 :]


@dataclass
class Step:
    """One command the brain dispatched, and the six clocks it reported for it (ms, some unmeasured)."""

    line: str = ""  # empty while the confirmation for this command is still open
    ms: list = field(default_factory=lambda: [None] * len(CLOCKS))
    waited: float = 0.0  # ms of Act spent waiting for your confirmation
    left: int = 0  # seconds left on the confirmation that is open now; never saved

    @property
    def total(self):
        return sum(value for value in self.ms if value)


@dataclass
class Task:
    """One request, start to finish."""

    at: str  # the stamp the rows show; records saved before `started` existed carry only this
    result: str
    log: str
    request: str
    mode: str = ""
    started: float = 0.0  # epoch seconds, 0 when the record predates this field
    seconds: float = 0.0
    steps: list = field(default_factory=list)

    @property
    def waited(self):
        return sum(step.waited for step in self.steps)

    def saved(self):
        return dict(
            at=self.at,
            result=self.result,
            log=self.log,
            request=self.request,
            mode=self.mode,
            started=self.started,
            seconds=self.seconds,
            steps=[dict(line=s.line, ms=s.ms, waited=s.waited) for s in self.steps],
        )

    @classmethod
    def loaded(cls, row):
        """A saved record. A list is history from before this record existed: (stamp, result, log, request)."""
        if isinstance(row, (list, tuple)):
            at, result, log, request = row
            return cls(at=at, result=result, log=log, request=request)
        return cls(
            at=row["at"],
            result=row["result"],
            log=row["log"],
            request=row["request"],
            mode=row.get("mode", ""),
            started=row.get("started", 0.0),
            seconds=row.get("seconds", 0.0),
            steps=[Step(line=s["line"], ms=s["ms"], waited=s["waited"]) for s in row.get("steps", ())],
        )


def duration(seconds):
    """How long something took, in the words Freefall for Mac uses."""
    if seconds < 10:
        return f"{seconds:.1f} s"
    if seconds < 60:
        return f"{seconds:.0f} s"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.0f} h"


def pace(ms):
    """What one action cost. Most actions take milliseconds, and "0.0 s" would say nothing about them."""
    return f"{ms:.0f} ms" if ms < 1000 else duration(ms / 1000)


def age(started, now):
    """How long ago a task ran: minutes, hours, then the weekday. Empty for a record with no start time."""
    if not started:
        return ""
    passed = max(0.0, now - started)
    if passed < 3600:
        return f"{max(1, int(passed / 60))} m"
    if passed < 86400:
        return f"{int(passed / 3600)} h"
    return datetime.fromtimestamp(started).strftime("%a")


def day(started, now):
    """The heading a task belongs under. Records with no start time are Earlier, like the oldest tasks."""
    if not started:
        return "Earlier"
    today = datetime.fromtimestamp(now).date()
    ran = datetime.fromtimestamp(started).date()
    gap = (today - ran).days
    return "Today" if gap == 0 else "Yesterday" if gap == 1 else "Earlier"
