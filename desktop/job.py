"""One request on its own thread: a task run by the engine, or hold-to-talk recording and transcription."""

import asyncio
import concurrent.futures
import contextlib
import os
import subprocess
import threading
import time
import weakref

from engine import MIC_FALLBACK, SPEECH, Config, Desktop, input_devices, keys, speech_path
from logs import log
from PySide6.QtCore import QDeadlineTimer, QThread, Signal
from shiboken6 import isValid
from widgets import free_later

from freefall.audio import local_speech
from freefall.audio.sources import resample
from freefall.audio.stt import make_stt
from freefall.providers._http import aclose_all
from freefall.redact import error_text

OFFLINE = SPEECH[0]  # "Windows offline": Windows' own recognizer, which never leaves this PC
# A microphone that delivers only zero frames, or no frames at all, for this long: a warning, then a stop.
SILENT_WARNING = 3.0
SILENT_STOP = 8.0
# A local Whisper model always transcribes 30 s of audio, so a slower dictation than this points to Parakeet.
SLOW_SECONDS = 2.0
FASTER = "Parakeet v3 usually transcribes several times faster on this PC. {} it in Settings > Voice."
# The languages Parakeet v3 transcribes (its model card). A request set to another language gets no advice.
PARAKEET_LANGUAGES = set("bg cs da de el en es et fi fr hr hu it lt lv mt nl pl pt ro ru sk sl sv uk".split())


