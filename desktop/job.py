"""One request on its own thread: a task run by the engine, or hold-to-talk recording and transcription."""

import asyncio
import subprocess
import threading

from engine import SPEECH, Config, Desktop, input_devices, keys, worker_path
from PySide6.QtCore import QThread, Signal

from freefall.audio.stt import make_stt
from freefall.providers._http import aclose_all
from freefall.redact import error_text


class Job(QThread):
    event = Signal(str, object)

    def __init__(self, req, speech=None):
        super().__init__()
        self.engine = Desktop(req, self.event.emit)
        self.speech = speech
        self.release = threading.Event()
        self.cancelled = threading.Event()
        self.result = "Stopped"
        self.loop = None

    def run(self):
        try:
            asyncio.run(self.work())
        except asyncio.CancelledError:
            return  # Stop cancelled the task: the result stays "Stopped"
        except Exception as exc:
            self.result = "Failed"
            self.event.emit("error", {"message": error_text(exc)})

    async def work(self):
        self.task = asyncio.current_task()
        self.loop = asyncio.get_running_loop()
        if self.cancelled.is_set():
            return
        if self.speech:
            await self.record()
        else:
            self.result = await self.engine.run()

    async def record(self):
        import sounddevice as sd

        from freefall.audio.sources import resample

        # Laptop arrays and Bluetooth devices often reject 24 kHz capture.
        req = self.engine.req
        options = {}
        if req.microphone and req.microphone != "System default":
            if req.microphone not in (devices := input_devices(sd)):
                raise ValueError("Microphone disconnected. Choose a microphone in Voice.")
            options["device"] = devices[req.microphone]
        rate = int(sd.query_devices(kind="input", **options)["default_samplerate"])
        limit = rate * 2 * 60
        pcm = bytearray()

        def record(data, frames, time, flags):
            if not self.release.is_set() and len(pcm) < limit:
                pcm.extend(data)

        with sd.RawInputStream(
            **options, samplerate=rate, channels=1, dtype="int16", blocksize=rate // 20, callback=record
        ):
            while not self.release.is_set() and len(pcm) < limit:
                await asyncio.sleep(0.04)
        if len(pcm) < rate // 5:
            raise ValueError("Hold the mic button while you speak.")
        if len(pcm) >= limit:
            raise ValueError("Recording limit reached. Try a shorter request.")
        self.event.emit("status", "Transcribing")
        if self.speech == "Windows offline":
            p = await asyncio.create_subprocess_exec(
                str(worker_path().with_name("KitewakeSpeech.exe")),
                req.language,
                stdin=-1,
                stdout=-1,
                stderr=-1,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                output, error = await asyncio.wait_for(p.communicate(resample(bytes(pcm), rate, 16000)), 30)
            finally:
                if p.returncode is None:
                    p.kill()
                    await p.wait()
            if p.returncode:
                raise ValueError(error.decode(errors="replace"))
            text = output.decode("utf8")
        else:
            text = await self.transcribe(resample(bytes(pcm), rate, 24000))
        if not text.strip():
            raise ValueError("No speech detected.")
        self.result = "Ready"
        self.event.emit("transcript", text.strip())

    async def transcribe(self, pcm):
        if self.speech not in SPEECH:
            raise ValueError("Choose a speech provider in Settings.")
        with keys(self.speech):
            try:
                return await make_stt(self.speech, Config(stt_language=self.engine.req.language)).transcribe(
                    bytes(pcm), 24000
                )
            finally:
                await aclose_all()

    def post(self, fn, *args):
        if self.loop and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(fn, *args)
            except RuntimeError:
                pass  # loop closed between the check and delivery

    def stop(self):
        if not self.cancelled.is_set():
            self.cancelled.set()
            if self.loop:
                self.post(self.task.cancel)
