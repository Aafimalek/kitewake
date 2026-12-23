"""Preferences read back with their default's type and survive a Settings save and a panel reload."""

import sys

import pytest
from conftest import VOICES
from engine import LIVE, SPEECH
from prefs import PREFS
from settings.form import ShortcutField
from shortcuts import Shortcut
from PySide6.QtWidgets import QApplication

# What a user changes, by the label Settings shows, to a value other than the default.
CHANGES = {
    "model": ("Planner", "ollama:test"),
    "chatgpt_speed": ("ChatGPT speed", "Fastest"),
    "decision": ("Safety decisions", "openai:gpt-6-luna"),
    "speech": ("Hold to talk", SPEECH[2]),
    "live": ("Live voice", LIVE[1]),
    "microphone": ("Microphone", "Headset (MME)"),
    "language": ("Language", "fr"),
    "theme": ("Appearance", "Dark"),
    "hotkey": ("Enable global push to talk", True),
    "binding": ("Push to talk (hold)", "Alt + Space"),
    "open_binding": ("Open Kitewake", "Ctrl + Alt + K"),
    "stop_binding": ("Also stop with", "Ctrl + Alt + F12"),
    "draw": ("Show Guide annotations and answer cards", False),
    "buddy": ("Show the companion at action targets", False),
    "drive": ("Allow Drive", True),
    "task_access": ("Task access", "Open commands only"),
    "speak": ("Read planner replies aloud with Windows", True),
    "voice": ("Reply voice", VOICES[1]),
    "voice_rate": ("Reply speed", "Fast"),
    "autorun": ("Submit dictation as soon as I release the shortcut", True),
    "updates": ("Check GitHub for a newer Kitewake once a day", False),
    "speed": ("Speed", "Careful"),
    "confirmations": ("Ask before sending, deleting, paying or entering a password", False),
    "pointer": ("Pointer tolerance", "Assistive"),
    "countdown": ("Confirmation waits", 10),  # an item's data: the label reads "10 s"
    "follow": ("Follow my cursor when idle", False),
    "companion_speed": ("Companion speed", "Fast"),
    "ink_seen": ("Let the model see its drawings", True),
    "self_seen": ("Let the model see Kitewake", True),
    "recall": ("Remember my recent tasks and stated preferences", False),
}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


def field(dialog, label):
    """The control a screen reader calls this: its own accessible name, else the label in front of it."""
    from PySide6.QtWidgets import QCheckBox, QFormLayout

    for box in dialog.findChildren(QCheckBox):
        if box.text() == label:
            return box
    for form in dialog.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            title = form.itemAt(row, QFormLayout.LabelRole)
            widget = title and form.itemAt(row, QFormLayout.FieldRole).widget()
            if widget and (widget.accessibleName() or title.widget().text()) == label:
                return widget
    raise LookupError(label)


def test_stored_text_reads_as_the_default_type(tmp_path):
    from prefs import Prefs
    from PySide6.QtCore import QSettings

    # The registry and INI files hold text, so "false" must not read as a true string.
    path = tmp_path / "prefs.ini"
    path.write_text("[General]\ndraw=false\nhotkey=true\nmodel=ollama:test\n", encoding="utf8")
    prefs = Prefs(QSettings(str(path), QSettings.IniFormat))
    assert [prefs[key] for key in ("draw", "hotkey", "model", "speak")] == [False, True, "ollama:test", False]
    with pytest.raises(KeyError):
        prefs["hotkeys"] = True


def test_every_pref_survives_settings_and_load(app, monkeypatch, tmp_path):
    import sounddevice
    from main import Panel
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QLineEdit
    from widgets import theme

    assert CHANGES.keys() == PREFS.keys()
    assert all(value != PREFS[key] for key, (_, value) in CHANGES.items())
    monkeypatch.setattr(
        sounddevice, "query_devices", lambda: [{"name": "Headset", "hostapi": 0, "max_input_channels": 1}]
    )
    monkeypatch.setattr(sounddevice, "query_hostapis", lambda index: {"name": "MME"})
    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"

    def change_and_save():
        dialog = app.activeModalWidget()
        for label, value in CHANGES.values():
            widget = field(dialog, label)
            if isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QLineEdit):
                widget.setText(value)
            elif isinstance(widget, ShortcutField):
                widget.set(Shortcut.parse(value))
            elif widget.findData(value) >= 0:
                widget.setCurrentIndex(widget.findData(value))
            else:
                widget.setCurrentText(value)
                assert widget.currentText() == value, label
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()

    QTimer.singleShot(0, change_and_save)
    try:
        panel.configure()
        assert {key: panel.prefs[key] for key in PREFS} == {key: value for key, (_, value) in CHANGES.items()}
        assert app.property("theme") == "Dark"
        assert panel.voice.text() == "Hold the mic  ·  " + SPEECH[2]  # tests never take a global shortcut
    finally:
        theme("Light")
        panel.deleteLater()
