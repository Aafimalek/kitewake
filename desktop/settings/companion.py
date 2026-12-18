"""The companion, the drawings, and what of Kitewake the model may see."""

from companion import SPEEDS
from settings.form import PrefCheck, PrefCombo, Tab
from widgets import note


class Companion(Tab):
    title = "Companion"

    def __init__(self, prefs, library):
        super().__init__("Companion and drawings")
        self.form.addRow(PrefCheck(prefs, "buddy", "Show the companion at action targets"))
        self.form.addRow(PrefCheck(prefs, "follow", "Follow my cursor when idle"))
        self.form.addRow("Companion speed", PrefCombo(prefs, "companion_speed", list(SPEEDS)))
        self.form.addRow(
            note("Its pill says what Kitewake is doing. Stop on the pill ends a task; in Drive, press Esc twice.")
        )
        self.form.addRow(PrefCheck(prefs, "draw", "Show Guide annotations and answer cards"))
        self.form.addRow(note("One Esc clears them, and a click dismisses one."))
        self.form.addRow(PrefCheck(prefs, "ink_seen", "Let the model see its drawings"))
        self.form.addRow(
            note(
                "On: the drawings are in the screenshots, so the model can check where it drew. Private never has them."
            )
        )
        self.form.addRow(PrefCheck(prefs, "self_seen", "Let the model see Kitewake"))
        self.form.addRow(note("Off: the companion, its pill, the panel and dialogs are hidden from screen capture."))
