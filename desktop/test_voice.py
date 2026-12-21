"""Dictation when the microphone or the speech service lets you down, and the voice that reads replies aloud.

No test here opens a microphone or plays a sound: every stream is a fake and conftest.py stands in for SAPI.
"""

import asyncio
import sys
import threading
import time
from types import SimpleNamespace

import job as job_module
import pytest
import voices
from conftest import VOICES
from engine import SPEECH, Request
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QProgressBar
from test_first_model import wait_until
from test_onboarding import click, words
from test_prefs import field

from freefall.audio import local_speech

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
    # Delete it now: every panel left alive slows each later theme change, until one never finishes.
    app.sendPostedEvents(None, QEvent.DeferredDelete)


class Clock:
    """A clock the recording loop winds forward by `step` seconds each time it looks."""

    def __init__(self, step):
        self.now, self.step = 100.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def recorder(monkeypatch, blocks, devices=(), release=True, mic="", clock=None, speech=CLOUD, language=""):
    """A Job recording from a stream that delivers `blocks` and then, unless the test is about silence, releases
    the button. Returns the job and what the stream was opened with, so a test can see which device it asked for."""
    import sounddevice

    job = job_module.Job(Request("Speech", microphone=mic, language=language), speech, clock or time.monotonic)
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


def test_push_to_talk_prepares_only_my_selected_local_model_before_recording(panel, monkeypatch):
    prepared = []
    monkeypatch.setattr(local_speech, "preload", prepared.append)
    monkeypatch.setattr(panel, "register_shortcuts", lambda: None)
    panel.prefs["buddy"] = False
    panel.prefs["model"] = "ollama:test"
    panel.prefs["speech"] = "whisper:small"
    panel.prefs["hotkey"] = True
    panel.load()  # The packaged self-test must not load a real model.
    panel.testing = False
    panel.prefs["hotkey"] = False
    panel.load()
    panel.prefs["hotkey"] = True
    panel.load()
    panel.prefs["speech"] = CLOUD
    panel.load()
    panel.prefs["speech"] = OFFLINE
    panel.load()
    assert prepared == ["whisper:small"]
    assert panel.job is None


def test_only_the_selected_local_model_starts_loading_while_i_speak(monkeypatch, tmp_path):
    transcribers(monkeypatch, tmp_path, "hello", "hello")
    started = []
    monkeypatch.setattr(local_speech, "preload", lambda spec: started.append((spec, job.release.is_set())))
    for spec in (CLOUD, OFFLINE, "parakeet:v3"):
        job, _ = recorder(monkeypatch, [SPEECH_SOUND], speech=spec)
        record(job)
    assert started == [("parakeet:v3", False)]


@pytest.mark.parametrize("spec", local_speech.MODELS)
def test_a_local_model_hears_the_original_audio_without_a_service(monkeypatch, spec):
    import onboarding

    job, _ = recorder(monkeypatch, [SPEECH_SOUND], speech=spec, language="fr")

    def recognize(model, pcm, rate=None, language=""):
        if pcm is None:
            return ""  # loading the model, before the timed transcription
        assert (model, pcm, rate, language) == (spec, SPEECH_SOUND, RATE, "fr")
        return "ouvrir le calendrier"

    monkeypatch.setattr(local_speech, "_run", recognize)
    monkeypatch.setattr(local_speech, "preload", lambda spec: None)
    assert ("transcript", "ouvrir le calendrier") in record(job)
    assert onboarding.recipient(spec) is None


def test_a_missing_local_model_falls_back_to_windows_on_this_pc(monkeypatch, tmp_path):
    job, _ = recorder(monkeypatch, [SPEECH_SOUND], speech="whisper:small")
    calls = []

    def missing(model, *args):
        calls.append(model)
        raise local_speech.LocalSpeechError("Missing model")

    async def offline(pcm, rate):
        calls.append(OFFLINE)
        return "open calculator"

    monkeypatch.setattr(local_speech, "_run", missing)
    monkeypatch.setattr(local_speech, "preload", lambda spec: None)
    monkeypatch.setattr(job_module, "speech_path", lambda: tmp_path)
    monkeypatch.setattr(job, "offline", offline)
    assert record(job)[-2:] == [
        ("transcript", "open calculator"),
        ("notice", "whisper:small could not transcribe this. Windows offline did."),
    ]
    assert calls == ["whisper:small", OFFLINE]


