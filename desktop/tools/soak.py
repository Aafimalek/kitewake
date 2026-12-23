"""Run hundreds of tasks, dictations, confirmations and drawings offscreen, and show what grows.

    python desktop/tools/soak.py [--rounds N] [--only task,failed,dictation,tap,update,confirm,copy,ink,kite,windows]

Each scenario runs once to warm up, then in 5 equal batches. After each batch come this process's private bytes,
kernel handles, GDI and USER objects, threads, live QObjects in Python and running QTimers. A number that rises with
every batch is a leak: growth per round is in the last column.

The jobs are real (job.Job, engine.Desktop, the brain's Session) but the worker is a small Python program in this
file, the model is the Demo's script, and the microphone and the recognizer are fakes. Nothing opens a window, a
microphone or a keyboard hook, sends input, reads the registry or the library, or reaches the network.
"""

import argparse
import base64
import ctypes
import gc
import logging
import os
import struct
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]
ASK = {"confirm_id": "k1", "cmd_id": "c_1", "summary": "press enter (button Send)"}
REGION = (0, 0, 800, 600, 800, 600)
RATE = 48000


# The stand-in worker: python soak.py --worker MODE TARGET. It speaks the packets of engine.packet.


def worker(mode, target):
    out = sys.stdout.buffer

    def send(tag, raw):
        out.write(struct.pack("<cI", tag, len(raw)) + raw)
        out.flush()

    def event(kind, data):
        import json

        send(b"J", json.dumps({"type": kind, "data": data}).encode())

    display = dict(id=1, width_pt=800, height_pt=600, scale=1, origin=[0, 0])
    modes = ["dry-run", "background"]
    event("session.create", dict(displays=[display], modes=modes, mode=mode, target_app=target or None))
    if mode == "background":  # the scenario "failed": a worker that dies as soon as the task has begun
        os._exit(3)
    send(b"B", struct.pack(">BdI", 1, time.time() * 1000, 1) + frame())
    event("media.frame.meta", dict(display=1, width=800, height=600, seq=1, scale=1))
    for line in sys.stdin:
        reply(line, event)


def frame():
    import io

    from PIL import Image

    raw = io.BytesIO()
    Image.effect_noise((800, 600), 60).convert("RGB").save(raw, "JPEG")
    return raw.getvalue()


def reply(line, event):
    import json

    message = json.loads(line)
    if message["type"] == "computer.commands":
        results = [dict(cmd_id=cmd["cmd_id"], ok=True) for cmd in message["data"]["cmds"]]
        event("computer.command.results", dict(results=results))


# Measuring


class MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize WorkingSetSize QuotaPeakPagedPoolUsage QuotaPagedPoolUsage "
            "QuotaPeakNonPagedPoolUsage QuotaNonPagedPoolUsage PagefileUsage PeakPagefileUsage PrivateUsage"
        ).split()
    ]


class ThreadEntry(ctypes.Structure):
    _fields_ = [(name, wintypes.DWORD) for name in ("size", "usage", "thread", "owner")] + [
        ("base", wintypes.LONG),
        ("delta", wintypes.LONG),
        ("flags", wintypes.DWORD),
    ]


