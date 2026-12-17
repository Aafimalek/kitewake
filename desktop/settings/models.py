"""The planner, the safety decision model and provider keys in Windows Credential Manager."""

import keycheck
from engine import DEFAULT_KEY_ENVS, DEMO, MODELS, VENDORS, Request, credential
from PySide6.QtCore import QEventLoop, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout, QWidget
from settings.form import PrefCombo, Tab
from widgets import Background, button, note

from freefall import first_model


class KeyField(QWidget):
    """One provider's API key. Check and save asks the provider about the key before it is stored."""

    saved = Signal(str)  # the vendor whose key was stored
    answered = Signal(bool)  # a check answered, True when it stored the key

    def __init__(self, vendor):
        super().__init__()
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setAccessibleName("API key")
        self.secret.textEdited.connect(self.hide_verdict)
        self.check_button = button("Check and save", self.check, "normal")
        self.verdict = note("")
        self.unchecked = button("Save without checking", lambda: self.store(keycheck.Verdict.NOT_VERIFIED))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        entry = QHBoxLayout()
        entry.addWidget(self.secret, 1)
        entry.addWidget(self.check_button)
        layout.addLayout(entry)
        layout.addWidget(self.verdict)
        layout.addWidget(self.unchecked, 0, Qt.AlignLeft)
        self.vendor = vendor

    @property
    def vendor(self):
        return self._vendor

    @vendor.setter
    def vendor(self, vendor):
        self._vendor = vendor
        self.refresh()

    def refresh(self):
        """Empty the field and say whether a key is saved for this vendor."""
        self.secret.clear()
        self.hide_verdict()
        try:
            self.secret.setPlaceholderText("Key saved" if credential(self.vendor) else "Paste a key")
        except Exception:
            self.secret.setPlaceholderText("Credential Manager unavailable")

    def hide_verdict(self):
        self.verdict.hide()
        self.unchecked.hide()

    def tell(self, message, unchecked=False):
        self.verdict.setText(message)
        self.verdict.show()
        self.unchecked.setVisible(unchecked)
        window = self.window()  # taller, so the form does not squeeze the wrapped message
        window.resize(window.width(), max(window.height(), window.sizeHint().height()))

    def check(self):
        key = self.secret.text().strip()
        if not key or not self.check_button.isEnabled():
            return
        asked = self.vendor, key
        self.check_button.setText("Checking")
        self.check_button.setEnabled(False)
        Background(lambda: keycheck.check(*asked), lambda verdict: self.checked(asked, verdict), self)

    def checked(self, asked, verdict):
        self.check_button.setText("Check and save")
        self.check_button.setEnabled(True)
        stored = False
        if asked == (self.vendor, self.secret.text().strip()):  # else the user moved on, and the answer is dropped
            if verdict.saves:
                stored = self.store(verdict)
            else:
                self.tell(verdict.message, unchecked=True)
        self.answered.emit(stored)

    def store(self, verdict):
        try:
            credential(self.vendor, self.secret.text().strip())
        except Exception:
            self.tell("Windows could not save this key.")
            return False
        self.refresh()
        self.tell(verdict.message)
        self.saved.emit(self.vendor)
        return True

    def commit(self):
        """Check a pasted key and wait for the answer. True when nothing is pasted or the key was stored."""
        if not self.secret.text().strip():
            return True
        window = self.window()
        loop = QEventLoop()
        answers = []

        def answered(stored):
            answers.append(stored)
            loop.quit()

        self.answered.connect(answered)
        self.check()  # or wait for the check already running
        window.setEnabled(False)  # no second Save, Cancel or edit while the provider answers
        try:
            loop.exec()
        finally:
            window.setEnabled(True)
            self.answered.disconnect(answered)
        return answers == [True] and window.isVisible()


class Models(Tab):
    title = "Models"

    def __init__(self, prefs, library):
        super().__init__("Choose a planner")
        self.prefs = prefs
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
        self.key = KeyField(self.vendor.currentText())
        self.key.saved.connect(self.key_saved)
        self.vendor.currentTextChanged.connect(lambda vendor: setattr(self.key, "vendor", vendor))
        self.model.currentTextChanged.connect(lambda value: self.vendor.setCurrentText(value.split(":")[0]))
        self.form.addRow("Provider", self.vendor)
        self.form.addRow("API key", self.key)
        row = QHBoxLayout()
        row.addWidget(button("Remove key", self.remove))
        row.addStretch()
        self.form.addRow(row)

    def validate(self):
        try:
            Request("Check", self.model.currentText().strip()).validate()
        except ValueError as exc:
            return str(exc)
        return None

    def save(self):
        if not self.key.commit():
            return False
        if self.model.currentText().strip() != self.prefs["model"]:
            self.prefs["model_picked"] = False  # the user chose this planner
        return super().save()

    def key_saved(self, vendor):
        """A key saved on the Demo model selects that key's provider (ModelChoice.providerAfterSavingKey)."""
        if self.model.currentText().strip() == DEMO and (model := first_model.default_model(vendor)):
            self.model.setCurrentText(f"{vendor}:{model}")

    def remove(self):
        if (
            QMessageBox.question(
                self.window(), "Kitewake", "Delete the saved key for this provider?", defaultButton=QMessageBox.No
            )
            == QMessageBox.Yes
        ):
            try:
                credential(self.vendor.currentText(), "")
                self.key.refresh()
            except Exception:
                QMessageBox.warning(self.window(), "Kitewake", "Windows could not remove this key.")
