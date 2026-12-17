"""Freefall for Windows. Start with python desktop/main.py."""

import asyncio
import ctypes
import os
import subprocess
import sys
import threading
from ctypes import wintypes
from datetime import datetime

from engine import DEMO, LIVE, SPEECH, Config, Desktop, Request, keys, worker_path
from PySide6.QtCore import QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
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
from widgets import STYLE, Buddy, Settings, Target, button, drop, icon, note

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
        rate = int(sd.query_devices(kind="input")["default_samplerate"])
        limit = rate * 2 * 60
        pcm = bytearray()

        def record(data, frames, time, flags):
            if not self.release.is_set() and len(pcm) < limit:
                pcm.extend(data)

        with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", blocksize=rate // 20, callback=record):
            while not self.release.is_set() and len(pcm) < limit:
                await asyncio.sleep(0.04)
        if len(pcm) < rate // 5:
            raise ValueError("Hold the mic button while you speak.")
        if len(pcm) >= limit:
            raise ValueError("Recording limit reached. Try a shorter request.")
        self.event.emit("status", "Transcribing")
        if self.speech == "Windows offline":
            p = await asyncio.create_subprocess_exec(
                str(worker_path().with_name("FreefallSpeech.exe")),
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
                return await make_stt(self.speech, Config()).transcribe(bytes(pcm), 24000)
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
        self.job = self.question = None
        self.restore_after_drive = False
        self.quitting = self.hot = self.registered = False
        self.history = []
        self.store = QSettings("FreefallWindows", "Desktop")
        self.buddy = Buddy()
        self.setWindowTitle("Freefall")
        self.setMinimumWidth(415)
        self.resize(440, 510)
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
        mark.setPixmap(drop(50))
        mark.setScaledContents(True)
        mark.setFixedSize(25, 25)
        header.addWidget(mark)
        header.addWidget(note("Freefall", "brand"))
        header.addStretch()
        self.status = note("●  Ready", "status")
        header.addWidget(self.status)
        self.settings = button("\ue713", self.configure)
        self.settings.setStyleSheet("font:17px 'Segoe MDL2 Assets'")
        self.settings.setToolTip("Settings")
        self.settings.setAccessibleName("Settings")
        header.addWidget(self.settings)
        ask = row(True, 7)
        self.mic = button("\ue720", lambda: None, "mic")
        self.mic.setFixedSize(34, 34)
        self.mic.setAccessibleName("Hold to talk")
        self.mic.pressed.connect(self.talk)
        self.mic.released.connect(self.release)
        ask.addWidget(self.mic)
        self.ask = QLineEdit()
        self.ask.setObjectName("ask")
        self.ask.setPlaceholderText("Ask Freefall to do something")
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
        layout.addWidget(self.target)
        self.model = note("")
        layout.addWidget(self.model)
        activity = row()
        self.title = note("Recent")
        activity.addWidget(self.title)
        activity.addStretch()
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
        footer.addStretch()
        footer.addWidget(note("Esc twice to stop"))
        self.tray = QSystemTrayIcon(icon(), self)
        self.tray.setToolTip("Freefall")
        self.menu = QMenu()
        self.menu.addAction("Show Freefall", self.reveal)
        self.menu.addAction("Stop", self.cancel)
        self.menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_click)
        if not testing:
            self.tray.show()
        self.load()
        self.ask.setFocus()
        # Keep prompts and answers out of the primary-screen stream.
        ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(self.winId()), 0x11)

    def tray_click(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.reveal()

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.ask.setFocus()

    def load(self):
        self.planner = DEMO if self.testing else self.store.value("model", DEMO)
        self.speech = self.store.value("speech", SPEECH[0])
        self.decision = self.store.value("decision", "local")
        if self.registered:
            ctypes.windll.user32.UnregisterHotKey(ctypes.c_void_p(self.winId()), 1)
            self.registered = False
        msg = "Hold the mic"
        if not self.testing and self.store.value("hotkey", False, type=bool):
            self.registered = bool(ctypes.windll.user32.RegisterHotKey(ctypes.c_void_p(self.winId()), 1, 0x4002, 32))
            msg = "Hold Ctrl + Space" if self.registered else "Shortcut busy • Hold the mic"
        self.voice.setText(msg + "  ·  " + self.speech)
        self.mic.setToolTip(self.voice.text())
        demo = self.planner == DEMO
        if demo:
            self.group.buttons()[0].setChecked(True)
        self.model.setText(
            "Offline demo  ·  No screen capture" if demo else self.planner + "  ·  " + self.decision + " decisions"
        )
        self.run.setText("Try demo" if demo else "Run")
        self.log.setPlainText(
            "Try a scripted task, or open Settings to choose a model for your own tasks."
            if demo
            else "Choose one app for Private mode, or leave the target empty to share the primary display."
        )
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
            if all(ctypes.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in (17, 32)):
                QTimer.singleShot(40, self.poll_hotkey)
            else:
                self.release()

    def configure(self):
        if not self.job and Settings(self, self.store).exec():
            self.load()

    def update_mode(self):
        self.mode = self.group.checkedButton().property("mode")
        self.hint.setText(MODES[self.mode])

    def busy(self, value):
        demo = self.planner == DEMO
        for b in self.group.buttons():
            b.setEnabled(not value and (not demo or b.isChecked()))
        for w in (self.ask, self.run, self.settings):
            w.setEnabled(not value)
        self.mic.setEnabled(not value or bool(self.job and self.job.speech))
        self.stop.setVisible(value)
        self.live.setVisible(not value and not demo)
        self.target.setVisible(not demo)
        self.target.setEnabled(not value)
        self.title.setText("Now" if value else "Recent")

    def talk(self):
        if not self.job:
            self.start(Job(Request("Speech"), self.speech), "Recording")

    def release(self):
        if self.job and self.job.speech:
            self.job.release.set()

    def submit(self, live=False):
        if self.job:
            return
        demo = self.planner == DEMO
        text = self.ask.text().strip() or ("Try Freefall" if demo else "")
        req = Request(
            text,
            self.planner,
            self.mode,
            "" if demo else self.target.target(),
            self.store.value("live", LIVE[0]) if live else "",
            "local" if demo else self.decision,
        )
        try:
            req.validate()
        except ValueError as exc:
            self.log.setPlainText(str(exc))
            return
        if self.mode == "drive" and not self.testing:
            self.restore_after_drive = True
            self.showMinimized()
        self.start(Job(req), "Starting" if demo else "Permission")

    def start(self, job, status):
        self.job = job
        self.busy(True)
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
            self.ask.setText(data)
            self.log.setPlainText("Review your transcript and press Enter to run.")
        elif kind == "say":
            self.append(data["text"])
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
                if self.planner != DEMO:
                    self.buddy.fly(data.get("desktop_region"), cmd.get("target"))
        elif kind == "task.updated" and data["notes"]:
            self.append(data["notes"][-1])
        elif kind == "live.transcript":
            if data["final"]:
                self.append(data["text"])
        elif kind == "live.state":
            if data.get("error"):
                self.append(data["error"])
            self.status.setText("●  Live" if data["on"] else "●  Stopped")

    def confirm(self, job, data):
        box = QMessageBox(QMessageBox.Warning, "Freefall • Confirm action", "", QMessageBox.Yes | QMessageBox.No)
        box.setTextFormat(Qt.PlainText)
        box.setText("Allow this action once?\n\n" + data["summary"])
        box.setDefaultButton(QMessageBox.No)
        box.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.question = box
        timer = QTimer(box)
        timer.setSingleShot(True)
        timer.timeout.connect(box.reject)
        timer.start(59000)
        approved = box.exec() == QMessageBox.Yes
        self.question = None
        if self.job is job and not job.cancelled.is_set():
            job.post(job.engine.session.resolve, data["confirm_id"], approved)

    def cancel(self):
        if self.job:
            self.status.setText("Stopping")
            self.job.stop()
            if self.question:
                self.question.reject()

    def complete(self):
        job, self.job = self.job, None
        if self.question:
            self.question.reject()
        self.hot = False
        self.busy(False)
        self.status.setText("●  " + job.result)
        if not job.speech:
            self.history.insert(0, (datetime.now().strftime("%H:%M"), job.result, self.log.toPlainText()))
            del self.history[30:]
            if job.result == "Done":
                self.ask.clear()
        self.ask.setFocus()
        if not self.testing and (not self.isVisible() or self.isMinimized()) and not self.restore_after_drive:
            self.tray.showMessage("Freefall", job.result, QSystemTrayIcon.Information, 2500)
        job.deleteLater()
        if self.quitting:
            QApplication.quit()
        elif self.restore_after_drive:
            self.restore_after_drive = False
            self.reveal()

    def show_history(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("History • This session")
        dlg.resize(460, 415)
        layout = QVBoxLayout(dlg)
        items = QListWidget()
        detail = QTextBrowser()
        layout.addWidget(items)
        layout.addWidget(detail)
        items.addItems([f"{time}   {state}    {log.splitlines()[0][:55]}" for time, state, log in self.history])
        items.currentRowChanged.connect(lambda row: detail.setPlainText(self.history[row][2]) if row >= 0 else None)
        items.setCurrentRow(0)
        if not self.history:
            detail.setPlainText("Your recent tasks will appear here until you quit.")

        def clear():
            items.clear()
            detail.clear()
            self.history.clear()
            if not self.job:
                self.log.clear()

        layout.addWidget(button("Clear history", clear))
        dlg.exec()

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


def main():
    if sys.stderr is None:
        sys.stdout = sys.stderr = open(os.devnull, "w")
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(icon())
    test = "--self-test" in sys.argv
    panel = Panel(test)
    if test:
        import sounddevice  # noqa: F401
        from engine import MODELS

        from freefall.providers import get_provider

        for spec in MODELS:
            get_provider(spec, Config())
        panel.submit()

        def check():
            ok = panel.history and panel.history[0][1] == "Done" and "click 640" in panel.log.toPlainText()
            app.exit(0 if ok else 1)

        panel.job.finished.connect(check)
    else:
        panel.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
