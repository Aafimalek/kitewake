"""Notes the planner receives with every real task, or with tasks in one app."""

from PySide6.QtWidgets import QComboBox, QPlainTextEdit
from settings.form import Tab
from widgets import apps, note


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
        return True