def test_a_downloaded_model_is_the_default_even_in_demo_but_a_saved_choice_wins(monkeypatch, app):
    from main import Panel

    monkeypatch.setattr(local_speech, "downloaded", lambda: "whisper:turbo")
    panel = Panel(testing=True)
    try:
        assert panel.prefs["speech"] == "whisper:turbo"
        assert "whisper:turbo" in panel.voice.text()
        panel.prefs["speech"] = OFFLINE
        panel.load()
        assert OFFLINE in panel.voice.text()
        panel.prefs["speech"] = CLOUD
        panel.load()
        assert CLOUD not in panel.voice.text()
    finally:
        panel.deleteLater()


@pytest.fixture
def models(monkeypatch):
    installed = set()
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)
    monkeypatch.setattr(local_speech, "installed", installed.__contains__)
    return installed


def test_first_run_downloads_parakeet_with_progress_before_using_it(app, models, panel, monkeypatch):
    import onboarding

    finish = threading.Event()

    def install(spec, progress):
        progress(0.42)
        assert finish.wait(5)
        models.add(spec)

    monkeypatch.setattr(local_speech, "install", install)
    monkeypatch.setattr(onboarding, "microphone_allowed", lambda: True)
    panel.onboard()
    w = panel.wizard
    try:
        click(w, "Continue")
        click(w, "I understand")
        assert "parakeet:v3" in words(w) and "Hugging Face" in words(w)
        click(w, "Download")
        bar = w.findChild(QProgressBar)
        wait_until(app, lambda: bar.isVisibleTo(w) and bar.value() == 42)
        assert panel.prefs["speech"] == OFFLINE
        finish.set()
        wait_until(app, lambda: "Ready" in words(w))
        assert field(w, "Hold to talk").currentText() == "parakeet:v3"
        click(w, "Continue")
        assert "parakeet:v3" in panel.voice.text()
        assert "Practice, optional" in words(w)
    finally:
        finish.set()
        w.close()


def test_voice_can_retry_a_failed_download_and_save_the_chosen_model(app, models, panel, monkeypatch):
    from settings.voice import Voice

    def install(spec, progress):
        raise local_speech.LocalSpeechError("Download failed. Try again.")

    monkeypatch.setattr(local_speech, "install", install)
    tab = Voice(panel.prefs, panel.library)
    tab.setParent(panel)
    combo = field(tab, "Hold to talk")
    assert set(local_speech.MODELS) <= {combo.itemText(i) for i in range(combo.count())}
    combo.setCurrentText("whisper:small")
    click(tab, "Download")
    wait_until(app, lambda: "Download failed" in words(tab))
    assert tab.validate() and panel.prefs["speech"] == OFFLINE
    monkeypatch.setattr(local_speech, "install", lambda spec, progress: models.add(spec))
    click(tab, "Download")
    wait_until(app, lambda: "Ready" in words(tab))
    assert not tab.validate() and tab.save()
    assert panel.prefs["speech"] == "whisper:small"


def dictate(panel, monkeypatch, spec, seconds, language=""):
    """One local dictation whose recognizer takes `seconds`, shown on the panel. Returns the activity log."""
    job, _ = recorder(monkeypatch, [SPEECH_SOUND], speech=spec, clock=Clock(step=seconds), language=language)
    monkeypatch.setattr(local_speech, "_run", lambda *args: "open youtube dot com")
    monkeypatch.setattr(local_speech, "preload", lambda spec: None)
    panel.job = job
    for kind, data in record(job):
        panel.event_received(kind, data)
    panel.job = None
    return panel.log.toPlainText()


@pytest.mark.parametrize(("parakeet", "action"), [(True, "Choose"), (False, "Download")])
def test_a_slow_whisper_dictation_says_how_long_it_took_and_points_to_parakeet_once(
    app, models, panel, monkeypatch, parakeet, action
):
    monkeypatch.setattr(job_module.Job, "suggested_parakeet", False)
    if parakeet:
        models.add("parakeet:v3")
    advice = f"Parakeet v3 usually transcribes several times faster on this PC. {action} it in Settings > Voice."
    first = dictate(panel, monkeypatch, "whisper:small", 3.7)
    assert "Transcribed in 3.7 s" in first and advice in first
    second = dictate(panel, monkeypatch, "whisper:small", 4.4)
    assert "Transcribed in 4.4 s" in second and "Parakeet" not in second
    assert panel.prefs["speech"] == OFFLINE  # advice only: the setting stays the user's


