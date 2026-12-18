"""Smoke tests for the Windows adapters without cloud keys or a microphone."""

import asyncio
import os
import uuid

import pytest
from engine import SPEECH, Request, credential, worker_path


@pytest.mark.real_credentials
@pytest.mark.skipif(os.getenv("FREEFALL_DESKTOP_FIXTURE") != "1", reason="writes a temporary Windows credential")
def test_credential_round_trip():
    vendor = "test-" + uuid.uuid4().hex
    assert not credential(vendor)
    try:
        credential(vendor, "test-value")
        assert credential(vendor) == "test-value"
    finally:
        credential(vendor, "")
    assert not credential(vendor)


def test_dictation_uses_default_device_rate(monkeypatch):
    import sounddevice
    from job import Job

    job = Job(Request("test"), SPEECH[1])

    class Microphone:
        def __init__(self, samplerate, channels, dtype, blocksize, callback):
            assert samplerate == 48000 and channels == 1 and dtype == "int16"
            self.callback = callback

        def __enter__(self):
            self.callback(bytes(48000), 24000, 0, None)
            job.release.set()

        def __exit__(self, *args):
            return False

    class Stub:
        async def transcribe(self, pcm, rate):
            assert rate == 24000 and len(pcm) == 24000
            return "Open Calculator"

    monkeypatch.setattr(sounddevice, "query_devices", lambda kind: {"default_samplerate": 48000})
    monkeypatch.setattr(sounddevice, "RawInputStream", Microphone)
    monkeypatch.setattr("job.make_stt", lambda *args: Stub())
    events = []
    job.event.connect(lambda *args: events.append(args))
    asyncio.run(job.record())
    assert events[-1] == ("transcript", "Open Calculator")


@pytest.mark.skipif(not worker_path().exists(), reason="build the worker before testing the UI")
def test_panel_completes_demo_and_recovers():
    from main import Panel
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    panel = Panel(testing=True)
    assert not panel.group.buttons()[-1].isEnabled()
    panel.run.click()
    assert not panel.run.isEnabled()
    loop = QEventLoop()
    panel.job.finished.connect(loop.quit)
    QTimer.singleShot(20000, loop.quit)
    loop.exec()
    if panel.job:
        panel.cancel()
        panel.job.wait(25000)
        pytest.fail("demo did not finish")
    assert panel.history[0].result == "Done"
    assert panel.run.isEnabled()
    assert "click 640" in panel.log.toPlainText()
    panel.deleteLater()


@pytest.mark.skipif(os.getenv("FREEFALL_SPEECH_FIXTURE") != "1", reason="requires desktop English speech pack")
def test_windows_dictation_from_memory():
    """Synthesize sample audio into RAM only, with no mic, speaker or network."""
    import subprocess

    from win32com.client import Dispatch

    voice = Dispatch("SAPI.SpVoice")
    stream = Dispatch("SAPI.SpMemoryStream")
    fmt = Dispatch("SAPI.SpAudioFormat")
    fmt.Type = 18  # SAFT16kHz16BitMono
    stream.Format = fmt
    voice.AllowAudioOutputFormatChangesOnNextSet = False
    voice.AudioOutputStream = stream
    voice.Speak("Please open the calculator.", 16)
    audio = bytes(stream.GetData())
    assert stream.Format.Type == 18
    result = subprocess.run(
        [str(worker_path().with_name("KitewakeSpeech.exe")), "en"],
        input=bytes(16000) + audio + bytes(48000),
        capture_output=True,
        timeout=25,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 0
    assert b"calculator" in result.stdout.lower()
