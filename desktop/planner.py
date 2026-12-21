"""Keep the local Codex connection on one event loop between desktop jobs, and start it while the user still asks."""

import asyncio
import os
import threading
from pathlib import Path

from logs import log

from freefall.config import Config
from freefall.providers import chatgpt, get_provider


def profile():
    """Detect a changed login or configuration without reading credentials."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    stamps = []
    for file in (home / "auth.json", home / "config.toml"):
        try:
            info = file.stat()
            stamps.append((info.st_ino, info.st_mtime_ns, info.st_size))
        except FileNotFoundError:
            stamps.append(None)
        except OSError:
            return object()  # unknown state, never reuse
    return home, stamps


class Planner:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="planner", daemon=True)
        self.thread.start()
        self.idle = None
        self.closing = None
        self.profile = None
        self.warming = None  # warm()'s start of Codex, until it ends
        self.busy = False  # a job is executing

    def run(self, job):
        # The panel starts one job at a time. Its QThread still owns completion
        # and cancellation, while the Codex pipes stay on their original loop.
        asyncio.run_coroutine_threadsafe(self.execute(job), self.loop).result()

    def warm(self, model, idle_seconds):
        """Start Codex for the next job without waiting for it. Only the local app-server starts: nothing about
        the screen or the task is sent. A job that starts meanwhile waits for this start instead of a second one."""
        asyncio.run_coroutine_threadsafe(self.prepare(model, idle_seconds), self.loop)

    async def clear_idle(self):
        if self.idle:
            self.idle.cancel()
            self.idle = None
        if self.closing:
            await asyncio.shield(self.closing)  # a cancelled warm-up waiting here must not stop the close
            self.closing = None

    def rest(self, seconds):
        # One timer at a time: a forgotten one would close Codex under a later job.
        if self.idle:
            self.idle.cancel()
        self.idle = self.loop.call_later(seconds, self.expire)

    async def prepare(self, model, idle_seconds):
        if self.busy or self.warming:
            return
        self.warming = asyncio.current_task()
        try:
            await self.clear_idle()
            current = profile()
            if self.profile != current:
                # A task that starts now cancels this warm-up: the old login's process must still finish closing.
                await asyncio.shield(chatgpt.close_all())
            self.profile = current
            await get_provider(model, Config(provider=model, codex_bin="windows-store")).warm()
        except Exception as exc:
            log.info("Codex warm-up skipped: %s", type(exc).__name__)  # the job reports the problem itself
        finally:
            self.warming = None
        if not self.busy:  # a running job sets the idle timer when it ends
            self.rest(idle_seconds)

    async def execute(self, job):
        self.busy = True
        try:
            await self.clear_idle()
            current = profile()
            if self.profile != current:
                await self.stop_warming()  # it may be starting Codex with the old login
                await chatgpt.close_all()
            self.profile = current
            await job.work(keep_chatgpt=True)
        finally:
            self.busy = False
            if job.result == "Done":
                self.rest(job.idle_seconds)
            else:
                await self.stop_warming()
                await chatgpt.close_all()

    async def stop_warming(self):
        # close_all() misses a process that is still starting, so cancel its start first.
        if warming := self.warming:
            warming.cancel()
            await asyncio.wait([warming])  # a cancelled start closes its own process

    def expire(self):
        self.idle = None
        self.closing = self.loop.create_task(chatgpt.close_all())

    async def shutdown(self):
        await self.stop_warming()
        await self.clear_idle()
        await chatgpt.close_all()

    def close(self):
        try:
            asyncio.run_coroutine_threadsafe(self.shutdown(), self.loop).result()
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join()
            self.loop.close()
