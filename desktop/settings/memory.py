"""Notes the planner receives with every real task, or with tasks in one app, and what memory recalls."""

import recall
from PySide6.QtWidgets import QComboBox, QMessageBox, QPlainTextEdit
from settings.form import PrefCheck, Tab
from widgets import apps, button, note


class Memory(Tab):
    title = "Memory"

    def __init__(self, prefs, library):
        super().__init__("Notes for the planner")
        self.library = library
        self.notes = dict(library.notes)
        self.scope = QComboBox()
        self.scope.addItem("Every real task", "*")
        for name in sorted(set(apps()) | set(self.notes) - {"*"}, key=str.casefold):
            if self.scope.findData(name.casefold()) < 0:
                self.scope.addItem(name, name.casefold())
        self.form.addRow("Use for", self.scope)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("Example • Prefer keyboard shortcuts and respond in French.")
        self.editor.setPlainText(self.notes.get("*", ""))
        self.editor.textChanged.connect(self.change_note)
        self.scope.currentIndexChanged.connect(
            lambda: self.editor.setPlainText(self.notes.get(self.scope.currentData(), ""))
        )
        self.form.addRow(self.editor)
        self.form.addRow(
            note(
                "Up to 990 characters per note. Notes are encrypted locally and sent to the planner when the scope matches. App notes only apply to a private target. Leave blank to delete."
            )
        )
        self.form.addRow(note("Memory", "heading"))
        self.form.addRow(PrefCheck(prefs, "recall", "Remember my recent tasks and stated preferences"))
        self.remembered = note("")
        self.form.addRow(self.remembered)
        self.forget = button("Forget them", self.forget_all, "normal")
        self.form.addRow(self.forget)
        self.form.addRow(
            note(
                "Kept encrypted on this PC and sent with your requests, so you can say “do that again” or “as I like it”. "
                "Anything that looks like a password or key is left out."
            )
        )
        self.show_remembered()

    def show_remembered(self):
        text = recall.context(self.library.recall)
        self.remembered.setText(text or "Nothing remembered yet.")
        self.forget.setEnabled(bool(text))

    def forget_all(self):
        """Forget at once, as the Mac's Clear does: Cancel in Settings does not bring them back."""
        kept = self.library.recall
        self.library.recall = recall.empty()
        try:
            self.library.save()
        except Exception:
            self.library.recall = kept
            QMessageBox.warning(self.window(), "Kitewake", "Could not update the encrypted library.")
        self.show_remembered()

    def change_note(self):
        scope = self.scope.currentData()
        value = self.editor.toPlainText().strip()
        if value:
            self.notes[scope] = value
        else:
            self.notes.pop(scope, None)

    def validate(self):
        if any(len(v) > 990 for v in self.notes.values()):
            return "Shorten the notes to 990 characters each."
        return None

    def save(self):
        self.library.notes = self.notes
        return super().save()  # the Memory switch