def threads():
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = wintypes.HANDLE(kernel32.CreateToolhelp32Snapshot(4, 0))  # TH32CS_SNAPTHREAD
    entry = ThreadEntry(size=ctypes.sizeof(ThreadEntry))
    count = 0
    more = kernel32.Thread32First(snapshot, ctypes.byref(entry))
    while more:
        count += entry.owner == os.getpid()
        more = kernel32.Thread32Next(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return count


def measure(app):
    from PySide6.QtCore import QObject, QTimer
    from shiboken6 import isValid

    kernel32, psapi, user32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi"), ctypes.WinDLL("user32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    process = wintypes.HANDLE(kernel32.GetCurrentProcess())
    memory = MemoryCounters(cb=ctypes.sizeof(MemoryCounters))
    psapi.GetProcessMemoryInfo(process, ctypes.byref(memory), memory.cb)
    handles = wintypes.DWORD()
    kernel32.GetProcessHandleCount(process, ctypes.byref(handles))
    objects = [o for o in gc.get_objects() if isinstance(o, QObject) and isValid(o)]
    return {
        "private KB": memory.PrivateUsage // 1024,
        "handles": handles.value,
        "GDI": user32.GetGuiResources(process, 0),
        "USER": user32.GetGuiResources(process, 1),
        "threads": threads(),
        "QObjects": len(objects),
        "widgets": len(app.allWidgets()),
        "timers": sum(isinstance(o, QTimer) and o.isActive() for o in objects),
    }


# The scenarios


class Soak:
    def __init__(self, app, scratch):
        import engine
        import ink
        import job
        import sounddevice
        from main import Panel

        self.app, self.heard = app, False
        ink.EscapeWatch.watch = lambda self, on: None  # no keyboard hook on the PC this runs on
        spawn = engine.asyncio.create_subprocess_exec

        async def launch(*args, **kwargs):
            mode, target = args[args.index("--") + 1 :][:2]
            return await spawn(sys.executable, __file__, "--worker", mode, target, **(kwargs | {"env": None}))

        engine.asyncio.create_subprocess_exec = launch

        soak = self

        class Microphone:
            def __init__(self, callback, **kwargs):
                self.callback = callback

            def __enter__(self):
                self.callback(b"\1\2" * RATE, RATE, None, None)
                soak.heard = True

            def __exit__(self, *args):
                pass

        class Recognizer:
            async def transcribe(self, pcm, rate):
                return "scroll down"

        sounddevice.query_devices = lambda *args, **kwargs: {"default_samplerate": RATE}
        sounddevice.RawInputStream = Microphone
        job.make_stt = lambda *args: Recognizer()
        self.panel = Panel(testing=True)
        self.panel.library.path = scratch / "library.dat"
        self.panel.library.remember = True
        self.panel.show()

    def until(self, done, seconds=60):
        deadline = time.monotonic() + seconds
        while not done():
            if time.monotonic() > deadline:
                raise TimeoutError
            self.app.processEvents()
            time.sleep(0.002)

    def idle(self):
        self.until(lambda: self.panel.job is None)

    def task(self):
        self.panel.submit()
        self.idle()
        assert self.panel.history[0].result == "Done", self.panel.log.toPlainText()

    def failed(self):
        from engine import Request
        from job import Job

        self.panel.start(Job(Request("scroll down", "ollama:none", "background", "notepad")), "Permission")
        self.idle()

    def dictation(self):
        self.panel.speech = "openai:gpt-4o-mini-transcribe"
        self.panel.talk()
        self.speak()
        self.idle()
        assert self.panel.status.text().endswith("Ready"), self.panel.log.toPlainText()

    def speak(self):
        """Hold the button until the microphone has delivered its second of sound."""
        self.until(lambda: self.heard)
        self.heard = False
        self.panel.release()

    def tap(self):
        import sounddevice

        stream, sounddevice.RawInputStream = sounddevice.RawInputStream, Silent
        self.panel.talk()
        self.panel.release()
        self.idle()
        sounddevice.RawInputStream = stream
        assert "Hold the mic button" in self.panel.log.toPlainText()

    def update(self):
        """A spoken update beside a running task: the second job of the panel."""
        self.panel.steerable = lambda: True
        self.panel.speech = "openai:gpt-4o-mini-transcribe"
        self.panel.listen_for_update(False)
        self.speak()
        self.until(lambda: self.panel.listening is None)
        del self.panel.steerable

    def running(self):
        import threading
        from types import SimpleNamespace

        session = SimpleNamespace(resolve=lambda *args: None, pending={"c_1": True})
        engine = SimpleNamespace(session=session, req=SimpleNamespace(mode="background"))
        return SimpleNamespace(cancelled=threading.Event(), engine=engine, post=lambda fn, *args: fn(*args))

    def answered(self, kind, data):
        from PySide6.QtCore import QTimer

        self.panel.job = self.running()
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        self.panel.event_received(kind, data)
        self.panel.job = None

    def confirm(self):
        self.answered("confirm.request", dict(ASK))

    def copy(self):
        from PySide6.QtCore import QBuffer
        from PySide6.QtGui import QImage

        image, png = QImage(800, 600, QImage.Format_RGB32), QBuffer()
        image.fill(0)
        image.save(png, "PNG")
        shot = {"cmd_id": "c_1", "image": {"png": base64.b64encode(png.data().data()).decode()}}
        self.answered("desktop.copy", {"cmds": [shot]})

    def ink(self):
        for shape in ("circle", "arrow", "answer", "step"):
            params = dict(x=200, y=200, r=30, w=80, h=40, n=1, text="Look here", x1=9, y1=9, x2=99, y2=99)
            self.panel.ink.draw(REGION, shape, params, ttl=0.05)
        self.until(lambda: not self.panel.ink.marks)

    def kite(self):
        from companion import State
        from PySide6.QtCore import QPoint

        kite = self.panel.companion
        if not kite.enabled:
            kite.configure(True, False, "Fast")
        kite.begin(State.STARTING, True)
        kite.set_label("Thinking", step=2)
        kite.visit(QPoint(300, 200), "Click here")
        end = time.monotonic() + 0.3
        self.until(lambda: time.monotonic() > end)
        kite.end("Stopped")
        kite.hide()

    def windows(self):
        """Settings, History and About, opened and closed."""
        from history import show_history
        from PySide6.QtCore import QTimer

        for show in (self.panel.configure, self.panel.show_about, lambda: show_history(self.panel)):
            QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
            show()


class Silent:
    """A microphone that is let go before it delivers a frame."""

    def __init__(self, **kwargs):
        pass

    def __enter__(self):
        pass

    def __exit__(self, *args):
        pass


SCENARIOS = "task failed dictation tap update confirm copy ink kite windows".split()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=100)
    parser.add_argument("--only", default=",".join(SCENARIOS))
    parser.add_argument("--collect", action="store_true", help="run Python's garbage collector before measuring")
    options = parser.parse_args()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path[:0] = [str(DESKTOP), str(DESKTOP.parent / "src")]
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        os.environ["LOCALAPPDATA"] = scratch
        app = QApplication([])
        logging.getLogger("kitewake").addHandler(logging.NullHandler())  # else each failure goes to the console
        soak = Soak(app, Path(scratch))
        for name in options.only.split(","):
            run = getattr(soak, name)
            rows = []
            for batch in range(6):
                for _ in range(options.rounds // 5 if batch else 5):
                    run()
                app.sendPostedEvents(None, QEvent.DeferredDelete)
                app.processEvents()
                if options.collect:
                    gc.collect()
                rows.append(measure(app))
            print(f"\n{name}, {options.rounds} rounds")
            for key in rows[0]:
                grown = (rows[-1][key] - rows[1][key]) / (options.rounds // 5 * 4)
                print(f"  {key:<11}", *(f"{row[key]:>8}" for row in rows), f"{grown:>10.2f} a round")
            sys.stdout.flush()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(*sys.argv[2:4])
    else:
        main()
