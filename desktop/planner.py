"""Keep the local Codex connection on one event loop between desktop jobs."""

import asyncio
import os
import threading
from pathlib import Path

from freefall.providers import chatgpt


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

    def run(self, job):
        # The panel starts one job at a time. Its QThread still owns completion
        # and cancellation, while the Codex pipes stay on their original loop.
        asyncio.run_coroutine_threadsafe(self.execute(job), self.loop).result()

    async def clear_idle(self):
        if self.idle:
            self.idle.cancel()
            self.idle = None
        if self.closing:
            await self.closing
            self.closing = None

    async def execute(self, job):
        await self.clear_idle()
        try:
            current = profile()
            if self.profile != current:
                await chatgpt.close_all()
            self.profile = current
            await job.work(keep_chatgpt=True)
        finally:
            if job.result == "Done":
                self.idle = self.loop.call_later(job.idle_seconds, self.expire)
            else:
                await chatgpt.close_all()

    def expire(self):
        self.idle = None
        self.closing = self.loop.create_task(chatgpt.close_all())

    async def shutdown(self):
        await self.clear_idle()
        await chatgpt.close_all()

    def close(self):
        try:
            asyncio.run_coroutine_threadsafe(self.shutdown(), self.loop).result()
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join()
            self.loop.close()
