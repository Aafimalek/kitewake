"""Appearance, the global shortcuts, Drive, saved history and sign-in."""

import startup
from PySide6.QtWidgets import QCheckBox, QMessageBox
from settings.form import PrefCheck, PrefCombo, ShortcutField, Tab
from widgets import note


class Personalize(Tab):
    title = "Personalize"

    def __init__(self, prefs, library):
        super().__init__("Desktop preferences")
        self.library = library
        self.form.addRow("Appearance", PrefCombo(prefs, "theme", ["System", "Light", "Dark"]))
        self.form.addRow(PrefCheck(prefs, "hotkey", "Enable global push to talk"))
        talk = ShortcutField(prefs, "binding")
        show = ShortcutField(prefs, "open_binding", clearable=True)
        stop = ShortcutField(prefs, "stop_binding", clearable=True)
        for field in (talk, show, stop):
            field.others = lambda field=field: [f.shortcut for f in (talk, show, stop) if f is not field and f.shortcut]
        self.form.addRow("Push to talk (hold)", talk)
        self.form.addRow("Open Kitewake", show)
        self.form.addRow("Also stop with", stop)
        self.form.addRow(
            note(
                "Esc twice always stops everything and cannot be changed. Shortcuts Windows already uses, such as "
                "Alt + Tab or Ctrl + C, are refused."
            )
        )
        self.form.addRow(PrefCheck(prefs, "drive", "Allow Drive after confirming each task"))
        self.form.addRow(PrefCheck(prefs, "updates", "Check GitHub for a newer Kitewake once a day"))
        self.keep = QCheckBox("Remember my last 50 tasks on this PC")
        self.keep.setChecked(library.remember)
        self.form.addRow(self.keep)
        self.form.addRow(
            note(
                "Saved history includes prompts and activity. Turning this off removes the saved history on disk. Clear the current session from History."
            )
        )
        self.login = QCheckBox("Open Kitewake in the tray when I sign in to Windows")
        self.login.setChecked(startup.enabled())
        if not startup.command():
            self.login.setEnabled(self.login.isChecked())  # can still be turned off
            self.login.setToolTip("Only the installed or portable Kitewake can open at sign-in.")
        self.form.addRow(self.login)

    def save(self):
        self.library.remember = self.keep.isChecked()
        if self.login.isChecked() != startup.enabled():
            try:
                startup.enable(self.login.isChecked())
            except OSError:
                QMessageBox.warning(self.window(), "Kitewake", "Windows could not change opening at sign-in.")
                return False
        return super().save()
