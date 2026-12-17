"""Dictation, Live voice, the microphone, the spoken language and reading replies aloud."""

import os
import re

from engine import LIVE, SPEECH, input_devices
from PySide6.QtWidgets import QComboBox, QLineEdit
from settings.form import PrefCheck, PrefCombo, Tab
from widgets import button, note


class Voice(Tab):
    title = "Voice"

    def __init__(self, prefs, library):
        super().__init__("Speech and playback")
        self.prefs = prefs
        self.form.addRow("Hold to talk", PrefCombo(prefs, "speech", SPEECH))
        self.form.addRow("Live voice", PrefCombo(prefs, "live", LIVE))
        devices = ["System default"]
        try:
            import sounddevice as sd

            devices.extend(input_devices(sd))
        except Exception:
            pass
        if (saved := prefs["microphone"]) and saved not in devices:
            devices.append(saved)  # a disconnected microphone stays selected
        mic = PrefCombo(prefs, "microphone", devices)
        mic.setMinimumContentsLength(18)
        mic.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.form.addRow("Microphone", mic)
        self.language = QLineEdit(prefs["language"])
        self.language.setPlaceholderText("Auto detect • en, fr, de…")
        self.form.addRow("Language", self.language)
        self.form.addRow(PrefCheck(prefs, "speak", "Read planner replies aloud with Windows"))
        self.form.addRow(PrefCheck(prefs, "autorun", "Submit dictation as soon as I release the shortcut"))
        self.form.addRow(
            note(
                "Windows offline uses an installed speech language. Cloud dictation sends audio to the chosen service. Local Whisper uses port 8178. Live voice detects language automatically."
            )
        )
        self.form.addRow(
            button("Microphone privacy settings", lambda: os.startfile("ms-settings:privacy-microphone"), "normal")
        )

    def validate(self):
        if not re.fullmatch("[a-zA-Z]{2}|", self.language.text().strip()):
            return "Enter a two-letter language code, or leave it blank."
        return None

    def save(self):
        self.prefs["language"] = self.language.text().strip().lower()
        return super().save()
