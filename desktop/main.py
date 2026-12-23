"""Kitewake for Windows. Start with python desktop/main.py."""

import contextlib
import ctypes
import getpass
import os
import sys
import tempfile
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import choice
import pywintypes
import win32api
import win32con
import win32file
from engine import ASKING, DEMO, SPEECH, Config, Request
from history import show_history
from hotkeys import Hotkeys
from shortcuts import Shortcut
from identity import VERSION
from companion import COUNT_AFTER, GOT_UPDATE, Companion, State, injected, region_point
from ink import Ink, anchor
from job import Job
from library import Library
from narration import narrate, pointing
import logs
from prefs import saved, scratch
import recall
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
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
    QMessageBox,
    QSystemTrayIcon,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from settings import Settings
import startup
from tasks import CLOCKS, Step, Task, age, duration, pace, safe_line, shorten
from tray import Tray
import updates
import voices
from widgets import STYLE, Background, Display, Target, button, icon, kite, note, theme
from wizard import Wizard

from freefall.audio import local_speech


APPROVE_SETTLE = 0.5  # seconds after a confirmation opens in which Yes does not count, as the Mac's approveSettle
PAUSED_NOTE = "Paused: you have control. Resume continues the task; Stop or Esc twice ends it."
APPROVING = {
    QEvent.MouseButtonPress,
    QEvent.MouseButtonRelease,
    QEvent.MouseButtonDblClick,
    QEvent.KeyPress,
    QEvent.KeyRelease,
}


class OnlyTheUser(QObject):
    """Yes on a confirmation counts only from the user: never input the worker posted (a click or key still on its
    way when the box opened), and never in the box's first moment. No and the countdown always count."""

    def __init__(self, button):
        super().__init__(button)
        self.shown = time.monotonic()
        button.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() not in APPROVING:
            return False
        return time.monotonic() - self.shown < APPROVE_SETTLE or injected()


TAKE_OVER = "Move the mouse to take over, Esc twice to stop"  # Drive's first action each session (show_commands)
MODES = {
    "dry-run": "Plans actions without moving your mouse or typing.",
    "guide": "Points out what to do. You make the clicks.",
    "background": "Works inside one app. Your pointer stays put.",
    "drive": "Controls your mouse and keyboard. Move the mouse or press Esc twice to stop.",
}
TALK, OPEN, STOP = 1, 2, 3  # global hotkey ids
MODELS_TAB = 0  # settings.TABS
# Requests the brain runs with no model (freefall.instant), as the command box names them.
INSTANT = (
    "scroll down",
    "open Notepad",
    "switch to Brave",
    "dictate Hello, world!",
    "next tab",
    "zoom in",
    "page down",
)


@dataclass
class Dictation:
    shortcut: bool = False
    point: tuple[int, int] | None = None
    text: str = ""
    notes: list[str] = field(default_factory=list)  # what the recording said, kept for the task it starts


