"""How Drive moves, when your own pointer takes over, and how long a confirmation waits."""

from engine import ALLOW_ALL, ALLOW_OPEN, ASK_EACH
from PySide6.QtWidgets import QComboBox
from settings.form import PrefCheck, PrefCombo, Tab
from widgets import note

# The worker's --speed values, as Settings names them (clients/core/src/plan.rs Speed). Its Fast moves
# like Normal, so it is not offered.
SPEEDS = {
    "Careful": "In Drive the pointer glides to each target, so you can follow it and take over before it clicks.",
    "Normal": "In Drive the pointer moves straight to each target.",
}
# The worker's --pointer values (clients/core/src/safety.rs PointerTolerance), with the Mac's notes.
POINTERS = {
    "Sensitive": "The smallest pointer move stops a task.",
    "Standard": "A short pointer move stops a task.",
    "Assistive": "For gamepad, head and other assistive pointers: drift is ignored, a deliberate move still stops a task.",
}
COUNTDOWNS = (10, 20, 30, 59)  # seconds; the brain gives up on a confirmation after 60


class Safety(Tab):
    title = "Safety"

    def __init__(self, prefs, library):
        super().__init__("Control and safety")
        self.prefs = prefs
        access = PrefCombo(prefs, "task_access", [ASK_EACH, ALLOW_OPEN, ALLOW_ALL])
        self.form.addRow("Task access", access)
        self.form.addRow(
            note(
                "Skip “Allow this task?” for local Open and Switch commands or for all tasks. All tasks can share the selected "
                "screen or app and notes with your providers and use the selected mode without asking again. "
                "Live voice always asks."
            )
        )
        self.speed = PrefCombo(prefs, "speed", list(SPEEDS))
        self.speed_note = note("")
        self.speed.currentTextChanged.connect(lambda name: self.speed_note.setText(SPEEDS.get(name, "")))
        self.form.addRow("Speed", self.speed)
        self.form.addRow(self.speed_note)
        self.pointer = PrefCombo(prefs, "pointer", list(POINTERS))
        self.pointer_note = note("")
        self.pointer.currentTextChanged.connect(
            lambda name: self.pointer_note.setText(POINTERS.get(name, "") + " Used in Drive and Dry-run.")
        )
        self.form.addRow("Pointer tolerance", self.pointer)
        self.form.addRow(self.pointer_note)
        self.form.addRow(
            PrefCheck(prefs, "confirmations", "Ask before sending, deleting, paying or entering a password")
        )
        self.form.addRow(
            note(
                "When off, Kitewake can do these without asking. Shortcuts that quit an app or close a window "
                "or tab still ask."
            )
        )
        self.countdown = QComboBox()
        for seconds in COUNTDOWNS:
            self.countdown.addItem(f"{seconds} s", seconds)
        saved = self.countdown.findData(prefs["countdown"])
        self.countdown.setCurrentIndex(saved if saved >= 0 else len(COUNTDOWNS) - 1)
        self.form.addRow("Confirmation waits", self.countdown)
        self.form.addRow(note("If time runs out, Kitewake refuses the action. Esc twice always stops a task."))
        for combo in (self.speed, self.pointer):
            combo.currentTextChanged.emit(combo.currentText())

    def save(self):
        self.prefs["countdown"] = self.countdown.currentData()
        return super().save()
