"""Kitewake for Windows. Start with python desktop/main.py."""

import asyncio
import contextlib
import ctypes
import getpass
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime

import pywintypes
import win32con
import win32file
from engine import DEMO, LIVE, SPEECH, Config, Desktop, Request, keys, worker_path
from identity import VERSION
from ink import Ink
from library import Library
from PySide6.QtCore import QEvent, QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from widgets import BINDINGS, STYLE, Buddy, Display, Settings, Target, button, icon, input_devices, kite, note, theme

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
            pass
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


MODES = {
    "dry-run": "Plans actions without moving your mouse or typing.",
    "guide": "Points out what to do. You make the clicks.",
    "background": "Works inside one app. Your pointer stays put.",
    "drive": "Controls your mouse and keyboard after you approve.",
}


class Panel(QWidget):
    def __init__(self, testing=False):
        super().__init__()
        self.testing = testing
        self.job = None
        self.questions = []  # nested: a new request can arrive while an older box is open
        self.restore_after_drive = False
        self.quitting = self.hot = self.registered = False
        self.library = Library()
        if not testing:
            self.library.load()
        self.history = self.library.history
        self.candidate = None
        self.ink = Ink()
        self.speaker = None
        self.setObjectName("home")
        self.store = QSettings("FreefallWindows", "Desktop")
        self.buddy = Buddy()
        self.setWindowTitle("Kitewake")
        self.setMinimumWidth(415)
        self.resize(480, 595)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 12, 17, 14)
        layout.setSpacing(10)

        def row(panel=False, margin=0):
            line = QHBoxLayout()
            line.setSpacing(5)
            if panel:
                frame = QFrame()
                frame.setObjectName("panel")
                frame.setLayout(line)
                line.setContentsMargins(margin, margin, margin, margin)
                layout.addWidget(frame)
            else:
                layout.addLayout(line)
            return line

        header = row()
        mark = QLabel()
        mark.setPixmap(kite(50))
        mark.setScaledContents(True)
        mark.setFixedSize(25, 25)
        header.addWidget(mark)
        header.addWidget(note("Kitewake", "brand"))
        credit = button("Built on Freefall", self.show_about)
        credit.setAccessibleName("About Kitewake and Freefall")
        credit.setToolTip("About Kitewake and Freefall")
        credit.setStyleSheet("font-size:11px; padding:3px;")
        header.addWidget(credit)
        header.addStretch()
        self.status = note("●  Ready", "status")
        header.addWidget(self.status)
        self.settings = button("\ue713", self.configure)
        self.settings.setStyleSheet("font:17px 'Segoe MDL2 Assets'")
        self.settings.setToolTip("Settings")
        self.settings.setAccessibleName("Settings")
        header.addWidget(self.settings)
        self.welcome = QFrame()
        self.welcome.setObjectName("welcome")
        welcome = QHBoxLayout(self.welcome)
        welcome.setContentsMargins(14, 10, 12, 10)
        intro = QVBoxLayout()
        intro.addWidget(note("Start with a sample task", "heading"))
        intro.addWidget(note("No account, screen sharing or input.", "small"))
        welcome.addLayout(intro, 1)
        welcome.addWidget(button("Set up", lambda: self.configure(True), "normal"))
        layout.addWidget(self.welcome)
        ask = row(True, 9)
        ask.parentWidget().setObjectName("composer")
        self.mic = button("\ue720", lambda: None, "mic")
        self.mic.setFixedSize(34, 34)
        self.mic.setAccessibleName("Hold to talk")
        self.mic.pressed.connect(self.talk)
        self.mic.released.connect(self.release)
        ask.addWidget(self.mic)
        self.ask = QLineEdit()
        self.ask.setObjectName("ask")
        self.ask.setPlaceholderText("Ask Kitewake to do something")
        self.ask.returnPressed.connect(self.submit)
        ask.addWidget(self.ask, 1)
        self.run = button("Run", self.submit, "run")
        ask.addWidget(self.run)
        self.voice = note("")
        layout.addWidget(self.voice)
        modes = row(True, 3)
        self.group = QButtonGroup(self)
        for mode, title in zip(MODES, ("Dry-run", "Guide", "Background", "Drive"), strict=True):
            b = button(title, self.update_mode, "choice")
            b.setCheckable(True)
            b.setProperty("mode", mode)
            self.group.addButton(b)
            modes.addWidget(b, 1 if mode != "background" else 2)
        self.group.buttons()[0].setChecked(True)
        self.hint = note("")
        layout.addWidget(self.hint)
        self.target = Target()
        capture = row()
        self.display = Display()
        capture.addWidget(self.target, 3)
        capture.addWidget(self.display, 2)
        self.target.currentTextChanged.connect(self.update_scope)
        self.model = note("")
        layout.addWidget(self.model)
        activity = row()
        self.title = note("Recent", "heading")
        self.elapsed = note("", "small")
        self.timer = QTimer(self)
        self.last_answer = ""
        self.copy_answer = button("Copy reply", self.copy_reply)
        self.copy_answer.hide()
        self.timer.timeout.connect(self.update_elapsed)
        activity.addWidget(self.title)
        activity.addWidget(self.elapsed)
        activity.addStretch()
        self.clear_ink = button("Clear ink", self.erase)
        self.clear_ink.hide()
        activity.addWidget(self.clear_ink)
        self.save_plan = button("Save routine", self.save_routine, "normal")
        self.save_plan.hide()
        activity.addWidget(self.save_plan)
        self.live = button("Start Live", lambda: self.submit(True), "normal")
        activity.addWidget(self.live)
        self.stop = button("■   Stop", self.cancel, "run")
        activity.addWidget(self.stop)
        self.stop.hide()
        self.log = QTextBrowser()
        self.log.setOpenLinks(False)
        self.log.setMinimumHeight(104)
        layout.addWidget(self.log, 1)
        footer = row()
        footer.addWidget(button("History", self.show_history))
        footer.addWidget(button("Routines", lambda: self.show_history(True)))
        footer.addWidget(self.copy_answer)
        footer.addStretch()
        footer.addWidget(note("Esc twice to stop"))
        self.tray = QSystemTrayIcon(icon(), self)
        self.tray.setToolTip("Kitewake")
        self.menu = QMenu()
        self.menu.addAction("Show Kitewake", self.reveal)
        self.menu.addAction("Clear annotations", self.erase)
        self.menu.addAction("Stop", self.cancel)
        self.menu.addAction("About Kitewake", self.show_about)
        self.menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_click)
        if not testing:
            self.tray.show()
        self.load()
        self.ask.setFocus()
        from PySide6.QtGui import QShortcut

        QShortcut("Ctrl+L", self, activated=self.ask.setFocus)
        QShortcut("Ctrl+,", self, activated=self.configure)
        QShortcut("Ctrl+H", self, activated=self.show_history)
        QShortcut("Ctrl+Shift+X", self, activated=self.cancel)
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        # Keep every Kitewake window, dialogs and menus included, out of the screen stream.
        if event.type() == QEvent.Show and watched.isWidgetType() and watched.isWindow():
            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(watched.winId()), 0x11)
        return False

    def about_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("About Kitewake")
        dialog.setFixedWidth(402)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        header = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(icon().pixmap(48, 48))
        header.addWidget(mark)
        header.addWidget(note("Kitewake", "brand"))
        header.addStretch()
        header.addWidget(note("Windows  ·  " + VERSION, "small"))
        layout.addLayout(header)
        layout.addWidget(note("Built on Freefall", "heading"))
        layout.addWidget(
            note(
                "Thank you to walidboulanouar and the Freefall contributors for the planner, safety checks and Windows client that make Kitewake possible."
            )
        )
        layout.addWidget(
            note("Kitewake is an independent fork.\nFreefall © 2026 Freefall contributors · MIT License", "small")
        )
        source = QLabel(
            '<a style="color:#e46438" href="https://github.com/walidboulanouar/freefall">Visit Freefall on GitHub</a>'
        )
        source.setOpenExternalLinks(True)
        layout.addWidget(source)
        layout.addWidget(button("Close", dialog.accept, "normal"))
        return dialog

    def show_about(self):
        dialog = self.about_dialog()
        dialog.exec()
        dialog.deleteLater()

    def tray_click(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.reveal()

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.ask.setFocus()

    def answer_launches(self, name):
        """Come forward whenever Kitewake is launched again. The pipe carries nothing else."""
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.UserAccessOption)

        def launched():
            server.nextPendingConnection().deleteLater()
            self.reveal()

        server.newConnection.connect(launched)
        server.listen(name)

    def load(self):
        theme("Light" if self.testing else self.store.value("theme", "System"))
        self.planner = DEMO if self.testing else self.store.value("model", DEMO)
        self.speech = SPEECH[0] if self.planner == DEMO else self.store.value("speech", SPEECH[0])
        self.decision = self.store.value("decision", "local")
        if self.registered:
            ctypes.windll.user32.UnregisterHotKey(ctypes.c_void_p(self.winId()), 1)
            self.registered = False
        msg = "Hold the mic"
        if not self.testing and self.store.value("hotkey", False, type=bool):
            binding = self.store.value("binding", "Ctrl + Space")
            modifiers, self.hotkeys = BINDINGS.get(binding, BINDINGS["Ctrl + Space"])
            self.registered = bool(
                ctypes.windll.user32.RegisterHotKey(
                    ctypes.c_void_p(self.winId()), 1, 0x4000 | modifiers, self.hotkeys[-1]
                )
            )
            msg = "Hold " + binding if self.registered else "Shortcut busy • Hold the mic"
        self.voice.setText(msg + "  ·  " + self.speech)
        self.mic.setToolTip(self.voice.text())
        demo = self.planner == DEMO
        self.welcome.setVisible(demo)
        if demo or self.group.checkedButton().property("mode") == "drive" and not self.enabled("drive"):
            self.group.buttons()[0].setChecked(True)
        self.model.setText(
            "Offline demo  ·  Fixed script" if demo else self.planner + "  ·  " + self.decision + " decisions"
        )
        self.run.setText("Try demo" if demo else "Run")
        self.ask.setPlaceholderText("Try the sample task" if demo else "Ask Kitewake to do something")
        self.log.setPlainText(
            "Try demo runs a fixed sequence on a sample screen. Choose Set up to connect a model for your own tasks."
            if demo
            else "Pick a visible app for Private, or share the selected display. You’ll confirm before capture starts."
        )
        if self.library.unavailable:
            self.log.setPlainText("Could not unlock your saved data. The file is preserved.")
        self.update_mode()
        self.busy(False)

    def nativeEvent(self, kind, address):
        msg = wintypes.MSG.from_address(int(address))
        if (
            msg.message == 0x312
            and msg.wParam == 1
            and self.registered
            and not self.job
            and not QApplication.activeModalWidget()
        ):
            self.hot = True
            self.reveal()
            self.talk()
            self.poll_hotkey()
            return True, 0
        return super().nativeEvent(kind, address)

    def poll_hotkey(self):
        if self.hot and self.job and self.job.speech:
            if all(ctypes.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in self.hotkeys):
                QTimer.singleShot(40, self.poll_hotkey)
            else:
                self.release()

    def configure(self, setup=False):
        if self.job:
            return
        dialog = Settings(self, self.store)
        if setup:
            dialog.tabs.setCurrentIndex(dialog.tabs.count() - 1)
        if dialog.exec():
            self.load()
        dialog.deleteLater()

    def enabled(self, key, default=False):
        return default if self.testing else self.store.value(key, default, type=bool)

    def update_elapsed(self):
        seconds = int(time.monotonic() - self.began)
        self.elapsed.setText(f"{seconds // 60}:{seconds % 60:02d}")

    def update_scope(self):
        self.display.setVisible(self.planner != DEMO and not self.target.target() and self.mode != "background")

    def erase(self):
        self.ink.clear()
        self.clear_ink.hide()
        if self.job and hasattr(self.job.engine, "session"):
            self.job.post(self.job.engine.session.draw_event, {"kind": "cleared", "by": "user"})

    def copy_reply(self):
        if self.last_answer:
            QApplication.clipboard().setText(self.last_answer)
            self.copy_answer.setText("Copied")

    def speak(self, text):
        self.last_answer = text
        self.copy_answer.setText("Copy reply")
        self.copy_answer.show()
        if not self.enabled("speak") or self.job.engine.req.live:
            return
        try:
            from win32com.client import Dispatch

            self.speaker = self.speaker or Dispatch("SAPI.SpVoice")
            self.speaker.Speak(text[:4000], 17)  # asynchronous literal text, never XML
        except Exception:
            self.append("Windows speech playback unavailable.")

    def update_mode(self):
        self.mode = self.group.checkedButton().property("mode")
        self.hint.setText(MODES[self.mode])
        self.update_scope()

    def busy(self, value):
        demo = self.planner == DEMO
        for b in self.group.buttons():
            locked = b.property("mode") == "drive" and not self.enabled("drive")
            b.setEnabled(not value and (not demo or b.isChecked()) and not locked)
            b.setToolTip("Enable Drive in Personalize" if locked else MODES[b.property("mode")])
        for w in (self.ask, self.run, self.settings):
            w.setEnabled(not value)
        self.mic.setEnabled(not value or bool(self.job and self.job.speech))
        self.stop.setVisible(value)
        self.live.setVisible(not value and not demo)
        self.target.setVisible(not demo)
        self.target.setEnabled(not value)
        self.display.setEnabled(not value)
        self.welcome.setEnabled(not value)
        self.title.setText("Now" if value else "Recent")
        self.log.setAccessibleName("Task activity")
        self.display.setAccessibleName("Display to share")
        self.target.setAccessibleName("Private target app")

    def talk(self):
        if not self.job:
            self.start(
                Job(
                    Request(
                        "Speech",
                        language=self.store.value("language", ""),
                        microphone=self.store.value("microphone", ""),
                    ),
                    self.speech,
                ),
                "Recording",
            )

    def release(self):
        if self.job and self.job.speech:
            self.job.release.set()

    def submit(self, live=False, routine=False):
        if self.job:
            return
        demo = self.planner == DEMO
        text = self.ask.text().strip() or ("Try Kitewake" if demo else "")
        target = "" if demo else self.target.target()
        req = Request(
            text,
            self.planner,
            self.mode,
            target,
            self.store.value("live", LIVE[0]) if live else "",
            "local" if demo else self.decision,
            screen="" if demo or target else self.display.currentData(),
            memory="" if demo else self.library.memory(target),
            routines=tuple(self.library.routines) if not demo else (),
            drawing=not demo and self.enabled("draw", True),
            language=self.store.value("language", ""),
            microphone=self.store.value("microphone", ""),
            routine_only=routine,
        )
        try:
            if req.screen is None:
                raise ValueError("Choose an available display.")
            if req.mode == "drive" and not self.enabled("drive"):
                raise ValueError("Enable Drive in Personalize first.")
            req.validate()
        except ValueError as exc:
            self.log.setPlainText(str(exc))
            return
        if self.mode == "drive" and not self.testing:
            self.restore_after_drive = True
            self.showMinimized()
        self.start(Job(req), "Starting" if demo else "Permission")

    def start(self, job, status):
        self.erase()
        self.candidate = None
        self.last_answer = ""
        self.copy_answer.hide()
        self.save_plan.hide()
        self.transcribed = False
        self.began = time.monotonic()
        self.timer.start(500)
        self.update_elapsed()
        self.job = job
        self.busy(True)
        self.status.setStyleSheet("")
        self.status.setText("●  " + status)
        self.log.setPlainText(
            "Listening…" if job.speech else ("Live voice" if job.engine.req.live else job.engine.req.text)
        )
        job.event.connect(self.event_received)
        job.finished.connect(self.complete)
        job.start()

    def append(self, text):
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText("\n" + text)
        self.log.ensureCursorVisible()

    def event_received(self, kind, data):
        job = self.job
        if not job or job.cancelled.is_set():
            return
        if kind in ("status", "computer.label.updated"):
            self.status.setText("●  " + (data if kind == "status" else data["label"]))
        elif kind == "transcript":
            self.transcribed = True
            self.ask.setText(data)
            self.log.setPlainText("Review your transcript and press Enter to run.")
        elif kind == "say":
            self.append(data["text"])
            self.speak(data["text"])
        elif kind == "desktop.copy":
            import base64

            from PySide6.QtGui import QImage

            cmd = data["cmds"][0]
            mode = job.engine.req.mode
            ok = mode == "dry-run"
            if mode in ("drive", "background"):
                png = QImage.fromData(base64.b64decode(cmd["image"]["png"]), "PNG")
                if not png.isNull():
                    box = QMessageBox(
                        QMessageBox.Question,
                        "Kitewake",
                        "Replace your clipboard with this screenshot?",
                        QMessageBox.Yes | QMessageBox.No,
                        self,
                    )
                    box.setDefaultButton(QMessageBox.No)
                    from PySide6.QtGui import QPixmap

                    box.setIconPixmap(
                        QPixmap.fromImage(png).scaled(260, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    )
                    self.questions.append(box)
                    timer = QTimer(box)
                    timer.setSingleShot(True)
                    timer.timeout.connect(box.reject)
                    timer.start(25000)
                    approved = box.exec() == QMessageBox.Yes
                    self.questions.remove(box)
                    if (
                        approved
                        and self.job is job
                        and not job.cancelled.is_set()
                        and job.engine.session.pending.get(cmd["cmd_id"])
                    ):
                        QApplication.clipboard().setImage(png)
                        ok = True
            job.post(job.engine.session.resolve, cmd["cmd_id"], {"ok": ok, "error": "" if ok else "copy refused"})
        elif kind in ("desktop.draw", "ink.draw"):
            cmd = data["cmds"][0] if kind == "desktop.draw" else None
            drawing = cmd["drawing"] if cmd else data
            ok = False
            try:
                if job.engine.req.drawing:
                    ok = self.ink.draw(
                        data.get("desktop_region"), drawing["shape"], drawing["params"], data.get("ttl_ms", 6000) / 1000
                    )
                    self.clear_ink.setVisible(bool(self.ink.marks))
                    if text := drawing["params"].get("text"):
                        self.append(text)
                        if drawing["shape"] == "answer":
                            self.speak(text)
            finally:
                if cmd:
                    job.post(
                        job.engine.session.resolve,
                        cmd["cmd_id"],
                        {"ok": ok, "error": "" if ok else "drawing unavailable"},
                    )
        elif kind == "error":
            self.append(data["message"])
        elif kind == "confirm.request":
            self.confirm(job, data)
        elif kind == "computer.commands":
            for cmd in data["cmds"]:
                line = cmd["line"]
                verb = line.split(" ", 1)[0]
                if verb not in ("say", "done"):
                    self.append("›  " + ("Type text" if verb == "type" else line[:180]))
                if self.planner != DEMO and self.enabled("buddy", True):
                    self.buddy.fly(data.get("desktop_region"), cmd.get("target"))
        elif kind == "task.updated":
            if data.get("routine"):
                self.candidate = data["routine"]
            if data["notes"]:
                self.append(data["notes"][-1])
        elif kind == "live.transcript":
            if data["final"]:
                self.append(data["text"])
        elif kind == "live.state":
            if data.get("error"):
                self.append(data["error"])
            self.status.setText("●  Live" if data["on"] else "●  Stopped")

    def confirm(self, job, data):
        box = QMessageBox(QMessageBox.Warning, "Kitewake • Confirm action", "", QMessageBox.Yes | QMessageBox.No)
        box.setTextFormat(Qt.PlainText)
        box.setText("Allow this action once?\n\n" + data["summary"])
        box.setDefaultButton(QMessageBox.No)
        box.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.questions.append(box)
        timer = QTimer(box)
        timer.setSingleShot(True)
        timer.timeout.connect(box.reject)
        timer.start(59000)
        approved = box.exec() == QMessageBox.Yes
        self.questions.remove(box)
        if self.job is job and not job.cancelled.is_set():
            job.post(job.engine.session.resolve, data["confirm_id"], approved)

    def cancel(self):
        self.erase()
        self.buddy.hide()
        if self.speaker:
            try:
                self.speaker.Speak("", 19)
            except Exception:
                self.speaker = None
        if self.job:
            self.status.setText("Stopping")
            self.job.stop()
            for box in self.questions:
                box.reject()

    def complete(self):
        job, self.job = self.job, None
        self.timer.stop()
        self.update_elapsed()
        if job.result != "Done":
            self.erase()
        for box in self.questions:
            box.reject()
        self.hot = False
        self.busy(False)
        self.status.setText("●  " + job.result)
        if job.result == "Failed":
            self.status.setStyleSheet("background:#ffe2d9;color:#962b10")
        else:
            self.status.setStyleSheet("")
        if not job.speech:
            self.history.insert(
                0,
                (
                    datetime.now().strftime("%d %b %H:%M"),
                    job.result,
                    self.log.toPlainText()[:20000],
                    job.engine.req.text,
                ),
            )
            del self.history[50:]
            if self.library.remember:
                self.persist()
            self.save_plan.setVisible(bool(self.candidate and job.result == "Done"))
            if job.result == "Done":
                if job.engine.req.routine_only:
                    self.ask.setText(job.engine.req.text)
                else:
                    self.ask.clear()
        self.ask.setFocus()
        if not self.testing and (not self.isVisible() or self.isMinimized()) and not self.restore_after_drive:
            self.tray.showMessage("Kitewake", job.result, QSystemTrayIcon.Information, 2500)
        job.deleteLater()
        if self.quitting:
            QApplication.quit()
        elif job.speech and job.result == "Ready" and self.transcribed and self.enabled("autorun"):
            QTimer.singleShot(0, self.submit)
        elif self.restore_after_drive:
            self.restore_after_drive = False
            self.reveal()

    def persist(self):
        try:
            self.library.save()
            return True
        except Exception as exc:
            QMessageBox.warning(
                self, "Kitewake", str(exc) if isinstance(exc, ValueError) else "Could not update the encrypted library."
            )
            return False

    def save_routine(self):
        if not self.candidate:
            return
        name, ok = QInputDialog.getText(self, "Save routine", "Name for this private task")
        if ok:
            self.library.routines.append(dict(name=name.strip(), plan=self.candidate))
            if self.persist():
                self.save_plan.hide()
                self.candidate = None
            else:
                self.library.routines.pop()

    def show_history(self, routines=False):
        dlg = QDialog(self)
        dlg.setWindowTitle(
            "Saved routines" if routines else "History • " + ("Encrypted" if self.library.remember else "This session")
        )
        dlg.resize(515, 475)
        layout = QVBoxLayout(dlg)
        search = QLineEdit()
        search.setPlaceholderText("Search routines" if routines else "Search tasks and replies")
        items = QListWidget()
        detail = QTextBrowser()
        layout.addWidget(search)
        layout.addWidget(items)
        layout.addWidget(detail)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        data = self.library.routines if routines else self.history
        visible = []

        def selected():
            i = items.currentRow()
            return visible[i] if 0 <= i < len(visible) else None

        def refresh():
            items.clear()
            visible.clear()
            for i, row in enumerate(data):
                if search.text().casefold() not in str(row).casefold():
                    continue
                visible.append(i)
                items.addItem(
                    row["name"] + "   ·   " + row["plan"]["target"]
                    if routines
                    else f"{row[0]}   {row[1]}    {(row[3] or 'Live voice')[:48]}"
                )
            items.setCurrentRow(0)
            show()

        def show():
            index = selected()
            if index is None:
                detail.setPlainText(
                    "No matches."
                    if data
                    else (
                        "Finish a repeatable task in a private app and choose Save routine. Only eligible steps can be saved."
                        if routines
                        else "Your recent tasks will appear here."
                    )
                )
            else:
                row = data[index]
                if routines:
                    plan = row["plan"]
                    detail.setPlainText(
                        plan["request"]
                        + f"\n\n{len(plan['steps'])} steps. Preview uses Dry-run. The planner can take over if the app changes. To act, select Background and enter run "
                        + row["name"]
                        + "."
                    )
                else:
                    detail.setPlainText(row[2])
            use.setEnabled(
                index is not None and not self.job and (self.planner != DEMO if routines else bool(data[index][3]))
            )
            remove.setEnabled(index is not None)

        def reuse():
            index = selected()
            if index is None or self.job:
                return
            row = data[index]
            dlg.accept()
            if routines:
                self.target.setCurrentText(row["plan"]["target"])
                self.ask.setText("run " + row["name"])
                self.group.buttons()[0].click()
                self.submit(routine=True)
            else:
                self.ask.setText(row[3])
                self.ask.setFocus()

        def delete(all_rows=False):
            index = selected()
            if index is None and not all_rows:
                return
            if (
                QMessageBox.question(
                    dlg,
                    "Kitewake",
                    "Clear all history?" if all_rows else "Delete this entry?",
                    defaultButton=QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            old = data.copy()
            if all_rows:
                data.clear()
            else:
                data.pop(index)
            if (routines or self.library.remember) and not self.persist():
                data[:] = old
            if not self.job and not routines:
                self.log.clear()
                self.copy_answer.hide()
                self.last_answer = ""
                self.candidate = None
                self.save_plan.hide()
            refresh()

        use = button("Preview" if routines else "Reuse prompt", reuse, "run")
        remove = button("Delete", lambda: delete())
        buttons.addWidget(remove)
        if not routines:
            buttons.addWidget(button("Clear all", lambda: delete(True)))
        buttons.addStretch()
        buttons.addWidget(use)
        items.currentRowChanged.connect(show)
        search.textChanged.connect(refresh)
        refresh()
        dlg.exec()
        dlg.deleteLater()

    def closeEvent(self, event):
        event.ignore()
        if self.job:
            self.restore_after_drive = False
            self.cancel()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()
        else:
            self.quit()

    def quit(self):
        self.quitting = True
        if self.job:
            self.cancel()
        else:
            QApplication.quit()


def running_copy(name):
    """True when Kitewake already runs in this Windows session. That copy is asked to come forward."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "Local\\" + name)  # held until this process exits
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return False
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: its panel may take the foreground
    with contextlib.suppress(pywintypes.error):  # still starting: it shows its panel anyway
        access = win32con.GENERIC_READ | win32con.GENERIC_WRITE
        win32file.CreateFile("\\\\.\\pipe\\" + name, access, 0, None, win32con.OPEN_EXISTING, 0, None).Close()
    return True


def main():
    if sys.stderr is None:
        sys.stdout = sys.stderr = open(os.devnull, "w")
    test = "--self-test" in sys.argv
    instance = "Kitewake." + getpass.getuser()
    if not test and running_copy(instance):
        return 0
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Kitewake.Desktop")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Kitewake")
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(icon())
    panel = Panel(test)
    if test:
        import sounddevice  # noqa: F401
        from engine import MODELS

        from freefall.providers import get_provider

        for spec in MODELS:
            get_provider(spec, Config())
        panel.submit()

        def check():
            ok = (
                panel.windowTitle() == panel.tray.toolTip() == "Kitewake"
                and panel.history
                and panel.history[0][1] == "Done"
                and "click 640" in panel.log.toPlainText()
            )
            app.exit(0 if ok else 1)

        panel.job.finished.connect(check)
    else:
        panel.answer_launches(instance)
        panel.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
