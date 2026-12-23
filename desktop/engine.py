"""The desktop owns one isolated, bounded session per request."""

import asyncio
import contextlib
import json
import os
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from freefall.audio import local_speech
from freefall.config import DEFAULT_KEY_ENVS, Config
from freefall.providers._http import aclose_all
from freefall.redact import redact
from freefall.server.session import Session
from shortcuts import Shortcut

DEMO = "fake:demo"
ASK_EACH = "Ask every time"
ALLOW_OPEN = "Open commands only"
ALLOW_ALL = "All tasks"
MODELS = [
    DEMO,
    "chatgpt:default",
    "openai:gpt-6-luna",
    "openrouter:anthropic/claude-haiku-5.5",
    "anthropic:claude-sonnet-4-6",
    "gemini:gemini-3.1-flash-lite",
    "ollama:qwen3-vl:8b",
    "lmstudio:local-model",
    "vllm:local-model",
]
SPEECH = [
    "Windows offline",
    "deepseek:asr",
    "whisper-local:whisper-1",
    "openai:gpt-4o-mini-transcribe",
    "gemini:gemini-3.1-flash-lite",
    *local_speech.MODELS,
]
LIVE = ["gemini-live:gemini-live-1", "openai-realtime:gpt-realtime"]
VENDORS = {"chatgpt", "openai", "openrouter", "anthropic", "gemini", "ollama", "lmstudio", "vllm", "deepseek", "vercel"}


ASKING = "Permission"  # the status while the worker's own box asks to allow the task

# Said once per recording when the chosen microphone is gone, because Windows still has one to listen with.
MIC_FALLBACK = "{} is not connected. Using the system default microphone."


def input_devices(sd):
    return {
        f"{d['name']} ({sd.query_hostapis(d['hostapi'])['name']})": i
        for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"]
    }


def credential(vendor, value=None):
    import pywintypes
    import win32cred

    target = "FreefallWindows/" + vendor
    kind = win32cred.CRED_TYPE_GENERIC
    try:
        if value is None:
            return win32cred.CredRead(target, kind)["CredentialBlob"].decode("utf-16-le")
        if value:
            win32cred.CredWrite(
                dict(
                    Type=kind,
                    TargetName=target,
                    UserName=vendor,
                    CredentialBlob=value,
                    Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE,
                ),
                0,
            )
        else:
            win32cred.CredDelete(target, kind)
    except pywintypes.error as e:
        if e.winerror != 1168:
            raise
    return ""


def secrets():
    """Every key saved in Credential Manager. They are not in the environment between tasks, so anything
    redacted outside a run (the log, the diagnostic report) has to hand them to freefall.redact itself."""
    return [key for key in (credential(vendor) for vendor in sorted(VENDORS)) if key]


@contextlib.contextmanager
def keys(*specs):
    # Let the upstream redactor see the same secrets as the provider clients.
    old = {}
    try:
        for spec in specs:
            vendor = spec.partition(":")[0]
            vendor = {"gemini-live": "gemini", "openai-realtime": "openai"}.get(vendor, vendor)
            if vendor not in DEFAULT_KEY_ENVS:
                continue
            name = DEFAULT_KEY_ENVS[vendor][0]
            if name not in old and (secret := credential(vendor)):
                old[name] = (os.environ.get(name), secret)
                os.environ[name] = secret
        yield
    finally:
        for name, (value, secret) in old.items():
            if os.environ.get(name) != secret:
                continue  # an overlapping keys() (a task and a spoken update for it) already put it back
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def worker_path():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "KitewakeWorker.exe"
    return Path(__file__).resolve().parents[1] / "clients/target/release/freefall-worker.exe"


def speech_path():
    """The helper that recognizes speech with Windows' own recognizer, beside the worker."""
    return worker_path().with_name("KitewakeSpeech.exe")


