"""What every Settings tab is made of: a page with a heading, and fields bound to one preference each."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from shortcuts import ESC, KEYS, Shortcut, conflict
from widgets import button, note

MODS = {"Ctrl": Qt.ControlModifier, "Alt": Qt.AltModifier, "Shift": Qt.ShiftModifier, "Win": Qt.MetaModifier}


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
        # Only a changed one: a default stored with it reads as the user's choice for ever, also when it gets a new one.
        if self.isChecked() != self.prefs[self.key]:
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
        for field in [*self.findChildren(PrefCombo), *self.findChildren(PrefCheck), *self.findChildren(ShortcutField)]:
            field.save()
        return True


class ShortcutField(QWidget):
    """One global shortcut: Change, then press the keys. Esc cancels. A refused shortcut says why.

    others() gives Kitewake's other shortcuts, which this one must not repeat."""

    def __init__(self, prefs, key, clearable=False):
        super().__init__()
        self.prefs, self.key = prefs, key
        self.shortcut = Shortcut.parse(prefs[key])
        self.others = list
        self.recording = False
        self.cap = QLabel()
        self.cap.setObjectName("heading")
        self.change = button("Change", self.toggle, "normal")
        self.remove = button("Remove", lambda: self.set(None))
        self.remove.setVisible(clearable)
        self.clearable = clearable
        self.message = note("")
        self.message.hide()
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        for w in (self.cap, self.change, self.remove):
            row.addWidget(w)
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.message)
        self.show_value()

    def show_value(self):
        self.cap.setText("Press keys" if self.recording else self.shortcut.text if self.shortcut else "None")
        self.change.setText("Cancel" if self.recording else "Change")
        self.remove.setVisible(self.clearable and self.shortcut is not None and not self.recording)

    def say(self, text):
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def toggle(self):
        self.recording = not self.recording
        if self.recording:
            self.say("")
            self.grabKeyboard()
        else:
            self.releaseKeyboard()
        self.show_value()

    def set(self, shortcut):
        self.shortcut = shortcut
        found = shortcut and conflict(shortcut, self.others())
        self.say(found.message if found else "")
        self.show_value()

    def keyPressEvent(self, event):
        if not self.recording:
            return super().keyPressEvent(event)
        if event.key() in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr):
            return None  # wait for the key that goes with them
        held = event.modifiers()
        mods = {name for name, flag in MODS.items() if held & flag}
        self.toggle()
        if event.nativeVirtualKey() == ESC and not mods:
            return None
        if event.nativeVirtualKey() not in KEYS:
            return self.say("That key cannot be part of a shortcut.")
        shortcut = Shortcut(frozenset(mods), event.nativeVirtualKey())
        found = conflict(shortcut, self.others())
        if found and found.blocking:
            return self.say(found.message)
        return self.set(shortcut)

    def save(self):
        self.prefs[self.key] = self.shortcut.text if self.shortcut else ""