@pytest.mark.parametrize(("spec", "seconds"), [("whisper:small", 1.2), ("parakeet:v3", 3.7)])
def test_a_fast_or_parakeet_dictation_says_how_long_it_took_without_advice(
    app, models, panel, monkeypatch, spec, seconds
):
    monkeypatch.setattr(job_module.Job, "suggested_parakeet", False)
    shown = dictate(panel, monkeypatch, spec, seconds)
    assert f"Transcribed in {seconds} s" in shown and "faster" not in shown


def test_the_time_a_dictation_reports_leaves_out_loading_the_model(app, models, panel, monkeypatch):
    clock, loaded = Clock(step=0), []

    def run(spec, pcm, *rest):
        if not loaded:  # the first use loads the model, which takes seconds and is no part of transcribing
            loaded.append(spec)
            clock.now += 10.0
        if pcm is None:
            return ""
        clock.now += 0.5
        return "open youtube dot com"

    job, _ = recorder(monkeypatch, [SPEECH_SOUND], speech="parakeet:v3", clock=clock)
    monkeypatch.setattr(local_speech, "_run", run)
    monkeypatch.setattr(local_speech, "preload", lambda spec: None)
    panel.job = job
    for kind, data in record(job):
        panel.event_received(kind, data)
    panel.job = None
    assert "Transcribed in 0.5 s" in panel.log.toPlainText()


def test_a_slow_whisper_dictation_in_a_language_parakeet_lacks_gets_no_advice(app, models, panel, monkeypatch):
    monkeypatch.setattr(job_module.Job, "suggested_parakeet", False)
    models.add("parakeet:v3")
    shown = dictate(panel, monkeypatch, "whisper:small", 3.7, language="ja")
    assert "Transcribed in 3.7 s" in shown and "Parakeet" not in shown
    assert "Parakeet" in dictate(panel, monkeypatch, "whisper:small", 3.7, language="de")


def test_voice_settings_name_parakeet_as_the_faster_model(app, models, panel):
    from settings.voice import Voice

    tab = Voice(panel.prefs, panel.library)
    tab.setParent(panel)
    field(tab, "Hold to talk").setCurrentText("whisper:small")
    assert "Whisper models are slower on short requests" in words(tab)
    assert "Parakeet v3 is the fastest accurate choice" in words(tab)


def test_cancelling_during_the_last_file_check_keeps_the_current_recognizer(app, models, panel, monkeypatch):
    from settings.voice import Voice

    finish = threading.Event()

    def install(spec, progress):
        progress(1)
        assert finish.wait(10)
        models.add(spec)

    monkeypatch.setattr(local_speech, "install", install)
    tab = Voice(panel.prefs, panel.library)
    tab.setParent(panel)
    combo = field(tab, "Hold to talk")
    click(tab, "Download")
    try:
        wait_until(app, lambda: tab.findChild(QProgressBar).value() == 100)
        click(tab, "Cancel download")
    finally:
        finish.set()
    wait_until(app, combo.isEnabled)
    assert combo.currentText() == OFFLINE
    assert "Download cancelled" in words(tab)


def test_leaving_voice_stops_a_download_before_the_next_chunk(app, models, panel, monkeypatch):
    import onboarding

    resume = threading.Event()
    stopped = threading.Event()

    def install(spec, progress):
        progress(0.25)
        assert resume.wait(10)
        try:
            progress(0.5)
        except local_speech.LocalSpeechError:
            stopped.set()
            raise

    monkeypatch.setattr(local_speech, "install", install)
    monkeypatch.setattr(onboarding, "microphone_allowed", lambda: True)
    panel.onboard()
    w = panel.wizard
    try:
        click(w, "Continue")
        click(w, "I understand")
        click(w, "Download")
        wait_until(app, lambda: w.findChild(QProgressBar).value() == 25)
        click(w, "Back")
        resume.set()
        assert stopped.wait(2)
        assert panel.prefs["speech"] == OFFLINE
    finally:
        resume.set()
        w.close()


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