@dataclass(frozen=True)
class Request:
    text: str
    model: str = DEMO
    mode: str = "dry-run"
    target: str = ""
    live: str = ""
    decision: str = "local"
    screen: str = ""
    memory: str = ""
    routines: tuple = ()
    drawing: bool = False
    language: str = ""
    microphone: str = ""
    routine_only: bool = False
    speed: str = "normal"  # the worker's --speed
    pointer: str = "standard"  # the worker's --pointer
    talk: str = ""  # the push-to-talk shortcut the panel holds (shortcuts.Shortcut text): no takeover (--talk)
    insert: bool = False  # type text, a reply Kitewake gave, into the focused field (Session.insert_answer)
    confirmations: bool = True
    task_access: str = ASK_EACH
    chatgpt_speed: str = "balanced"  # Config.codex_speed, used by the ChatGPT planner only
    point: tuple[int, int] | None = None  # screen pixels when the talk shortcut was released

    def validate(self):
        if len(self.memory) > 2000 or self.screen and self.target:
            raise ValueError("Check the selected scope and memory length.")
        if self.model == DEMO:
            if (
                self.mode != "dry-run"
                or self.live
                or self.decision != "local"
                or self.target
                or self.routines
                or self.memory
                or self.screen
            ):
                raise ValueError("Demo only works in offline Dry-run.")
        else:
            vendor, _, model = self.model.partition(":")
            if vendor not in VENDORS or not model.strip() or not self.model.isprintable():
                raise ValueError("Enter a supported provider:model in Settings.")
        if self.mode not in ("dry-run", "guide", "background", "drive"):
            raise ValueError("Unknown mode.")
        if self.speed not in ("careful", "normal") or self.pointer not in ("sensitive", "standard", "assistive"):
            raise ValueError("Choose a speed and pointer tolerance in Safety.")
        if self.talk and Shortcut.parse(self.talk) is None:
            raise ValueError("Choose the talk shortcut again in Personalize.")
        if self.mode == "background" and not self.target:
            raise ValueError("Choose a target app for Background.")
        if self.insert and (self.model == DEMO or self.mode == "guide" or self.live):
            raise ValueError("Insert types into an app: choose Dry-run, Background or Drive with a real model.")
        if self.target and (not self.target.isprintable() or len(self.target) > 256):
            raise ValueError("Invalid target app.")
        if self.routines or self.routine_only:
            from freefall.server import routines

            saved = routines.catalog({"routines": list(self.routines)})
            plan = routines.match(saved, self.text, exact=self.routine_only)
            if self.routine_only and plan is None:
                raise ValueError("This routine is no longer available.")
            if plan and (self.target != plan.target or self.mode == "guide" or self.live):
                raise ValueError("Choose the routine’s private app and use Dry-run, Background or Drive.")
        if self.live and self.live not in LIVE:
            raise ValueError("Choose a Live provider.")
        if self.decision not in ("local", "openai:gpt-6-luna"):
            raise ValueError("Unknown decision model.")
        if not self.text.strip() and not self.live:
            raise ValueError("Enter a task.")

    def plans_with_chatgpt(self):
        return self.model.startswith("chatgpt:") and not self.insert and self.instant_intent() is None

    def instant_intent(self):
        """The command the brain can run without the planner or its key.

        The same rule as Session.start: a saved routine wins, and the Demo model keeps its own path."""
        from freefall.instant import match
        from freefall.server import routines

        if self.model == DEMO or self.live or self.insert:
            return None
        if routines.match(routines.catalog({"routines": list(self.routines)}), self.text, exact=self.routine_only):
            return None
        return match(self.text, platform="windows", app=self.target or None)


async def packet(stream):
    tag, length = struct.unpack("<cI", await stream.readexactly(5))
    if tag not in (b"J", b"B") or not 0 < length <= 32 * 1024 * 1024:
        raise ValueError("Invalid worker packet.")
    raw = await stream.readexactly(length)
    return raw if tag == b"B" else raw.decode()


# The errors whose message the log may have (logs.py): the brain writes these without the request, a typed text or a
# name from the screen. Of any other error the log gets only the code.
NAMED_FAILURES = {"error", "max_turns", "timeout", "stuck", "unverified", "missing_key", "agent_acting", "acting_lock"}


