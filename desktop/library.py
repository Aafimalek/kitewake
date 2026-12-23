"""Private desktop data. DPAPI is scoped to the signed-in Windows user."""

import json
import os
import tempfile
from pathlib import Path

import recall
import win32crypt
from tasks import Task

from freefall.server.routines import catalog


class Library:
    def __init__(self, path=None):
        self.path = path or Path(os.environ["LOCALAPPDATA"]) / "FreefallWindows" / "library.dat"
        self.notes = {}
        self.routines = []
        self.history = []
        self.recall = recall.empty()  # recent tasks and stated preferences (recall.py)
        self.remember = False
        self.unavailable = False

    def load(self):
        try:
            payload = self.path.read_bytes()
            _, raw = win32crypt.CryptUnprotectData(payload, None, None, None, 1)
            data = json.loads(raw)
            catalog(data)
            self.notes, self.routines = data["notes"], data["routines"]
            self.remember = data["remember"]
            self.history = [Task.loaded(row) for row in data["history"]] if self.remember else []
            self.recall = recall.valid(data.get("recall", {}))  # absent before this version
        except FileNotFoundError:
            return
        except Exception:
            self.unavailable = True

    def save(self):
        if self.unavailable:
            raise ValueError("Could not unlock the library. The original file has been preserved.")
        data = dict(
            notes=self.notes,
            routines=self.routines,
            remember=self.remember,
            history=[task.saved() for task in self.history[:50]] if self.remember else [],
            recall=self.recall,
        )
        catalog(data)
        payload = win32crypt.CryptProtectData(json.dumps(data).encode(), "Kitewake", None, None, None, 1)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False)
        tmp = Path(file.name)
        try:  # the write too: a full disk must not keep a part of every save
            with file:
                file.write(payload)
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def memory(self, target, recalled=False):
        """What the planner gets with a task: the notes for its scope, then what memory recalls, within 2000."""
        general = self.notes.get("*", "")
        specific = self.notes.get(target.casefold(), "") if target else ""
        notes = "\n".join(filter(None, [general, specific]))
        room = 2000 - len(notes) - 1
        extra = recall.context(self.recall)[: max(0, room)] if recalled else ""
        return "\n".join(filter(None, [notes, extra]))