class Job(QThread):
    event = Signal(str, object)
    deleteLater = free_later
    planner = None
    making_planner = threading.Lock()  # the panel's thread warms it while a job's thread may run a task
    idle_seconds = 90
    suggested_parakeet = False  # once per app session
    made = weakref.WeakSet()  # every job, so shutdown finds the ones that still run
    leaving_ms = 4000  # how long those get to end: Windows kills an app that takes 5 s to leave at sign-out

    @classmethod
    def shutdown(cls):
        """The app ends. Quit has stopped the task by then, but a Windows sign-out or an installer that closes
        Kitewake has not, and Qt crashes the process when it frees a thread that still runs."""
        running = [job for job in cls.made if isValid(job) and job.isRunning()]
        for job in running:
            job.stop()
        deadline = QDeadlineTimer(cls.leaving_ms)
        stuck = [job for job in running if not job.wait(deadline)]
        if cls.planner:
            cls.planner.close()
            cls.planner = None
        if stuck:
            log.error("Left while the %s did not end", stuck[0].kind)
            os._exit(1)  # the worker and Codex end with this process: their input closes

    @classmethod
    def chatgpt_planner(cls):
        """The one planner that ChatGPT tasks and warm-ups share, made on first use."""
        from planner import Planner

        with cls.making_planner:
            if cls.planner is None:
                cls.planner = Planner()
            return cls.planner

    @classmethod
    def warm(cls, model):
        """Start the Store Codex for a ChatGPT planner while the user still speaks or types, so the task does not
        wait for it. Returns at once. Only the local app-server starts: nothing about the screen or task is sent."""
        from freefall.providers import _store

        if _store.store_codex():
            cls.chatgpt_planner().warm(model, cls.idle_seconds)

    def __init__(self, req, speech=None, clock=time.monotonic):
        super().__init__()
        self.made.add(self)
        self.engine = Desktop(req, self.event.emit)
        self.speech = speech
        self.clock = clock
        self.release = threading.Event()
        self._recording_released = None
        self.transcribed_in = None  # seconds a local model took, without loading it
        self.cancelled = threading.Event()
        self.result = "Stopped"
        self.loop = None

    @property
    def kind(self):
        """What the log calls this job. Never its request: that is the user's own words."""
        return "dictation" if self.speech else f"{self.engine.req.mode} task"

    def run(self):
        try:
            r = self.engine.req
            if not self.speech and r.plans_with_chatgpt():
                self.chatgpt_planner().run(self)
            else:
                asyncio.run(self.work())
        except (asyncio.CancelledError, concurrent.futures.CancelledError):
            return  # Stop cancelled the task: the result stays "Stopped"
        except Exception as exc:
            self.result = "Failed"
            text = error_text(exc)  # already redacted and cut
            # What Kitewake raises itself is written for the user. The class is for the log.
            words = (
                text.removeprefix(f"{type(exc).__name__}: ") if isinstance(exc, (RuntimeError, ValueError)) else text
            )
            self.event.emit("error", {"message": words})
            log.error("%s failed: %s", self.kind, text)
        finally:
            reason = self.engine.reason if self.result == "Failed" else ""
            log.info("%s %s%s", self.kind, self.result, f" ({reason})" if reason else "")

    async def work(self, *, keep_chatgpt=False):
        self.task = asyncio.current_task()
        self.loop = asyncio.get_running_loop()
        if self.cancelled.is_set():
            return
        if self.speech:
            await self.record()
        elif keep_chatgpt:
            from freefall.providers import chatgpt

            await chatgpt.recheck()
            self.result = await self.engine.run(keep_chatgpt=True)
        else:
            self.result = await self.engine.run()

    async def record(self):
        if local_speech.is_local(self.speech):
            local_speech.preload(self.speech)
        import sounddevice as sd

        # Laptop arrays and Bluetooth devices often reject 24 kHz capture.
        req = self.engine.req
        options = {}
        notes = []  # said after the transcript, which replaces the activity log
        mic = "System default"
        if req.microphone and req.microphone != "System default":
            if (device := input_devices(sd).get(req.microphone)) is None:
                notes.append(MIC_FALLBACK.format(req.microphone))
            else:
                options["device"] = device
                mic = req.microphone
        rate = int(sd.query_devices(kind="input", **options)["default_samplerate"])
        limit = rate * 2 * 60
        pcm = bytearray()
        began = self.clock()
        heard = [None]  # when a frame last carried sound, while the microphone delivers only silence: None

        def record(data, frames, time, flags):
            if not self.release.is_set() and len(pcm) < limit:
                pcm.extend(data)
                if any(bytes(data)):
                    heard[0] = self.clock()

        released = self._recording_released = asyncio.Event()
        warned = False
        with sd.RawInputStream(
            **options, samplerate=rate, channels=1, dtype="int16", blocksize=rate // 20, callback=record
        ):
            while not self.release.is_set() and len(pcm) < limit:
                # Keep checking mic silence, but do not wait for the next poll on key-up.
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(0.04):
                        await released.wait()
                silent = self.clock() - (began if heard[0] is None else heard[0])
                if silent >= SILENT_WARNING and not warned:
                    warned = True
                    self.event.emit("notice", f"No audio from {mic}. Check the microphone or its privacy switch.")
                if silent >= SILENT_STOP:
                    break  # the microphone delivers nothing, so stop rather than wait for the release
        if warned and heard[0] is None:
            raise ValueError("Microphone stopped: no sound.")
        if len(pcm) < rate // 5:
            raise ValueError("Hold the mic button while you speak.")
        if len(pcm) >= limit:
            raise ValueError("Recording limit reached. Try a shorter request.")
        self.event.emit("status", "Transcribing")
        text, by = await self.speech_to_text(bytes(pcm), rate)
        if not text.strip():
            raise ValueError("No speech detected.")
        advice = None
        if by != self.speech:
            notes.append(f"{self.speech} could not transcribe this. {by} did.")
        elif local_speech.is_local(by):
            seconds = self.transcribed_in
            notes.append(f"Transcribed in {seconds:.1f} s")
            log.info("%s transcribed in %.1f s", by, seconds)
            language = self.engine.req.language.partition("-")[0].lower()
            slow = local_speech.MODELS[by].kind == "whisper" and seconds > SLOW_SECONDS
            slow = slow and (not language or language in PARAKEET_LANGUAGES)
            if slow and not Job.suggested_parakeet:
                Job.suggested_parakeet = True
                advice = FASTER.format("Choose" if local_speech.installed(local_speech.DEFAULT) else "Download")
        self.result = "Ready"
        self.event.emit("transcript", text.strip())
        for note in notes:
            self.event.emit("notice", note)
        if advice:
            self.event.emit("advice", advice)

    async def speech_to_text(self, pcm, rate):
        """The transcript and what produced it. A speech service that fails is retried once with Windows' own
        recognizer, which runs on this PC, so the audio reaches no service the user did not choose."""
        if self.speech == OFFLINE:
            return await self.offline(pcm, rate), OFFLINE
        try:
            return await self.transcribe(pcm, rate), self.speech
        except Exception as failed:
            if not speech_path().exists():
                raise
            try:
                return await self.offline(pcm, rate), OFFLINE
            except Exception:
                raise failed from None  # the chosen service's problem is the one the user can fix

    async def offline(self, pcm, rate):
        """Windows' own recognizer, through the bundled helper. It needs an installed speech language."""
        p = await asyncio.create_subprocess_exec(
            str(speech_path()),
            self.engine.req.language,
            stdin=-1,
            stdout=-1,
            stderr=-1,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            output, error = await asyncio.wait_for(p.communicate(resample(pcm, rate, 16000)), 30)
        finally:
            if p.returncode is None:
                p.kill()
                await p.wait()
        if p.returncode:
            raise ValueError(error.decode(errors="replace"))
        return output.decode("utf8")

    async def transcribe(self, pcm, rate):
        if self.speech not in SPEECH:
            raise ValueError("Choose a speech provider in Settings.")
        config = Config(stt_language=self.engine.req.language)
        if local_speech.is_local(self.speech):
            stt = make_stt(self.speech, config)
            await stt.warm()  # a model still loading is no part of the time the note reports
            started = self.clock()
            text = await stt.transcribe(pcm, rate)  # the on-device recognizer resamples directly to 16 kHz
            self.transcribed_in = self.clock() - started
            return text
        with keys(self.speech):
            try:
                return await make_stt(self.speech, config).transcribe(bytes(resample(pcm, rate, 24000)), 24000)
            finally:
                await aclose_all()

    def post(self, fn, *args):
        """Run fn on the job's loop. False when it has no loop yet or any more: fn never runs."""
        if self.loop and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(fn, *args)
                return True
            except RuntimeError:
                pass  # loop closed between the check and delivery
        return False

    def finish_recording(self):
        self.release.set()  # The microphone callback must stop accepting chunks immediately.
        self.post(self._wake_recording)

    def _wake_recording(self):
        if self._recording_released is not None:
            self._recording_released.set()

    def stop(self):
        if not self.cancelled.is_set():
            self.cancelled.set()
            if self.loop:
                self.post(self.task.cancel)