class Desktop:
    def __init__(self, request, notify):
        self.req = request
        self.notify = notify
        self.finished = asyncio.Event()
        self.result = "Stopped"
        self.failed = False
        self.reason = ""  # why, for the log
        self.region = None
        self.closing = False
        self.playback = None

    async def send(self, message):
        """Session output. Only the native client can acknowledge input."""
        if self.closing:
            return
        if isinstance(message, bytes):
            from freefall.server.session import HEADER

            if self.playback is not None:
                self.playback.extend(message[HEADER.size :])
            return
        event = json.loads(message)
        kind, data = event["type"], event["data"]
        if kind == "confirm.request":
            # Keep reading frames and Esc while the dialog is open. The brain
            # expires its own unique confirmation id after 60 seconds.
            self.notify(kind, data)
            return
        if kind == "error":
            self.failed = True  # the brain then reports the failed task as stopped
            code = data.get("code", "")
            self.reason = f"{code}: {data['message']}" if code in NAMED_FAILURES else code
        if kind == "task.updated" and not self.req.live and data["origin"] == "user":
            if data["state"] in ("done", "stopped"):
                self.result = "Failed" if self.failed and data["state"] == "stopped" else data["state"].capitalize()
                self.finished.set()
        if kind == "live.state" and not data["on"]:
            if data.get("error"):
                self.result = "Failed"
            self.finished.set()
        if kind in ("computer.commands", "ink.draw", "computer.safety.started"):
            data["desktop_region"] = self.region
        if kind == "computer.commands" and len(data["cmds"]) == 1 and "image" in data["cmds"][0]:
            self.notify("desktop.copy", data)
            return
        if kind == "computer.commands" and len(data["cmds"]) == 1 and "drawing" in data["cmds"][0]:
            self.notify("desktop.draw", data)
            return
        if kind == "computer.commands":
            # The name of the element a line acts on, for the pill: its title, the name the user sees. Never its
            # automation id, nor its label, which on Windows is the tooltip (clients/windows/src/uia.rs) and can
            # hold what the screen does not show. Only the panel gets it: the worker is sent `message` as the brain wrote it. A newer table may
            # number its elements differently, so none is named.
            for cmd in data["cmds"]:
                ref = cmd.get("element")
                table = ref and self.session.elements.latest
                if table and table.table == ref["table"] and (element := table.get(ref["n"])):
                    cmd["name"] = element.get("title", "")
        if kind in ("computer.commands", "session.created", "computer.label.updated", "ax.query"):
            self.writer.write((message + "\n").encode())
            await self.writer.drain()
        if kind == "computer.label.updated":
            # A stop says "Paused" too. Only a task the user took over waits for Resume. For the panel only.
            data["paused"] = self.session.paused
        self.notify(kind, data)

    def resume(self):
        """The panel's or the pill's Resume, on the session's loop (Job.post)."""
        self.resuming = asyncio.ensure_future(self.session.resume())

    def steer(self, text):
        """The user's update to the running task (Session.steer), on the session's loop (Job.post). The request is
        not rebuilt: its mode, app, scope and safety settings stay. The panel hears "steer": taken, and whether the
        task waits for Resume, or why not."""
        session = getattr(self, "session", None)  # made once the task connects
        try:
            if session is None:
                raise ValueError("The task is not planning right now, so your update was not sent.")
            session.steer(text)
        except ValueError as exc:
            self.notify("steer", {"text": text, "error": str(exc)})
            return
        self.notify("steer", {"text": text, "paused": session.paused})

    async def receive(self, stream):
        started = False
        while True:
            raw = await packet(stream)
            if isinstance(raw, bytes):
                await self.session.receive(raw)
                continue
            event = json.loads(raw)
            kind, data = event["type"], event["data"]
            if kind == "session.create":
                if data["mode"] != self.req.mode or data.get("target_app") != (self.req.target or None):
                    raise ValueError("Worker scope mismatch.")
                from freefall.server import routines

                data.setdefault("capabilities", []).append("routines")
                if not self.req.live:
                    data["capabilities"].append("pause")  # a takeover pauses the task until Resume (Session.pause)
                if self.req.drawing:
                    data["capabilities"].extend(["draw", "desktop.draw"])
                self.approved.set()
                data["confirmations"] = self.req.confirmations
                await self.session.create(data, warm=False)
                self.session.memory = self.req.memory.strip()
                self.session.routines = routines.catalog({"routines": list(self.req.routines)})
                if self.req.routine_only and not routines.match(self.session.routines, self.req.text, exact=True):
                    raise ValueError("This routine is no longer available.")
                continue
            await self.session.receive(raw)
            if kind == "media.frame.meta":
                self.first_frame.set()
                display = self.session.displays[data["display"]]
                region = data.get("region") or [*display["origin"], display["width_pt"], display["height_pt"]]
                self.region = (*region, data["width"], data["height"])
            if not started and kind == ("ax.elements" if self.req.target else "media.frame.meta"):
                started = True
                if self.req.live:
                    self.live_task = asyncio.create_task(self.listen())
                elif self.req.insert:
                    await self.start_insert()
                else:
                    await self.session.start(self.req.text, user=True)
                    self.job = self.session.job

    async def start_insert(self):
        """Type the reply as one line. It is Done only when the client typed it (or Dry-run planned it)."""
        job = await self.session.insert_answer(self.req.text)
        if job is None:  # refused before typing; the brain said why
            self.result = "Failed"
            self.finished.set()
            return

        def inserted(task):
            lines = [] if task.cancelled() or task.exception() else task.result()
            self.result = "Done" if lines and lines[-1].endswith(" (ok)") else "Failed"
            self.finished.set()

        self.job = job
        job.add_done_callback(inserted)

    async def listen(self):
        import sounddevice as sd

        try:
            await self.session.live_start(self.req.live, speak=True)
            loop = asyncio.get_running_loop()

            from freefall.audio.sources import resample

            device = None
            if self.req.microphone and self.req.microphone != "System default":
                device = input_devices(sd).get(self.req.microphone)
                if device is None:
                    self.notify("notice", MIC_FALLBACK.format(self.req.microphone))
            mic_rate = int(sd.query_devices(device, kind="input")["default_samplerate"])
            speaker_rate = int(sd.query_devices(kind="output")["default_samplerate"])
            self.playback = bytearray()

            def feed(pcm):
                if agent := self.session.live:
                    agent.feed_audio(resample(pcm, mic_rate, 24000))

            def audio(buffer, frames, timestamp, status):
                loop.call_soon_threadsafe(feed, bytes(buffer))

            def play(buffer, frames, timestamp, status):
                count = round(frames * 24000 / speaker_rate) * 2
                pcm = bytes(self.playback[:count]).ljust(count, b"\0")
                del self.playback[:count]
                buffer[:] = resample(pcm, 24000, speaker_rate)[: len(buffer)].ljust(len(buffer), b"\0")

            with (
                sd.RawInputStream(
                    device=device,
                    samplerate=mic_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=mic_rate // 20,
                    callback=audio,
                ),
                sd.RawOutputStream(
                    samplerate=speaker_rate, channels=1, dtype="int16", blocksize=speaker_rate // 20, callback=play
                ),
            ):
                await self.finished.wait()
        except Exception as exc:
            self.notify("error", {"message": redact(str(exc))})
            self.result = "Failed"
            self.finished.set()

    async def run(self, *, keep_chatgpt=False):
        r = self.req
        r.validate()
        with keys(r.model, r.live, r.decision):
            try:
                return await self.connect()
            finally:
                if not keep_chatgpt and r.plans_with_chatgpt():
                    from freefall.providers.chatgpt import close_all

                    await close_all()
                await aclose_all()

    async def connect(self):
        from freefall.providers.chatgpt import SPEEDS

        r = self.req
        cfg = Config(
            provider=r.model,
            decider=r.decision,
            app_notes=False,
            grounder="",
            stt_language=r.language,
            codex_bin="windows-store",
            codex_speed=r.chatgpt_speed if r.chatgpt_speed in SPEEDS else "balanced",  # a stored value may be damaged
        )
        intent = r.instant_intent()
        quiet = intent is not None or r.insert
        if r.model.startswith("chatgpt:") and not quiet:
            from freefall.providers._store import store_codex

            if not store_codex():
                raise ValueError("Install Codex from the Microsoft Store and sign in with ChatGPT first.")
        self.session = Session(cfg, self)
        self.session.on_notice = lambda text: self.notify("notice", redact(text))
        if r.point is not None:
            self.session.request_pointer = dict(x=r.point[0], y=r.point[1])
        self.session.owner = True  # inherited anonymous pipes, no network listener
        try:
            for spec in (r.decision, r.live) if quiet else (r.model, r.decision, r.live):
                if spec:
                    self.session.require_key(spec)
        except Exception:
            await self.session.close()
            raise
        recipients = [] if quiet else [r.model]
        if r.decision != "local":
            recipients.append(r.decision)
        if r.live:
            recipients.append(r.live + " (includes microphone)")
        if quiet:
            # Never "fake:demo": the worker would switch to its fake screen and input.
            what = "Insert" if r.insert else "instant command"
            named = ", ".join(recipients) or f"Kitewake on this PC ({what}, no model)"
        else:
            named = ", ".join(recipients) + (" (includes saved notes)" if r.memory else "")
        env = {
            k: v
            for k, v in os.environ.items()
            # Without SystemDrive, Windows made a folder named "%SystemDrive%" beside Kitewake.exe.
            if k.upper()
            in {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "PROGRAMDATA", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA"}
        }
        local_open = intent is not None and intent.kind == "open" and r.decision == "local"
        if not r.live and (r.task_access == ALLOW_ALL or (r.task_access == ALLOW_OPEN and local_open)):
            env["KITEWAKE_TASK_ACCESS"] = r.task_access
        # Holding the talk shortcut to speak an update takes nothing over: its modifiers and key as Windows has it.
        talk = ("--talk", f"{shortcut.bits},{shortcut.vk}") if (shortcut := Shortcut.parse(r.talk)) else ()
        p = await asyncio.create_subprocess_exec(
            str(worker_path()),
            "--speed",
            r.speed,
            "--pointer",
            r.pointer,
            *talk,
            "--",  # a target app may be named like a flag
            r.mode,
            r.target,
            named,
            r.screen,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=env,
        )
        self.writer = p.stdin
        if "KITEWAKE_TASK_ACCESS" not in env and r.model != DEMO:  # the worker opens its "Allow this task?" box now
            self.notify("status", ASKING)
        if not quiet:
            # Only start the local app-server. Screen and task data wait for worker consent.
            self.session.start_warming()
        self.first_frame = asyncio.Event()
        self.approved = asyncio.Event()
        reader = asyncio.create_task(self.receive(p.stdout))
        done = asyncio.create_task(self.finished.wait())
        self.live_task = self.job = None

        async def watchdog():
            await self.approved.wait()
            try:
                await asyncio.wait_for(self.first_frame.wait(), 20)
            except TimeoutError as exc:
                raise RuntimeError("No screen frame arrived. Check your display and reopen the selected app.") from exc
            await self.finished.wait()

        guard = asyncio.create_task(watchdog())
        try:
            ready, _ = await asyncio.wait((reader, done, guard), return_when=asyncio.FIRST_COMPLETED)
            if guard in ready:
                guard.result()
            if reader in ready:
                try:
                    reader.result()
                except asyncio.IncompleteReadError:
                    reason = (await p.stderr.read()).decode(errors="replace").strip()
                    if reason:
                        raise RuntimeError(reason[:400]) from None
                    # Esc twice ends the worker with code 0. One that crashed or was killed says nothing itself.
                    if not self.finished.is_set() and (code := await p.wait()):
                        raise RuntimeError(
                            f"Kitewake's worker process ended in the middle of the task (code {code:#x}). "
                            "Look at the app before you run it again: a part of the task may be done."
                        ) from None
            if self.job and self.finished.is_set() and not self.job.cancelled():
                await self.job
            return self.result
        finally:
            self.closing = True
            self.writer.close()
            tasks = [t for t in (reader, done, guard, self.live_task) if t]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await self.session.close()
            finally:
                # Drain the final frame so the worker can release held input.
                try:
                    await asyncio.wait_for(p.communicate(), timeout=20 if self.region else 2)
                except TimeoutError:
                    if p.returncode is None:
                        p.kill()
                    await p.wait()
