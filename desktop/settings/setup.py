"""First steps, a check of what this PC has, and the diagnostic report."""

import report
from engine import input_devices, worker_path
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMessageBox
from settings.form import Tab
from widgets import button, note

REPORT = (
    "Copies the versions, what this PC has, the planner's name, how Kitewake is set up and the last log "
    "lines, for a GitHub issue. No keys, no request text and nothing seen on screen."
)

STEPS = (
    ("1   Try it offline", "Save with fake:demo selected. Try demo uses a sample screen and never sends input."),
    ("2   Connect a model", "Choose a planner and add its key in Models. Start with Dry-run, then try Guide."),
    (
        "3   Share only what you need",
        "Choose a single visible app for Private. Background requires one. Hide private content before approving a screen.",
    ),
    (
        "4   Stay in control",
        "Press Esc twice to stop. Drive uses your real pointer. Close hides Kitewake in the tray.",
    ),
)


class Setup(Tab):
    title = "Setup"

    def __init__(self, prefs, library):
        super().__init__("Welcome to Kitewake")
        self.prefs = prefs
        self.library = library
        for title, body in STEPS:
            self.form.addRow(note(title, "heading"))
            self.form.addRow(note(body))
        actions = QHBoxLayout()
        actions.addWidget(button("Check this PC", self.diagnostics, "normal"))
        copy = button("Copy diagnostic report", self.copy_report, "normal")
        copy.setToolTip(REPORT)  # a row of its own would squeeze every wrapped step above it
        actions.addWidget(copy)
        actions.addWidget(button("Run onboarding again", self.onboard, "normal"))
        actions.addStretch()
        self.form.addRow(actions)

    def onboard(self):
        """Close Settings without saving, and walk through the first-run window again."""
        self.window().onboard = True
        self.window().reject()

    def copy_report(self):
        """Put the diagnostic report on the clipboard, with the panel's current mode in it."""
        QApplication.clipboard().setText(report.text(self.prefs, self.window().parent().mode))
        QMessageBox.information(self.window(), "Kitewake", "Diagnostic report copied. " + REPORT)

    def diagnostics(self):
        from freefall.providers._store import store_codex

        try:
            import sounddevice as sd

            audio = len(input_devices(sd))
        except Exception:
            audio = "Unavailable"
        checks = {
            "Windows worker": worker_path().is_file(),
            "Speech helper": worker_path().with_name("KitewakeSpeech.exe").is_file(),
            "Codex Store package": bool(store_codex()),
            "Local library": not self.library.unavailable,
        }
        details = [f"{name}    {'Ready' if state else 'Unavailable'}" for name, state in checks.items()]
        details.extend([f"Displays    {len(QApplication.screens())}", f"Microphone inputs    {audio}"])
        QMessageBox.information(self.window(), "Kitewake • This PC", "\n".join(details))
