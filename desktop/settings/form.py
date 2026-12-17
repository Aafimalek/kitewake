"""What every Settings tab is made of: a page with a heading, and fields bound to one preference each."""

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QWidget
from widgets import note


class PrefCombo(QComboBox):
    """Choices for one preference. An empty value shows the first choice."""

    def __init__(self, prefs, key, choices, editable=False):
        super().__init__()
        self.prefs, self.key = prefs, key
        self.setEditable(editable)
        self.addItems(choices)
        self.setCurrentText(prefs[key] or choices[0])

    def save(self):
        self.prefs[self.key] = self.currentText().strip()


class PrefCheck(QCheckBox):
    """An on and off switch for one preference."""

    def __init__(self, prefs, key, title):
        super().__init__(title)
        self.prefs, self.key = prefs, key
        self.setChecked(prefs[key])

    def save(self):
        self.prefs[self.key] = self.isChecked()


class Tab(QWidget):
    """A Settings page: a heading over a form. Saving the page saves its bound fields."""

    def __init__(self, heading):
        super().__init__()
        self.form = QFormLayout(self)
        self.form.setContentsMargins(15, 16, 15, 16)
        self.form.setSpacing(12)
        self.form.addRow(note(heading, "brand"))

    def validate(self):
        """The problem to show before anything is saved, or None."""
        return None

    def save(self):
        """Store the page. False keeps Settings open, after the page has told the user why."""
        for field in [*self.findChildren(PrefCombo), *self.findChildren(PrefCheck)]:
            field.save()
        return True
