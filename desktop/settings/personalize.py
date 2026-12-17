"""Appearance, the push-to-talk shortcut, Guide ink, the companion, Drive and saved history."""

from hotkeys import BINDINGS
from PySide6.QtWidgets import QCheckBox
from settings.form import PrefCheck, PrefCombo, Tab
from widgets import note


class Personalize(Tab):
    title = "Personalize"

    def __init__(self, prefs, library):
        super().__init__("Desktop preferences")
        self.library = library
        self.form.addRow("Appearance", PrefCombo(prefs, "theme", ["System", "Light", "Dark"]))
        self.form.addRow(PrefCheck(prefs, "hotkey", "Enable global push to talk"))
        self.form.addRow("Shortcut", PrefCombo(prefs, "binding", list(BINDINGS)))
        self.form.addRow(PrefCheck(prefs, "draw", "Show Guide annotations and answer cards"))
        self.form.addRow(PrefCheck(prefs, "buddy", "Show the companion at action targets"))
        self.form.addRow(PrefCheck(prefs, "drive", "Allow Drive after confirming each task"))
        self.keep = QCheckBox("Remember my last 50 tasks on this PC")
        self.keep.setChecked(library.remember)
        self.form.addRow(self.keep)
        self.form.addRow(
            note(
                "Saved history includes prompts and activity. Turning this off removes the saved history on disk. Clear the current session from History."
            )
        )

    def save(self):
        self.library.remember = self.keep.isChecked()
        return super().save()