class Panel(QWidget):
    first_model_done = Signal()  # pick_first_model's pick is final

    def __init__(self, testing=False):
        super().__init__()
        self.testing = testing
        self.job = None
        self.dictation = Dictation()
        self.listening = None  # push to talk while a task runs: a recording of an update for it, beside self.job
        self.listening_shortcut = False
        self.recordings = []  # every such recording until its thread ends, which can be after its task's
        self.tip = ""  # advice for a hidden panel, said with the next task's result
        self.chatgpt = False  # Codex signed in with ChatGPT, once pick_first_model has asked
        self.wizard = None  # the first-run window, while it is open: no task starts meanwhile
        self.questions = []  # nested: a new request can arrive while an older box is open
        self.restore_after_drive = False
        self.told_take_over = False  # the pill said TAKE_OVER this session
        self.live_task = False  # the running task is Live voice (start)
        self.starting = False  # the running task has not begun to plan or act (start)
        self.quitting = False
        self.checking = False  # an update check is on its way back
        self.hotkeys = Hotkeys(self)
        # Tests and --self-test get a library of their own: nothing they do reaches the user's file.
        self.library = (
            Library(Path(tempfile.mkdtemp(prefix="kitewake-test-")) / "library.dat") if testing else Library()
        )
        if not testing:
            self.library.load()
        self.history = self.library.history
        self.activity = []  # what the activity area shows: messages, and a Step per command
        self.steps = {}  # the running task's steps, by command id
        self.started_at = 0.0
        self.clock = time.monotonic
        self.thinking_since = None  # while the running task waits for its model: the activity's last row grows
        self.thinking_shown = None  # that row as the activity last drew it
        self.candidate = None
        self.ink = Ink(self.erase)  # the user cleared or dismissed the drawings
        self.speaker = None
        self.setObjectName("home")
        self.prefs = scratch() if testing else saved()
        self.companion = Companion(self.cancel, self.resume_task)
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
        self.settings = button("\ue713", lambda: self.configure())
        self.settings.setStyleSheet("font:17px 'Segoe MDL2 Assets'")
        self.settings.setToolTip("Settings")
        self.settings.setAccessibleName("Settings")
        header.addWidget(self.settings)
        self.welcome = QFrame()  # the offer card, when the planner cannot work
        self.welcome.setObjectName("welcome")
        card = QVBoxLayout(self.welcome)
        card.setContentsMargins(14, 10, 12, 10)
        self.offer_note = note("", "offer")
        card.addWidget(self.offer_note)
        actions = QHBoxLayout()
        self.offer_button = button("", self.accept_offer, "normal")
        actions.addWidget(self.offer_button)
        self.other_models = button("Other models", lambda: self.configure(MODELS_TAB))
        actions.addWidget(self.other_models)
        actions.addStretch()
        card.addLayout(actions)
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
        voice = QHBoxLayout()
        self.voice = note("")
        voice.addWidget(self.voice, 1)
        instant = note("Instant: “scroll down”", "small")
        instant.setWordWrap(False)
        instant.setToolTip("Instant commands need no model: " + ", ".join(f"“{text}”" for text in INSTANT))
        voice.addWidget(instant)
        layout.addLayout(voice)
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
        self.title = note("Activity", "heading")
        self.elapsed = note("", "small")
        self.timer = QTimer(self)
        self.last_answer = ""
        self.copy_answer = button("Copy reply", self.copy_reply)
        self.copy_answer.hide()
        self.insert_answer = button("Insert reply", self.insert_reply)
        self.insert_answer.setToolTip(
            "Types the reply into the field you were in, through the safety checks, in this mode"
        )
        self.insert_answer.hide()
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
        self.resume = button("▶   Resume", self.resume_task, "run")
        activity.addWidget(self.resume)
        self.resume.hide()
        self.paused = False  # the user took over the running task and it waits for Resume
        self.steering = False  # the running task takes updates (busy)
        self.resume_with = None  # Send and resume: the update whose arrival resumes the paused task (show_steer)
        self.stop = button("■   Stop", self.cancel, "run")
        activity.addWidget(self.stop)
        self.stop.hide()
        self.log = QTextBrowser()
        self.log.setOpenLinks(False)
        self.log.setMinimumHeight(104)
        layout.addWidget(self.log, 1)
        recent = row()
        recent.addWidget(note("Recent", "heading"))
        recent.addStretch()
        recent.addWidget(button("See all", lambda: show_history(self)))
        self.recent = QVBoxLayout()
        self.recent.setSpacing(1)
        layout.addLayout(self.recent)
        footer = row()
        footer.addWidget(button("History", lambda: show_history(self)))
        footer.addWidget(button("Routines", lambda: show_history(self, True)))
        footer.addWidget(self.copy_answer)
        footer.addWidget(self.insert_answer)
        footer.addStretch()
        footer.addWidget(note("Esc twice to stop"))
        self.tray = Tray(
            self,
            self.summon,
            self.open_settings,
            lambda: self.check_updates(),  # the menu would hand a QAction's checked flag to `daily`
            self.erase,
            self.cancel,
            self.show_about,
            self.quit,
        )
        if not testing:
            self.tray.show()
        self.load()
        self.ask.setFocus()
        from PySide6.QtGui import QShortcut

        QShortcut("Ctrl+L", self, activated=self.ask.setFocus)
        QShortcut("Ctrl+,", self, activated=lambda: self.configure())
        QShortcut("Ctrl+H", self, activated=lambda: show_history(self))
        QShortcut("Ctrl+Shift+X", self, activated=self.cancel)
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Show and watched.isWidgetType() and watched.isWindow():
            self.cloak(watched)
        return False

    def cloak(self, window):
        """Keep a Kitewake window, dialogs and menus included, out of the screen stream, unless Settings > Companion
        lets the model see it. The drawings have a setting of their own."""
        seen = self.prefs["ink_seen"] if window is self.ink else self.prefs["self_seen"]
        affinity = 0 if seen else 0x11  # WDA_NONE or WDA_EXCLUDEFROMCAPTURE
        ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(window.winId()), affinity)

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

    def reveal(self):
        if self.wizard:
            self.wizard.showNormal()
            self.wizard.raise_()
            self.wizard.activateWindow()
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.ask.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self.seen()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self.seen()

    def seen(self):
        """However the panel came up (the tray, the taskbar, Alt+Tab), its activity shows the tip now, so no tray
        message says it again."""
        if self.isVisible() and not self.isMinimized():
            self.tip = ""

    def summon(self):
        """The user asked for the panel (tray, Open shortcut, launching it again): show it, and start Codex while
        they type. Kitewake's own reveals (Settings, the first-run window, after Drive) start nothing."""
        self.reveal()
        if not self.wizard:
            self.warm_planner()

    def warm_planner(self):
        """A request is on its way: start Codex for a ChatGPT planner while the user speaks or types it."""
        if not self.testing and not self.job and self.planner.startswith("chatgpt:"):
            Job.warm(self.planner)

    def answer_launches(self, name):
        """Come forward whenever Kitewake is launched again. The pipe carries nothing else."""
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.UserAccessOption)

        def launched():
            server.nextPendingConnection().deleteLater()
            self.summon()

        server.newConnection.connect(launched)
        server.listen(name)

    def load(self):
        theme(self.prefs["theme"])
        self.speaker = None  # Settings may have changed the reply voice, so the next reply makes one
        self.planner = self.prefs["model"]
        self.speech = self.prefs["speech"]
        if self.planner == DEMO and not local_speech.is_local(self.speech):
            self.speech = SPEECH[0]
        if not self.testing and self.prefs["hotkey"] and local_speech.is_local(self.speech):
            local_speech.preload(self.speech)
        self.decision = self.prefs["decision"]
        self.register_shortcuts()
        demo = self.planner == DEMO
        self.show_offer()
        if demo or self.group.checkedButton().property("mode") == "drive" and not self.prefs["drive"]:
            self.group.buttons()[0].setChecked(True)
        self.model.setText(
            "Offline demo  ·  Fixed script" if demo else self.planner + "  ·  " + self.decision + " decisions"
        )
        self.label_ask()
        self.show_activity(
            "Try demo runs a fixed sequence on a sample screen. Pick a real model for your own tasks."
            if demo
            else f"Pick a visible app for Private, or share the selected display. Task access: {self.prefs['task_access']}."
        )
        if self.library.unavailable:
            self.show_activity("Could not unlock your saved data. The file is preserved.")
        self.update_mode()
        self.busy(False)
        self.companion.configure(
            not self.testing and self.prefs["buddy"], self.prefs["follow"], self.prefs["companion_speed"]
        )
        for window in QApplication.topLevelWidgets():
            if window.isVisible():
                self.cloak(window)

    def register_shortcuts(self):
        """Take the global shortcuts from Windows. A shortcut another app holds is named busy."""
        for id in (TALK, OPEN, STOP):
            self.hotkeys.unregister(id)
        msg, talk = "Hold the mic", None
        self.talk_shortcut = ""  # held to speak an update, it is no takeover in Drive (Request.talk)
        if not self.testing:
            if self.prefs["hotkey"] and (shortcut := Shortcut.parse(self.prefs["binding"])):
                if self.hotkeys.register(TALK, shortcut, self.push_to_talk):
                    msg, talk = "Hold " + shortcut.text, shortcut.text
                    self.talk_shortcut = shortcut.text
                else:
                    msg = "Shortcut busy • Hold the mic"
            for id, key, act in (
                (OPEN, "open_binding", self.open_shortcut),
                (STOP, "stop_binding", self.stop_shortcut),
            ):
                if shortcut := Shortcut.parse(self.prefs[key]):
                    self.hotkeys.register(id, shortcut, act)
        self.tray.set_talk(talk)
        self.voice.setText(msg + "  ·  " + self.speech)
        self.mic.setToolTip(self.voice.text())

    def open_shortcut(self):
        """Bring Kitewake forward, but never in the middle of Drive: it would take the focus from the target.
        A paused Drive task is the user's until they resume it: the panel offers Resume."""
        if self.job and self.job.engine.req.mode == "drive" and not self.paused:
            return False
        self.summon()
        return True

    def stop_shortcut(self):
        if not self.job:
            return False
        self.cancel()
        return True

    def nativeEvent(self, kind, address):
        if self.hotkeys.handle(wintypes.MSG.from_address(int(address))):
            return True, 0
        return super().nativeEvent(kind, address)

    def push_to_talk(self):
        """Record a request, or an update for the task that runs (steer)."""
        if (self.job and not self.steerable()) or self.listening or self.wizard or QApplication.activeModalWidget():
            return False
        auto = self.prefs["autorun"]
        if not auto:
            self.reveal()
        self.talk(shortcut=auto)
        job = self.listening or self.job
        self.hotkeys.hold(
            TALK, lambda: (job is self.job or job is self.listening) and job.speech, lambda: self.release(shortcut=auto)
        )
        return True

    def configure(self, tab=None):
        if self.job or self.wizard:
            return
        for id in (TALK, OPEN, STOP):
            self.hotkeys.unregister(id)  # so Settings can record them
        dialog = Settings(self, self.prefs, self.library)
        if tab is not None:
            dialog.tabs.setCurrentIndex(tab)
        if dialog.exec():
            self.load()
        else:
            self.show_offer()  # Check and save stores a key before Settings closes
            self.register_shortcuts()
        dialog.deleteLater()
        if dialog.onboard:
            self.onboard(again=True)

    def launch(self, show=True):
        """What a launch shows: the first-run window until it is done, else the panel. show=False: the tray only."""
        first_run = self.onboarding_due()  # before pick_first_model, which saves a planner
        self.pick_first_model()
        # The daily check. It asks nothing while Personalize keeps it off, so the timer can always run.
        self.daily = QTimer(self)
        self.daily.timeout.connect(lambda: self.check_updates(daily=True))
        self.daily.start(3600_000)
        QTimer.singleShot(30_000, self, lambda: self.check_updates(daily=True))  # self: dropped if the panel goes
        if first_run:
            self.onboard()
        elif show:
            self.show()

    def open_settings(self):
        """Settings from the tray. The first-run window, while open, comes forward instead."""
        self.reveal()
        if not self.wizard:
            self.configure()

    def check_updates(self, daily=False):
        """Check for updates… in the tray menu, and the opt-in daily check.

        Kitewake asks GitHub nothing before one of these two: the daily check is off until Personalize turns
        it on, and then asks at most once a day.
        """
        now = time.time()
        if self.checking or (daily and not updates.due(self.prefs["updates"], self.prefs["update_checked"], now)):
            return
        self.checking = True
        self.prefs["update_checked"] = now
        Background(lambda: updates.look(VERSION), lambda answer: self.show_update(answer, daily), self)

    def show_update(self, answer, daily):
        """What the check found. The daily one only tells, and never interrupts."""
        self.checking = False
        found = answer.newer
        if daily and (not found or self.job or self.wizard or QApplication.activeModalWidget()):
            return
        box = QMessageBox(QMessageBox.Information, "Kitewake", "", QMessageBox.Close, self)
        page = None
        if found:
            box.setText(f"Kitewake {found.version} is available. You have {VERSION}.")
            box.setInformativeText("Kitewake does not install it. The release page has the installer.")
            page = box.addButton("Open release page", QMessageBox.AcceptRole)
        else:
            box.setText(answer.problem or f"Kitewake {VERSION} is the newest.")
        box.exec()
        if page is not None and box.clickedButton() is page:
            QDesktopServices.openUrl(QUrl(found.page))

    def onboarding_due(self):
        """True until the first run is done."""
        if not self.prefs["onboarding"] and self.prefs.stored("model"):
            self.prefs["onboarding"] = "done"  # installed before the first-run window existed
        return self.prefs["onboarding"] != "done"

    def onboard(self, again=False):
        """Show the first-run window in place of the panel. again: Run onboarding again, from the first page."""
        if self.job:
            return
        if not self.wizard:
            self.hide()
            self.wizard = Wizard(self, again)
            self.wizard.closed.connect(self.onboarded)
        self.reveal()

    def onboarded(self):
        wizard, self.wizard = self.wizard, None
        wizard.deleteLater()
        if not self.quitting:
            self.reveal()

    def practice(self, text):
        """The first run's practice: a dry run of an instant command on this screen, or the demo's sample."""
        self.group.buttons()[0].setChecked(True)
        self.update_mode()
        if self.planner != DEMO:
            self.ask.setText(text)
        self.submit()

    def show_offer(self):
        """The offer card, shown while the planner cannot work: the Demo model, or a missing key."""
        self.offer = choice.offer(self.planner, self.chatgpt)
        if self.offer:
            self.offer_note.setText(self.offer.note)
            self.offer_button.setText(self.offer.title)
            self.other_models.setVisible(self.offer.spec is not None)
        self.welcome.setVisible(self.offer is not None)

    def accept_offer(self):
        if self.offer.spec is None:
            self.configure(MODELS_TAB)
        else:
            self.use_model(self.offer.spec, picked=False)

    def use_model(self, spec, picked):
        self.prefs["model"] = spec
        self.prefs["model_picked"] = picked
        if spec != self.planner:
            self.load()

    def pick_first_model(self):
        """At launch, put a fresh install on the first planner that works on this PC. A planner the user chose stays.

        The Codex sign-in and Ollama's list are slow, so they run off the GUI thread, and only when they could
        improve the pick or the offer. Until they answer, a planner picked at an earlier launch stays.
        first_model_done follows once the pick is final.
        """
        fresh = not self.prefs.stored("model")
        picked = fresh or self.prefs["model_picked"]
        spec = choice.first(False, [])
        if fresh or (picked and not choice.may_improve(spec)):
            self.use_model(spec, picked=True)
        if (picked and choice.may_improve(spec)) or self.offer:
            Background(lambda: (choice.chatgpt_signed_in(), choice.ollama_models()), self.checked_this_pc, self)
        else:
            self.first_model_done.emit()

    def checked_this_pc(self, answers):
        self.chatgpt, pulled = answers
        idle = not self.job and not QApplication.activeModalWidget()
        if idle and self.prefs["model_picked"]:
            self.use_model(choice.first(self.chatgpt, pulled), picked=True)
        self.show_offer()
        self.first_model_done.emit()

    def update_elapsed(self):
        seconds = int(time.monotonic() - self.began)
        self.elapsed.setText(f"{seconds // 60}:{seconds % 60:02d}")
        # The row of the model's wait counts up with the pill, unless the user is selecting text in the activity.
        if self.thinking_row() != self.thinking_shown and not self.log.textCursor().hasSelection():
            self.draw_activity()

    def thinking_row(self):
        """The activity's last row while the running task waits for its model: the seconds so far, as the pill counts
        them. None otherwise."""
        if self.thinking_since is None:
            return None
        seconds = int(self.clock() - self.thinking_since)
        return "›  Thinking" + (f"   ·   {seconds} s" if seconds >= COUNT_AFTER else "")

    def update_scope(self):
        self.display.setVisible(self.planner != DEMO and not self.target.target() and self.mode != "background")

    def erase(self):
        self.ink.clear()
        self.clear_ink.hide()
        self.companion.forget()
        if self.job and hasattr(self.job.engine, "session"):
            self.job.post(self.job.engine.session.draw_event, {"kind": "cleared", "by": "user"})

    def insert_reply(self):
        """Type the last reply into the field the user was in: one line through the safety gate, in this mode."""
        if self.job or self.wizard or not self.last_answer:
            return
        target = self.target.target()
        req = Request(
            self.last_answer,
            self.planner,
            self.mode,
            target,
            decision=self.decision,
            screen="" if target else self.display.currentData(),
            speed=self.prefs["speed"].lower(),
            pointer=self.prefs["pointer"].lower(),
            confirmations=self.prefs["confirmations"],
            task_access=self.prefs["task_access"],
            insert=True,
        )
        try:
            if req.screen is None:
                raise ValueError("Choose an available display.")
            req.validate()
        except ValueError as exc:
            self.append(str(exc))
            return
        if self.mode != "background" and not self.testing:  # the reply goes to the app in front, never Kitewake
            self.restore_after_drive = True
            self.showMinimized()
        self.start(Job(req), "Inserting")

    def copy_reply(self):
        if self.last_answer:
            QApplication.clipboard().setText(self.last_answer)
            self.copy_answer.setText("Copied")

    def speak(self, text):
        self.last_answer = text
        self.copy_answer.setText("Copy reply")
        self.copy_answer.show()
        self.insert_answer.setVisible(self.planner != DEMO)
        if not self.prefs["speak"] or self.job.engine.req.live:
            return
        try:
            self.speaker = self.speaker or voices.speaker(self.prefs["voice"], self.prefs["voice_rate"])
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
            locked = b.property("mode") == "drive" and not self.prefs["drive"]
            b.setEnabled(not value and (not demo or b.isChecked()) and not locked)
            b.setToolTip("Enable Drive in Personalize" if locked else MODES[b.property("mode")])
        steer = self.steering = value and self.steerable()  # the ask box, Send and the mic take updates for it
        for w in (self.ask, self.run):
            w.setEnabled(not value or steer)
        self.settings.setEnabled(not value)
        self.paused = False  # a task starts running and ends unpaused
        self.resume_with = None
        self.resume.hide()
        self.label_ask(steer)
        self.mic.setEnabled(not value or steer or bool(self.job and self.job.speech))
        self.stop.setVisible(value)
        self.live.setVisible(not value and not demo)
        self.target.setVisible(not demo)
        self.target.setEnabled(not value)
        self.display.setEnabled(not value)
        self.welcome.setEnabled(not value)
        self.title.setText("Now" if value else "Activity")
        self.refresh_recent()
        self.tray.set_busy(value, listening=bool(value and self.job and self.job.speech))
        self.log.setAccessibleName("Task activity")
        self.display.setAccessibleName("Display to share")
        self.target.setAccessibleName("Private target app")

    def label_ask(self, steer=False):
        """The ask box and its button: a new task, the demo, or an update for the task that runs. A paused task
        takes the update and runs again in one press (submit)."""
        demo = self.planner == DEMO
        self.run.setText(("Send and resume" if self.paused else "Send") if steer else "Try demo" if demo else "Run")
        self.ask.setPlaceholderText(
            "Tell Kitewake what to change"
            if steer
            else "Try the sample task"
            if demo
            else "Ask Kitewake to do something"
        )

    def steerable(self):
        """A task runs that takes updates while it works (Session.steer): one the model plans, not a recording, the
        demo's fixed script, Live voice, an Insert or a routine replay."""
        if not self.job or self.job.speech:
            return False
        req = self.job.engine.req
        return req.model != DEMO and not req.live and not req.insert and not req.routine_only

    def talk(self, *, shortcut=False):
        if self.steerable() and not self.listening:
            self.listen_for_update(shortcut)
        elif not self.job and not self.wizard:
            self.warm_planner()
            self.dictation = Dictation(shortcut=shortcut)
            self.start(
                Job(
                    Request("Speech", language=self.prefs["language"], microphone=self.prefs["microphone"]),
                    self.speech,
                ),
                "Recording",
            )

    def listen_for_update(self, shortcut):
        """Push to talk while a task runs: record an update for it, beside the task's own job."""
        job = self.listening = Job(
            Request("Speech", language=self.prefs["language"], microphone=self.prefs["microphone"]), self.speech
        )
        self.listening_shortcut = shortcut
        job.update_for = self.job
        self.recordings.append(job)
        # Methods, never lambdas: PySide 6.12 keeps a job for ever once a signal of its own went to a lambda.
        job.event.connect(self.heard_update)
        job.finished.connect(self.update_recorded)
        job.start()

    def heard_update(self, kind, data):
        """What the update's recording says. With "Submit dictation" on, its transcript goes to the task at once;
        otherwise it waits in the ask box for Send. It never starts a task of its own."""
        if self.job is not self.sender().update_for:
            return  # the task ended first: complete() said so
        if kind == "transcript":
            if not (self.prefs["autorun"] and self.steer(data)):
                self.ask.setText(data)
                self.append("Review your update and press Enter to send it.")
        elif kind == "error":
            self.append(data["message"])
        elif kind in ("notice", "advice"):
            self.append(data)

    def update_recorded(self):
        job = self.sender()
        self.recordings.remove(job)
        if self.listening is job:
            self.listening = None
        job.deleteLater()

    def release(self, *, shortcut=False):
        if self.listening:
            if self.listening_shortcut == shortcut and not self.listening.release.is_set():
                self.listening.finish_recording()
            return
        if self.dictation.shortcut != shortcut:
            return
        if self.job and self.job.speech and not self.job.release.is_set():
            if shortcut:
                with contextlib.suppress(pywintypes.error, OSError):
                    self.dictation.point = win32api.GetCursorPos()
            self.job.finish_recording()
            if not self.job.cancelled.is_set():  # a stopped recording is not transcribed
                self.show_status(self.job, "Transcribing")  # now, not once the recording thread gets to it

    def steer(self, text):
        """Send an update to the task that runs, typed (Send) or spoken. It changes what the task does, never how
        it runs: the request keeps its mode, app, scope and safety settings (Desktop.steer)."""
        text = text.strip()
        if not text or not self.steerable():
            return False
        if not self.job.post(self.job.engine.steer, text):
            self.append("The task is still starting, so your update was not sent. Send it again in a moment.")
            return False
        return True

    def show_steer(self, job, data):
        """The task's answer to an update. The activity, and so History, keeps it; the pill only says it arrived,
        never its words, which are on screen. Not taken: why, and its words wait in the ask box."""
        resumes = self.resume_with == data["text"]
        if resumes:  # any other answer is a spoken update's: the typed one still resumes the task when it is taken
            self.resume_with = None
        if "error" in data:
            self.append(data["error"])
            if not self.ask.text():
                self.ask.setText(data["text"])
            return
        waits = data["paused"] and not resumes and self.resume_with is None
        self.append("Your update: " + data["text"] + ("  ·  it applies when you resume" if waits else ""))
        self.companion.notice(GOT_UPDATE)
        if resumes:
            self.resume_task()

    def submit(self, live=False, routine=False, *, point=None):
        if self.job:
            if self.steer(self.ask.text()):
                # Paused: Send and resume. The task resumes once it took the update, so never without it.
                self.resume_with = self.ask.text().strip() if self.paused else None
                self.ask.clear()
            return
        if self.wizard:
            return
        demo = self.planner == DEMO
        text = self.ask.text().strip() or ("Try Kitewake" if demo else "")
        target = "" if demo else self.target.target()
        req = Request(
            text,
            self.planner,
            self.mode,
            target,
            self.prefs["live"] if live else "",
            "local" if demo else self.decision,
            screen="" if demo or target else self.display.currentData(),
            memory="" if demo else self.library.memory(target, self.prefs["recall"]),
            routines=tuple(self.library.routines) if not demo else (),
            drawing=not demo and self.prefs["draw"],
            language=self.prefs["language"],
            microphone=self.prefs["microphone"],
            routine_only=routine,
            point=point,
            chatgpt_speed=self.prefs["chatgpt_speed"].lower(),
            speed=self.prefs["speed"].lower(),
            pointer=self.prefs["pointer"].lower(),
            # Only a task that takes updates (steerable), and only when a spoken one is sent without the panel: to
            # review it, push to talk brings the panel forward, so there the shortcut takes over and pauses as before.
            talk=self.talk_shortcut if self.prefs["autorun"] and not (demo or live or routine) else "",
            confirmations=self.prefs["confirmations"],
            task_access=self.prefs["task_access"],
        )
        try:
            if req.screen is None:
                raise ValueError("Choose an available display.")
            if req.mode == "drive" and not self.prefs["drive"]:
                raise ValueError("Enable Drive in Personalize first.")
            req.validate()
        except ValueError as exc:
            self.show_activity(str(exc))
            if point is not None:
                self.reveal()
            return
        if self.mode == "drive" and not self.testing:
            self.restore_after_drive = point is None
            if self.isVisible() and not self.isMinimized():
                self.showMinimized()
        self.remember_task(req)
        self.start(Job(req), "Starting" if demo else "Permission")

    def remember_task(self, req):
        """Memory keeps the tasks the user asks for, after this one's request was built: it carries the earlier ones."""
        if self.prefs["recall"] and req.model != DEMO and not req.live and not req.routine_only:
            if not self.library.unavailable:
                recall.record(self.library.recall, req.text)
                with contextlib.suppress(Exception):  # kept for this session when the library cannot be written
                    self.library.save()

    def start(self, job, status):
        self.erase()
        drive = not job.speech and job.engine.req.mode == "drive"
        self.ink.set_clickable(not drive)
        self.companion.begin(State.LISTENING if job.speech else State.STARTING, stoppable=not drive)
        self.candidate = None
        if not job.engine.req.insert:  # an Insert keeps the reply it types
            self.last_answer = ""
            self.copy_answer.hide()
        self.insert_answer.hide()
        self.save_plan.hide()
        self.steps = {}
        self.live_task = bool(not job.speech and job.engine.req.live)  # Live voice listens: its labels stand
        self.starting = not job.speech  # until the brain says what the task does (show_label)
        self.thinking_since = None  # the user may still be asked to allow it: the wait for the model starts later
        self.began = time.monotonic()
        self.started_at = time.time()
        self.timer.start(500)
        self.update_elapsed()
        self.job = job
        if self.steerable():
            self.ask.clear()  # the box takes updates for this task now; complete() gives the request back
        self.busy(True)
        self.status.setStyleSheet("")
        self.status.setText("●  " + status)
        self.show_activity(
            "Listening…" if job.speech else ("Live voice" if job.engine.req.live else job.engine.req.text)
        )
        job.event.connect(self.event_received)
        job.finished.connect(self.complete)
        job.start()

    def append(self, text):
        self.activity.append(text)
        self.draw_activity()

    def show_activity(self, *entries):
        """Replace what the activity area shows: plain messages, and the steps of the running task."""
        self.activity = list(entries)
        self.draw_activity()

    def step_text(self, step):
        if not step.line:  # its confirmation is open, so the brain has not sent the line yet
            return f"›  Waiting for you   ·   in {step.left} s"
        return "›  " + step.line + (f"   ·   {pace(step.total)}" if step.total else "")

    def draw_activity(self):
        """Draw the whole activity area. A step is drawn again when its clocks or its countdown arrive."""
        bar = self.log.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 2
        where = bar.value()
        lines = [entry if isinstance(entry, str) else self.step_text(entry) for entry in self.activity]
        self.thinking_shown = self.thinking_row()
        self.log.setPlainText("\n".join(lines + ([self.thinking_shown] if self.thinking_shown else [])))
        bar.setValue(bar.maximum() if at_end else where)  # never scroll away from what is being read

    def refresh_recent(self):
        """The last three tasks under the activity area: result, how long each took, and how long ago."""

        def drop(item):
            """Off the panel now, not when the event loop next runs: a kept widget draws over the one below."""
            if widget := item.widget():
                widget.setParent(None)
                widget.deleteLater()
            elif line := item.layout():
                while (cell := line.takeAt(0)) is not None:
                    drop(cell)
                line.deleteLater()

        while (old := self.recent.takeAt(0)) is not None:
            drop(old)
        if not self.history:
            self.recent.addWidget(note("Nothing yet. Ask for something above.", "small"))
            return
        now = time.time()
        for task in self.history[:3]:
            line = QHBoxLayout()
            line.setSpacing(7)
            for text, kind, stretch in (
                (task.result, "small", 0),
                (shorten(task.request or "Live voice"), "muted", 1),
                (duration(task.seconds) if task.seconds else "", "small", 0),
                (age(task.started, now), "small", 0),
            ):
                label = note(text, kind)
                label.setWordWrap(False)
                line.addWidget(label, stretch)
            self.recent.addLayout(line)

    def event_received(self, kind, data):
        job = self.job
        if job and not job.cancelled.is_set() and (handle := self.EVENTS.get(kind)):
            handle(self, job, data)

    def show_status(self, job, status):
        self.status.setText("●  " + status)
        if job.speech and status == "Transcribing":  # a release, or a recording that stopped by itself
            self.companion.set_state(State.TRANSCRIBING)
        elif status == ASKING:
            self.companion.set_state(State.WAITING)

    def show_label(self, job, data):
        if data["label"] == "Listening" and not self.live_task:
            # What the brain says once a typed or spoken task is allowed, before it plans, and again after it ends:
            # the task listens to nothing. It starts, or its result is on the way (complete).
            if self.starting:
                self.status.setText("●  " + State.STARTING.value)
                self.companion.set_state(State.STARTING)
            return
        self.starting = False
        paused = data.get("paused", False)  # the user took over; a stop's "Paused" is not this (Desktop.send)
        if paused and not self.paused:
            self.append(PAUSED_NOTE)
            for box in self.questions:
                box.reject()  # the line it asks about does not run once the user has control
            if not self.companion.enabled and not self.testing and (not self.isVisible() or self.isMinimized()):
                # No pill and no panel on screen: the user would not know the task waits for them.
                self.tray.showMessage("Kitewake", "Paused: you have control. Open Kitewake to resume or stop it.")
        elif self.paused and data["label"] == "Resuming":
            self.append("Resumed")
        self.paused = paused
        self.resume.setVisible(paused)
        self.label_ask(self.steering)
        self.status.setText("●  " + data["label"])
        self.companion.set_label(data["label"], paused, step=len(self.steps) + 1)  # the next row of the activity
        thinking = data["label"] == "Thinking" and not paused and not self.live_task
        if thinking != (self.thinking_since is not None):
            self.thinking_since = self.clock() if thinking else None
            self.draw_activity()

    def resume_task(self):
        """Resume, on the pill or the panel: hand the paused task back. The brain says Resuming, then Thinking."""
        if self.job and self.paused:
            if self.job.engine.req.mode == "drive" and self.isVisible() and not self.isMinimized():
                # Drive acts on the screen and the panel is hidden from its frames: never leave it in the way.
                self.restore_after_drive = True
                self.showMinimized()
            self.job.post(self.job.engine.resume)

    def review_transcript(self, job, text):
        if not job.speech or self.sender() not in (None, job):
            return
        self.dictation.text = text
        self.ask.setText(text)
        self.show_activity("Transcribed" if self.prefs["autorun"] else "Review your transcript and press Enter to run.")
        if self.runs_dictation():
            self.companion.set_state(State.STARTING)  # the request runs as soon as the recording's thread ends

    def runs_dictation(self):
        """The dictation's transcript runs as a task on its own when the recording ends (complete)."""
        voice = self.dictation
        return bool(self.prefs["autorun"] and voice.text and not (voice.shortcut and voice.point is None))

    def say(self, job, data):
        self.append(data["text"])
        self.speak(data["text"])

    def copy_screenshot(self, job, data):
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

                box.setIconPixmap(QPixmap.fromImage(png).scaled(260, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation))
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

    def draw(self, job, data, cmd):
        """Paint a Guide drawing. A desktop.draw command carries it in cmd and waits for the result."""
        drawing = cmd["drawing"] if cmd else data
        ok = False
        try:
            if job.engine.req.drawing:
                ok = self.ink.draw(
                    data.get("desktop_region"), drawing["shape"], drawing["params"], data.get("ttl_ms", 6000) / 1000
                )
                self.clear_ink.setVisible(bool(self.ink.marks))
                if drawing["shape"] == "clear":
                    self.companion.forget()
                if ok and self.planner != DEMO:  # the kite goes to see it too
                    region = data.get("desktop_region")
                    self.companion.visit(region_point(region, anchor(drawing["shape"], drawing["params"], region)))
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

    def show_error(self, job, data):
        self.append(data["message"])

    def show_notice(self, job, text):
        """A line about this recording: its speed, or the microphone or speech service was not the one you chose."""
        self.append(text)
        if job.speech and self.dictation.text:  # said after the transcript, so never a passing microphone warning
            self.dictation.notes.append(text)

    def show_advice(self, job, text):
        """A tip about this recording, once a session. A hidden panel's tray says it with the task's result, after
        the task, so it never covers the screen a task is working on."""
        self.show_notice(job, text)
        if not self.isVisible() or self.isMinimized():
            self.tip = text

    def confirm(self, job, data):
        box = QMessageBox(QMessageBox.Warning, "Kitewake • Confirm action", "", QMessageBox.Yes | QMessageBox.No)
        box.setTextFormat(Qt.PlainText)
        box.setText("Allow this action once?\n\n" + data["summary"])
        box.setDefaultButton(QMessageBox.No)
        box.setWindowFlag(Qt.WindowStaysOnTopHint)
        yes = box.button(QMessageBox.Yes)
        yes.setText("Yes")  # no "&Yes" mnemonic: a "y" typed while the box opens must not approve
        OnlyTheUser(yes)
        self.questions.append(box)
        step = self.step_for(data["cmd_id"])
        since = time.monotonic()
        # Seconds; not choosing Yes in time refuses (Settings > Safety). The count is the step's own, so a
        # second confirmation opening over this one never shortens it.
        step.left = self.prefs["countdown"]

        def tick():
            box.setInformativeText(f"Kitewake does not do it unless you choose Yes within {step.left} s.")
            self.draw_activity()
            step.left -= 1
            if step.left < 0:
                box.reject()

        timer = QTimer(box)
        timer.timeout.connect(tick)
        tick()
        timer.start(1000)
        approved = box.exec() == QMessageBox.Yes
        box.deleteLater()  # tick holds the box and its timer calls tick: an answered box would count on for ever
        step.waited = (time.monotonic() - since) * 1000
        if not approved:  # the action never ran, so it is no action of this task
            self.steps.pop(data["cmd_id"], None)
            self.activity = [entry for entry in self.activity if entry is not step]
        self.draw_activity()
        self.questions.remove(box)
        if self.job is job and not job.cancelled.is_set():
            job.post(job.engine.session.resolve, data["confirm_id"], approved)

    def step_for(self, cmd_id):
        """The timeline row for one command. A confirmation opens the row before the command line arrives."""
        step = self.steps.get(cmd_id)
        if step is None:
            step = self.steps[cmd_id] = Step()
            self.activity.append(step)
        return step

    def show_commands(self, job, data):
        self.thinking_since = None  # its step's row and clocks say how long the model took
        for cmd in data["cmds"]:
            self.step_for(cmd["cmd_id"]).line = safe_line(cmd["line"])
            if text := narrate(cmd):  # the next label the brain sends (Thinking, Waiting for you) replaces it
                self.companion.set_state(State.WORKING, "Dry run: " + text if cmd.get("mode") == "dry-run" else text)
                if self.mode == "drive" and not self.told_take_over and self.companion.enabled:  # locked while it runs
                    self.told_take_over = True  # the first time Drive acts: how to get the computer back
                    self.companion.notice(TAKE_OVER)
            if self.planner != DEMO:  # the Demo's targets are on its sample screen
                point = region_point(data.get("desktop_region"), cmd.get("target"))
                if (label := pointing(cmd)) is None:
                    self.companion.fly(point)
                else:  # a Guide point: shown in turn with the drawings, its label beside the kite
                    self.companion.visit(point, label)
        self.draw_activity()

    def show_clocks(self, job, data):
        """The six clocks for one command. The brain sends them again when the app response or feedback lands.

        A command the panel never showed (a screenshot, a drawing, one the gate blocked) is no row of its own.
        """
        if step := self.steps.get(data["cmd_id"]):
            step.ms = [data.get(field) for _, field in CLOCKS]
            self.draw_activity()

    def update_task(self, job, data):
        if data.get("routine"):
            self.candidate = data["routine"]
        if data["notes"]:
            self.append(data["notes"][-1])

    def live_transcript(self, job, data):
        if data["final"]:
            self.append(data["text"])

    def live_state(self, job, data):
        if data.get("error"):
            self.append(data["error"])
        self.status.setText("●  Live" if data["on"] else "●  Stopped")

    EVENTS = {
        "status": show_status,
        "computer.label.updated": show_label,
        "transcript": review_transcript,
        "say": say,
        "desktop.copy": copy_screenshot,
        "desktop.draw": lambda self, job, data: self.draw(job, data, data["cmds"][0]),
        "ink.draw": lambda self, job, data: self.draw(job, data, None),
        "error": show_error,
        "notice": show_notice,
        "advice": show_advice,
        "confirm.request": confirm,
        "computer.commands": show_commands,
        "clock.report": show_clocks,
        "task.updated": update_task,
        "steer": show_steer,
        "live.transcript": live_transcript,
        "live.state": live_state,
    }

    def cancel(self):
        self.erase()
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
        took_updates = self.steerable()  # its start cleared the ask box for updates
        job, self.job = self.job, None
        if self.listening:
            self.listening.stop()  # an update still being spoken has no task to go to
            self.listening = None
            self.append("The task ended before your spoken update was sent.")
        voice, self.dictation = self.dictation, Dictation()
        autorun = (
            job.speech
            and job.result == "Ready"
            and not job.cancelled.is_set()
            and self.prefs["autorun"]
            and voice.text
            and voice.text == self.ask.text()
        )
        self.timer.stop()
        self.thinking_since = None
        self.update_elapsed()
        if self.thinking_shown:  # even over a selection: History keeps the activity without the row still counting
            self.draw_activity()
        if job.result != "Done":
            self.erase()
        for box in self.questions:
            box.reject()
        self.busy(False)
        self.ink.set_clickable(True)
        located = not (autorun and voice.shortcut and voice.point is None)
        if not (autorun and located):  # a dictation that runs keeps its Thinking pill, never hidden in between
            self.companion.end(job.result)
        self.status.setText("●  " + job.result)
        if job.result == "Failed":
            self.status.setStyleSheet("background:#ffe2d9;color:#962b10")
        else:
            self.status.setStyleSheet("")
        if job.engine.req.insert:
            dry = job.engine.req.mode == "dry-run"
            done = "Dry run: planned, nothing typed" if dry else "Inserted"
            self.append(done if job.result == "Done" else "Insert did not run")
            self.insert_answer.setVisible(bool(self.last_answer))
        elif not job.speech:
            self.history.insert(
                0,
                Task(
                    at=datetime.fromtimestamp(self.started_at).strftime("%d %b %H:%M"),
                    result=job.result,
                    log=self.log.toPlainText()[:20000],
                    request=job.engine.req.text,
                    mode=job.engine.req.mode,
                    started=self.started_at,
                    seconds=time.monotonic() - self.began,
                    steps=list(self.steps.values()),
                ),
            )
            del self.history[50:]
            self.refresh_recent()
            if self.library.remember:
                self.persist()
            self.save_plan.setVisible(bool(self.candidate and job.result == "Done"))
            if job.result == "Done" and job.engine.req.routine_only:
                self.ask.setText(job.engine.req.text)
            elif job.result == "Done" and not took_updates:
                self.ask.clear()
            elif job.result != "Done" and took_updates and not self.ask.text():
                self.ask.setText(job.engine.req.text)  # not done: the request is back for another try
        if self.isActiveWindow():
            self.ask.setFocus()
        hidden = not self.isVisible() or self.isMinimized()
        tip = ""
        if not autorun:  # no task goes on to carry the tip: say it now or never
            tip, self.tip = self.tip, ""
        if hidden and not self.testing and not self.restore_after_drive and not autorun:
            message = f"{job.result}. {tip}" if tip else job.result
            self.tray.showMessage("Kitewake", message, QSystemTrayIcon.Information, 8000 if tip else 2500)
        job.deleteLater()
        if self.quitting:
            QApplication.quit()
        elif not located:
            self.append("Could not locate your cursor. Review the request before running it.")
            self.reveal()
        elif autorun:
            # Submit this recording before another UI event can replace the text or change the target.
            self.submit(point=voice.point)
            if not self.job:  # it could not start, and the activity says why
                self.companion.end(job.result)
            for note in voice.notes:  # the task's activity, or the reason it could not start, replaced the recording's
                self.append(note)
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
        if self.wizard:
            self.wizard.close()  # stops its first look before the app goes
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
    app.aboutToQuit.connect(Job.shutdown)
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

        if getattr(sys, "frozen", False):
            import onnx_asr  # noqa: F401

            if not local_speech.runtime_available():
                return 1
        for spec in MODELS:
            get_provider(spec, Config())
        panel.submit()

        def check():
            ok = (
                panel.windowTitle() == panel.tray.toolTip() == "Kitewake"
                and panel.history
                and panel.history[0].result == "Done"
                and "click 640" in panel.log.toPlainText()
            )
            app.exit(0 if ok else 1)

        panel.job.finished.connect(check)
    else:
        logs.start()  # not under --self-test and not in tests: those leave the log closed or in a tmp directory
        logs.log.info("Kitewake %s started", VERSION)
        panel.answer_launches(instance)
        startup.refresh()
        panel.launch(show=startup.TRAY not in sys.argv)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
