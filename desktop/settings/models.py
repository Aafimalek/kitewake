"""The planner, the safety decision model and provider keys in Windows Credential Manager."""

from engine import DEFAULT_KEY_ENVS, MODELS, VENDORS, Request, credential
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QMessageBox
from settings.form import PrefCombo, Tab
from widgets import button, note


class Models(Tab):
    title = "Models"

    def __init__(self, prefs, library):
        super().__init__("Choose a planner")
        self.model = PrefCombo(prefs, "model", MODELS, editable=True)
        self.form.addRow("Planner", self.model)
        self.form.addRow("Safety decisions", PrefCombo(prefs, "decision", ["local", "openai:gpt-6-luna"]))
        self.form.addRow(
            note(
                "Choose a preset or edit the model ID. For ChatGPT, install Codex from the Microsoft Store and sign in there. Local planners require a running vision model."
            )
        )
        self.form.addRow(note("Windows Credential Manager", "brand"))
        self.vendor = QComboBox()
        self.vendor.addItems(sorted(VENDORS.intersection(DEFAULT_KEY_ENVS)))
        self.vendor.setCurrentText(self.model.currentText().split(":")[0])
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.vendor.currentTextChanged.connect(self.check)
        self.model.currentTextChanged.connect(lambda value: self.vendor.setCurrentText(value.split(":")[0]))
        self.check()
        self.form.addRow("Provider", self.vendor)
        self.form.addRow("API key", self.secret)
        row = QHBoxLayout()
        row.addWidget(button("Save key", self.save_key, "normal"))
        row.addWidget(button("Remove key", self.remove))
        self.form.addRow(row)

    def validate(self):
        try:
            Request("Check", self.model.currentText().strip()).validate()
        except ValueError as exc:
            return str(exc)
        return None

    def save(self):
        return self.save_key() and super().save()

    def check(self):
        self.secret.clear()
        try:
            saved = credential(self.vendor.currentText())
            self.secret.setPlaceholderText("Key saved" if saved else "Paste a key")
        except Exception:
            self.secret.setPlaceholderText("Credential Manager unavailable")

    def save_key(self):
        if not self.secret.text().strip():
            return True
        try:
            credential(self.vendor.currentText(), self.secret.text().strip())
            self.check()
            return True
        except Exception:
            QMessageBox.warning(self.window(), "Kitewake", "Windows could not save this key.")
            return False

    def remove(self):
        if (
            QMessageBox.question(
                self.window(), "Kitewake", "Delete the saved key for this provider?", defaultButton=QMessageBox.No
            )
            == QMessageBox.Yes
        ):
            try:
                credential(self.vendor.currentText(), "")
                self.check()
            except Exception:
                QMessageBox.warning(self.window(), "Kitewake", "Windows could not remove this key.")
