"""Private desktop data. DPAPI is scoped to the signed-in Windows user."""

import json
import os
import tempfile
from pathlib import Path

import win32crypt

from freefall.server.routines import catalog


class Library:
    def __init__(self, path=None):
        self.path = path or Path(os.environ["LOCALAPPDATA"]) / "FreefallWindows" / "library.dat"
        self.notes = {}
        self.routines = []
        self.history = []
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
            self.history = data["history"] if self.remember else []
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
            history=self.history[:50] if self.remember else [],
        )
        catalog(data)
        payload = win32crypt.CryptProtectData(json.dumps(data).encode(), "Kitewake", None, None, None, 1)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(payload)
        try:
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def memory(self, target):
        general = self.notes.get("*", "")
        specific = self.notes.get(target.casefold(), "") if target else ""
        return "\n".join(filter(None, [general, specific]))
