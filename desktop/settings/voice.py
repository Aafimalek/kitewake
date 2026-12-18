"""Dictation, Live voice, the microphone, the spoken language and reading replies aloud."""

import os
import re

import voices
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
        installed = [voices.DEFAULT, *voices.names()]
        if (voice := prefs["voice"]) and voice not in installed:
            installed.append(voice)  # a voice Windows no longer has stays selected
        self.voice = PrefCombo(prefs, "voice", installed)
        self.voice.setMinimumContentsLength(18)
        self.voice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.form.addRow("Reply voice", self.voice)
        self.rate = PrefCombo(prefs, "voice_rate", list(voices.RATES))
        self.form.addRow("Reply speed", self.rate)
        self.form.addRow(button("Play a test reply", self.play, "normal"))
        self.played = note("")
        self.form.addRow(self.played)
        self.form.addRow(PrefCheck(prefs, "autorun", "Submit dictation as soon as I release the shortcut"))
        self.form.addRow(
            note(
                "Windows offline uses an installed speech language. Cloud dictation sends audio to the chosen service. Local Whisper uses port 8178. Live voice detects language automatically. A cloud service that fails falls back to Windows offline. Replies are read by Windows on this PC, and nothing is sent to read them."
            )
        )
        self.form.addRow(
            button("Microphone privacy settings", lambda: os.startfile("ms-settings:privacy-microphone"), "normal")
        )

    def play(self):
        """Read one sample line in the voice and speed chosen here, saved or not. No microphone, no network."""
        try:
            # Kept on the tab: a voice that goes out of scope stops mid-line.
            self.player = voices.speaker(self.voice.currentText(), self.rate.currentText())
            self.player.Speak(voices.SAMPLE, 19)  # asynchronous literal text, replacing any line still playing
            self.played.setText("")
        except Exception:
            self.played.setText("Windows speech playback unavailable.")

    def validate(self):
        if not re.fullmatch("[a-zA-Z]{2}|", self.language.text().strip()):
            return "Enter a two-letter language code, or leave it blank."
        return None

    def save(self):
        self.prefs["language"] = self.language.text().strip().lower()
        return super().save()
