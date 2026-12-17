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

from freefall.config import DEFAULT_KEY_ENVS, Config
from freefall.providers._http import aclose_all
from freefall.redact import redact
from freefall.server.session import Session

DEMO = "fake:demo"
MODELS = [
    DEMO,
    "openai:gpt-6-luna",
    "openrouter:anthropic/claude-haiku-5.5",
    "anthropic:claude-sonnet-4-6",
    "gemini:gemini-3.1-flash-lite",
    "ollama:qwen3-vl:8b",
    "lmstudio:local-model",
    "vllm:local-model",
]
SPEECH = ["Windows offline", "whisper-local:whisper-1", "openai:gpt-4o-mini-transcribe", "gemini:gemini-3.1-flash-lite"]
LIVE = ["gemini-live:gemini-live-1", "openai-realtime:gpt-realtime"]
VENDORS = {"openai", "openrouter", "anthropic", "gemini", "ollama", "lmstudio", "vllm", "deepseek", "vercel"}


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
                old[name] = os.environ.get(name)
                os.environ[name] = secret
        yield
    finally:
        for name, value in old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def worker_path():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "freefall-worker.exe"
    return Path(__file__).resolve().parents[1] / "clients/target/release/freefall-worker.exe"


@dataclass(frozen=True)
class Request:
    text: str
    model: str = DEMO
    mode: str = "dry-run"
    target: str = ""
    live: str = ""
    decision: str = "local"

    def validate(self):
        if self.model == DEMO:
            if self.mode != "dry-run" or self.live or self.decision != "local" or self.target:
                raise ValueError("Demo only works in offline Dry-run.")
        else:
            vendor, _, model = self.model.partition(":")
            if vendor not in VENDORS or not model.strip() or not self.model.isprintable():
                raise ValueError("Enter a supported provider:model in Settings.")
        if self.mode not in ("dry-run", "guide", "background", "drive"):
            raise ValueError("Unknown mode.")
        if self.mode == "background" and not self.target:
            raise ValueError("Choose a target app for Background.")
        if self.target and (not self.target.isprintable() or len(self.target) > 256):
            raise ValueError("Invalid target app.")
        if self.live and self.live not in LIVE:
            raise ValueError("Choose a Live provider.")
        if self.decision not in ("local", "openai:gpt-6-luna"):
            raise ValueError("Unknown decision model.")
        if not self.text.strip() and not self.live:
            raise ValueError("Enter a task.")


async def packet(stream):
    tag, length = struct.unpack("<cI", await stream.readexactly(5))
    if tag not in (b"J", b"B") or not 0 < length <= 32 * 1024 * 1024:
        raise ValueError("Invalid worker packet.")
    raw = await stream.readexactly(length)
    return raw if tag == b"B" else raw.decode()


class Desktop:
    def __init__(self, request, notify):
        self.req = request
        self.notify = notify
        self.finished = asyncio.Event()
        self.result = "Stopped"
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
        if kind == "task.updated" and not self.req.live and data["origin"] == "user":
            if data["state"] in ("done", "stopped"):
                self.result = data["state"].capitalize()
                self.finished.set()
        if kind == "live.state" and not data["on"]:
            self.finished.set()
        if kind in ("computer.commands", "ink.draw", "computer.safety.started"):
            data["desktop_region"] = self.region
        if kind in ("computer.commands", "session.created", "computer.label.updated", "ax.query"):
            self.writer.write((message + "\n").encode())
            await self.writer.drain()
        self.notify(kind, data)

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
                await self.session.create(data)
                continue
            await self.session.receive(raw)
            if kind == "media.frame.meta":
                display = self.session.displays[data["display"]]
                region = data.get("region") or [*display["origin"], display["width_pt"], display["height_pt"]]
                self.region = (*region, data["width"], data["height"])
            if not started and kind == ("ax.elements" if self.req.target else "media.frame.meta"):
                started = True
                if self.req.live:
                    self.live_task = asyncio.create_task(self.listen())
                else:
                    await self.session.start(self.req.text, user=True)
                    self.job = self.session.job

    async def listen(self):
        import sounddevice as sd

        try:
            await self.session.live_start(self.req.live, speak=True)
            loop = asyncio.get_running_loop()

            def audio(buffer, frames, timestamp, status):
                if agent := self.session.live:
                    loop.call_soon_threadsafe(agent.feed_audio, bytes(buffer))

            self.playback = bytearray()

            def duplex(indata, outdata, frames, timestamp, status):
                audio(indata, frames, timestamp, status)
                outdata[:] = bytes(self.playback[: len(outdata)]).ljust(len(outdata), b"\0")
                del self.playback[: len(outdata)]

            with sd.RawStream(samplerate=24000, channels=1, dtype="int16", blocksize=1200, callback=duplex):
                await self.finished.wait()
        except Exception as exc:
            self.notify("error", {"message": redact(str(exc))})
            self.finished.set()

    async def run(self):
        r = self.req
        r.validate()
        with keys(r.model, r.live, r.decision):
            try:
                return await self.connect()
            finally:
                await aclose_all()

    async def connect(self):
        r = self.req
        cfg = Config(provider=r.model, decider=r.decision, app_notes=False, grounder="")
        self.session = Session(cfg, self)
        self.session.owner = True  # inherited anonymous pipes, no network listener
        try:
            for spec in (r.model, r.decision, r.live):
                if spec:
                    self.session.require_key(spec)
        except Exception:
            await self.session.close()
            raise
        recipients = [r.model]
        if r.decision != "local":
            recipients.append(r.decision)
        if r.live:
            recipients.append(r.live + " (includes microphone)")
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA"}
        }
        p = await asyncio.create_subprocess_exec(
            str(worker_path()),
            r.mode,
            r.target,
            ", ".join(recipients),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=env,
        )
        self.writer = p.stdin
        reader = asyncio.create_task(self.receive(p.stdout))
        done = asyncio.create_task(self.finished.wait())
        self.live_task = self.job = None
        try:
            ready, _ = await asyncio.wait((reader, done), return_when=asyncio.FIRST_COMPLETED)
            if reader in ready:
                try:
                    reader.result()
                except asyncio.IncompleteReadError:
                    reason = (await p.stderr.read()).decode(errors="replace").strip()
                    if reason:
                        raise RuntimeError(reason[:400]) from None
            if self.job and self.finished.is_set():
                await self.job
            return self.result
        finally:
            self.closing = True
            self.writer.close()
            tasks = [t for t in (reader, done, self.live_task) if t]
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
