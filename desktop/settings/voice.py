"""Dictation, Live voice, the microphone, the spoken language and reading replies aloud."""

import os
import re
import threading

import voices
from engine import LIVE, SPEECH, input_devices
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QProgressBar
from settings.form import PrefCheck, PrefCombo, Tab
from widgets import Background, button, note

from freefall.audio import local_speech

SPEED = (
    "Whisper models are slower on short requests because they always process 30 seconds of audio. "
    "Parakeet v3 is the fastest accurate choice for English and 24 other European languages."
)


class Voice(Tab):
    title = "Voice"
    progress = Signal(int)

    def __init__(self, prefs, library):
        super().__init__("Speech and playback")
        self.form.setVerticalSpacing(8)
        self.prefs = prefs
        self.speech = PrefCombo(prefs, "speech", SPEECH)
        self.form.addRow("Hold to talk", self.speech)
        self.description = note("")
        self.download = button("Download", self.install, "normal")
        self.bar = QProgressBar()
        self.bar.hide()
        self.progress.connect(self.bar.setValue)
        self.cancel = None
        row = QHBoxLayout()
        row.addWidget(self.description, 1)
        row.addWidget(self.bar)
        row.addWidget(self.download)
        self.form.addRow(row)
        self.speech.currentTextChanged.connect(self.show_model)
        self.show_model()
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
                "Downloaded models and the Windows fallback keep audio on this PC.\n"
                "Cloud dictation and Live voice send audio to the service you choose."
            )
        )
        self.form.addRow(
            button("Microphone privacy settings", lambda: os.startfile("ms-settings:privacy-microphone"), "normal")
        )

    def show_model(self):
        spec = self.speech.currentText()
        self.download.hide()
        if spec == SPEECH[0]:
            spec = local_speech.DEFAULT
        elif not local_speech.is_local(spec):
            self.description.hide()
            return
        self.description.show()
        if not local_speech.python_supported() or not local_speech.runtime_available():
            self.description.setText("On-device models need Python 3.12 or 3.13 and the local-stt extra.")
            return
        if local_speech.installed(spec):
            text = f"Ready on this PC • {spec}" if spec == self.speech.currentText() else f"Also installed • {spec}"
        else:
            size = sum(size for _, size, _ in local_speech.MODELS[spec].files.values())
            text = f"{spec} • {size / 1_000_000:.0f} MB from Hugging Face"
            self.download.show()
        self.description.setText(f"{text}\n{SPEED}")

    def install(self):
        if self.cancel:
            self.cancel.set()
            self.download.setEnabled(False)
            return
        spec = self.speech.currentText()
        if spec == SPEECH[0]:
            spec = local_speech.DEFAULT
        self.speech.setEnabled(False)
        self.description.hide()
        self.bar.setValue(0)
        self.bar.show()
        self.download.setText("Cancel download")
        self.cancel = cancel = threading.Event()

        def progress(fraction):
            if cancel.is_set():
                raise local_speech.LocalSpeechError("Download cancelled.")
            try:
                self.progress.emit(int(fraction * 100))
            except RuntimeError as exc:  # Closing Settings or going Back deleted this page.
                raise local_speech.LocalSpeechError("Download cancelled.") from exc

        def fetch():
            try:
                local_speech.install(spec, progress)
            except local_speech.LocalSpeechError as exc:
                return str(exc)
            except Exception:
                return "Download failed. Try again."
            return None

        def finished(error):
            self.cancel = None
            self.download.setText("Download")
            self.download.setEnabled(True)
            self.bar.hide()
            self.speech.setEnabled(True)
            self.description.show()
            if cancel.is_set():
                self.description.setText("Download cancelled.")
            elif error:
                self.description.setText(error)
            else:
                self.speech.setCurrentText(spec)
                self.show_model()

        Background(fetch, finished, self)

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
        if self.cancel:
            return "Wait for the download or cancel it."
        spec = self.speech.currentText()
        if local_speech.is_local(spec) and local_speech.problem(spec):
            return f"Download {spec} in Voice or choose another recognizer."
        if not re.fullmatch("[a-zA-Z]{2}|", self.language.text().strip()):
            return "Enter a two-letter language code, or leave it blank."
        return None

    def save(self):
        self.prefs["language"] = self.language.text().strip().lower()
        return super().save()
