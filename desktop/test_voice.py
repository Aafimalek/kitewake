"""Dictation when the microphone or the speech service lets you down, and the voice that reads replies aloud.

No test here opens a microphone or plays a sound: every stream is a fake and conftest.py stands in for SAPI.
"""

import asyncio
import sys
import time
from types import SimpleNamespace

import job as job_module
import pytest
import voices
from conftest import VOICES
from engine import SPEECH, Request
from PySide6.QtWidgets import QApplication

CLOUD = SPEECH[3]
OFFLINE = SPEECH[0]
HEADSET = "Headset (MME)"
RATE = 48000
SILENCE = bytes(RATE)  # half a second of zero frames at 48 kHz
SPEECH_SOUND = b"\x01\x02" * (RATE // 2)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def panel(app, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    yield panel
    panel.deleteLater()


class Clock:
    """A clock the recording loop winds forward by `step` seconds each time it looks."""

    def __init__(self, step):
        self.now, self.step = 100.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def recorder(monkeypatch, blocks, devices=(), release=True, mic="", clock=None, speech=CLOUD):
    """A Job recording from a stream that delivers `blocks` and then, unless the test is about silence, releases
    the button. Returns the job and what the stream was opened with, so a test can see which device it asked for."""
    import sounddevice

    job = job_module.Job(Request("Speech", microphone=mic), speech, clock or time.monotonic)
    opened = {}

    class Stream:
        def __init__(self, samplerate, channels, dtype, blocksize, callback, device=None):
            opened.update(samplerate=samplerate, device=device)
            self.callback = callback

        def __enter__(self):
            for block in blocks:
                self.callback(block, len(block) // 2, 0, None)
            if release:
                job.release.set()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(sounddevice, "query_devices", lambda kind=None, device=None: {"default_samplerate": RATE})
    monkeypatch.setattr(sounddevice, "RawInputStream", Stream)
    monkeypatch.setattr(job_module, "input_devices", lambda sd: dict(devices))
    return job, opened


def transcribers(monkeypatch, tmp_path, cloud=None, offline=None, installed=True):
    """Both speech paths, stubbed. cloud and offline are the text to return, or the failure to raise."""

    def answer(value):
        if isinstance(value, Exception):
            raise value
        return value

    class Service:
        async def transcribe(self, pcm, rate):
            return answer(cloud)

    async def windows_offline(self, pcm, rate):
        return answer(offline)

    helper = tmp_path / "KitewakeSpeech.exe"
    if installed:
        helper.write_bytes(b"")
    monkeypatch.setattr(job_module, "make_stt", lambda *args: Service())
    monkeypatch.setattr(job_module.Job, "offline", windows_offline)
    monkeypatch.setattr(job_module, "speech_path", lambda: helper)


def record(job):
    """Record once and return every event the job sent, in order."""
    events = []
    job.event.connect(lambda kind, data: events.append((kind, data)))
    asyncio.run(job.record())
    return events


def test_an_unplugged_microphone_records_on_the_system_default(monkeypatch, tmp_path):
    job, opened = recorder(monkeypatch, [SILENCE], devices={"Webcam (MME)": 3}, mic=HEADSET)
    transcribers(monkeypatch, tmp_path, cloud="open calculator")
    events = record(job)
    assert opened["device"] is None  # Windows picks one, instead of the recording being refused
    assert events[-2:] == [
        ("transcript", "open calculator"),
        ("notice", "Headset (MME) is not connected. Using the system default microphone."),
    ]


def test_the_microphone_note_outlives_the_transcript(app, panel, monkeypatch, tmp_path):
    job, _ = recorder(monkeypatch, [SILENCE], mic=HEADSET)
    transcribers(monkeypatch, tmp_path, cloud="open calculator")
    panel.job = job
    for kind, data in record(job):
        panel.event_received(kind, data)
    panel.job = None
    assert "Review your transcript" in panel.log.toPlainText()
    assert "Headset (MME) is not connected" in panel.log.toPlainText()


def test_a_connected_microphone_is_the_one_opened(monkeypatch, tmp_path):
    job, opened = recorder(monkeypatch, [SILENCE], devices={HEADSET: 7}, mic=HEADSET)
    transcribers(monkeypatch, tmp_path, cloud="open calculator")
    events = record(job)
    assert opened["device"] == 7
    assert [kind for kind, _ in events].count("notice") == 0


def test_a_speech_service_that_fails_falls_back_to_windows_offline(monkeypatch, tmp_path):
    job, _ = recorder(monkeypatch, [SILENCE])
    transcribers(monkeypatch, tmp_path, cloud=OSError("connection reset"), offline="open calculator")
    events = record(job)
    assert events[-2:] == [
        ("transcript", "open calculator"),
        ("notice", f"{CLOUD} could not transcribe this. {OFFLINE} did."),
    ]


def test_the_chosen_services_problem_stands_when_windows_offline_cannot_help(monkeypatch, tmp_path):
    job, _ = recorder(monkeypatch, [SILENCE])
    transcribers(monkeypatch, tmp_path, cloud=ValueError("no API key"), offline=ValueError("no speech language"))
    with pytest.raises(ValueError, match="no API key"):
        record(job)


def test_nothing_falls_back_when_windows_offline_is_not_installed(monkeypatch, tmp_path):
    job, _ = recorder(monkeypatch, [SILENCE])
    transcribers(monkeypatch, tmp_path, cloud=ValueError("no API key"), offline="open calculator", installed=False)
    with pytest.raises(ValueError, match="no API key"):
        record(job)


def test_no_audio_warns_and_then_stops_the_recording(monkeypatch, tmp_path):
    """Zero frames are no audio. Holding the button through them is not worth waiting out."""
    assert job_module.SILENT_WARNING < job_module.SILENT_STOP
    job, _ = recorder(monkeypatch, [SILENCE], devices={HEADSET: 7}, release=False, mic=HEADSET, clock=Clock(step=1.0))
    transcribers(monkeypatch, tmp_path, cloud="never reached")
    events = []
    job.event.connect(lambda kind, data: events.append((kind, data)))
    with pytest.raises(ValueError, match="Microphone stopped: no sound."):
        asyncio.run(job.record())  # the button is never released: the watch ends the recording
    assert events == [("notice", f"No audio from {HEADSET}. Check the microphone or its privacy switch.")]


def test_a_microphone_that_goes_quiet_keeps_what_it_heard(monkeypatch, tmp_path):
    job, _ = recorder(monkeypatch, [SPEECH_SOUND], release=False, clock=Clock(step=1.0))
    transcribers(monkeypatch, tmp_path, cloud="open calculator")
    events = record(job)
    assert ("notice", "No audio from System default. Check the microphone or its privacy switch.") in events
    assert events[-1] == ("transcript", "open calculator")


def test_settings_lists_the_installed_voices_and_plays_a_test_reply(app, panel, sapi):
    from settings.voice import Voice

    tab = Voice(panel.prefs, panel.library)
    assert [tab.voice.itemText(i) for i in range(tab.voice.count())] == [voices.DEFAULT, *VOICES]
    assert [tab.rate.itemText(i) for i in range(tab.rate.count())] == list(voices.RATES)
    tab.voice.setCurrentText(VOICES[1])
    tab.rate.setCurrentText("Slow")
    tab.play()  # before Save, so a voice can be heard before it is kept
    assert (sapi[-1].name, sapi[-1].rate) == (VOICES[1], "Slow")
    assert sapi[-1].lines == [(voices.SAMPLE, 19)]
    assert tab.played.text() == ""


def test_a_voice_windows_no_longer_has_stays_selected(app, panel):
    from settings.voice import Voice

    panel.prefs["voice"] = "Microsoft Hazel Desktop"
    assert Voice(panel.prefs, panel.library).voice.currentText() == "Microsoft Hazel Desktop"


def test_replies_are_read_in_the_chosen_voice_and_speed(app, panel, sapi):
    panel.prefs["speak"] = True
    panel.prefs["voice"] = VOICES[0]
    panel.prefs["voice_rate"] = "Fast"
    panel.job = SimpleNamespace(engine=SimpleNamespace(req=SimpleNamespace(live="")))
    panel.speak("All done.")
    assert (sapi[-1].name, sapi[-1].rate) == (VOICES[0], "Fast")
    assert sapi[-1].lines == [("All done.", 17)]
    panel.prefs["voice"] = VOICES[1]
    panel.load()  # Settings closed on another voice
    panel.job = SimpleNamespace(engine=SimpleNamespace(req=SimpleNamespace(live="")))
    panel.speak("All done again.")
    panel.job = None
    assert sapi[-1].name == VOICES[1]


def test_replies_stay_silent_until_you_ask_for_them(app, panel, sapi):
    panel.job = SimpleNamespace(engine=SimpleNamespace(req=SimpleNamespace(live="")))
    panel.speak("All done.")
    panel.job = None
    assert sapi == []
