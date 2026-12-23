"""The first-run window: Agent, Permissions and Voice, then an optional practice run.

onboarding.Flow holds the order and the gates; this module draws one page at a time. The Agent and Voice
pages are the Settings tabs of the same name, so a choice made here is the one Settings shows.
"""

import os

import accounts
import onboarding
from engine import DEMO, Request
from job import Job
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from freefall import first_model
from settings.models import Models
from settings.voice import Voice
from widgets import button, free_later, kite, note

FIRST_LOOK = "scroll down"  # an instant command: the Demo brain runs it on its sample screen, no model and no key
CONTROL = (
    "Kitewake clicks and types in the apps you run. Windows keeps apps run as administrator out of reach "
    "unless Kitewake runs as administrator too."
)
SCREEN = "Kitewake asks before each task by default. You can change task access in Settings > Safety."


class Wizard(QWidget):
    """One first run, or Run onboarding again from Settings > Setup. Not modal: the tray stays usable."""

    closed = Signal()
    deleteLater = free_later

    def __init__(self, panel, again=False):
        super().__init__(None, Qt.Window)
        self.panel, self.prefs = panel, panel.prefs
        self.again = again  # started from Settings: the first run's resume page is not touched
        self.job = None
        self.look_text = ""  # the first look's progress or result, kept when the Agent page is drawn again
        self.page = None
        self.setWindowTitle("Welcome to Kitewake")
        self.setMinimumSize(520, 560)
        self.resize(580, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 16)
        layout.setSpacing(10)
        header = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(kite(50))
        mark.setScaledContents(True)
        mark.setFixedSize(25, 25)
        header.addWidget(mark)
        header.addWidget(note("Kitewake", "brand"))
        header.addStretch()
        self.position = note("", "small")
        header.addWidget(self.position)
        layout.addLayout(header)
        steps = QHBoxLayout()
        self.tabs = [note(f"{i}  {name}", "small") for i, name in enumerate(onboarding.TABS, 1)]
        for tab in self.tabs:
            steps.addWidget(tab)
        steps.addStretch()
        layout.addLayout(steps)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self.scroll, 1)
        footer = QHBoxLayout()
        self.back_button = button("Back", self.back, "normal")
        self.skip_button = button("Skip", self.skip)
        self.primary = button("Continue", self.forward, "run")
        footer.addWidget(self.back_button)
        footer.addStretch()
        footer.addWidget(self.skip_button)
        footer.addWidget(self.primary)
        layout.addLayout(footer)
        panel.first_model_done.connect(self.picked)
        self.flow = onboarding.Flow() if again else onboarding.Flow.resume(self.prefs["onboarding"], self.facts())
        self.show_page()

    def facts(self):
        names = onboarding.recipients(self.prefs).names
        return onboarding.Facts(
            onboarding.Consent.load(self.prefs["consent"]).covers(names), onboarding.microphone_allowed()
        )

    # Pages

    def show_page(self):
        step = self.flow.step
        if not self.again and self.prefs["onboarding"] != "done":
            self.prefs["onboarding"] = step.key  # a relaunch resumes here
        self.position.setText(self.flow.position)
        for number, tab in enumerate(self.tabs, 1):
            tab.setStyleSheet("color:#eb481e; font-weight:650" if step.tab == number else "")
        self.page = QWidget()
        self.body = QVBoxLayout(self.page)
        self.body.setContentsMargins(0, 4, 6, 4)
        self.body.setSpacing(10)
        heading, draw = PAGES[step]
        if heading:
            self.body.addWidget(note(heading, "brand"))
        draw(self)
        self.body.addStretch()
        self.scroll.setWidget(self.page)  # deletes the previous page
        self.update_buttons()

    def update_buttons(self):
        f, flow = self.facts(), self.flow
        self.back_button.setEnabled(flow.can_go_back)
        self.skip_button.setVisible(flow.can_skip)
        stale = flow.step > onboarding.Step.SHARE and not f.consent_covered
        if stale:
            self.primary.setText("Review what is sent")
        else:
            self.primary.setText(
                {onboarding.Step.SHARE: "I understand", onboarding.Step.PRACTICE: "Done"}.get(flow.step, "Continue")
            )
        self.primary.setEnabled(stale or flow.step != onboarding.Step.PRACTICE or flow.can_finish(f))

    def tab(self, tab):
        """A Settings tab as this page's body, under its own heading."""
        tab.form.setContentsMargins(0, 0, 0, 0)
        self.body.addWidget(tab)
        return tab

    def agent_page(self):
        self.models = self.tab(Models(self.prefs, self.panel.library))
        self.built_model = self.models.model.currentText()
        offer = self.panel.offer
        if offer and offer.spec:
            self.body.addWidget(note(offer.note))
            self.body.addWidget(
                button(offer.title, lambda: self.models.model.setCurrentText(offer.spec), "normal"), 0, Qt.AlignLeft
            )
        for agent in accounts.installed():
            self.body.addWidget(note(agent.line))
            add_key = button(agent.button, lambda checked=False, vendor=agent.vendor: self.add_key(vendor), "normal")
            self.body.addWidget(add_key, 0, Qt.AlignLeft)
        self.body.addWidget(note("See it work first", "heading"))
        self.body.addWidget(
            note(
                f"Kitewake runs “{FIRST_LOOK}” on a sample screen with the offline Demo model. It plans the "
                "scroll and shows it, and nothing leaves this PC."
            )
        )
        self.look_button = button("Show me", self.look, "normal")
        self.body.addWidget(self.look_button, 0, Qt.AlignLeft)
        self.looked = note("")
        self.body.addWidget(self.looked)
        self.show_look()

    def add_key(self, vendor):
        """The planner of the vendor whose key works, with the key field ready for it."""
        self.models.model.setCurrentText(f"{vendor}:{first_model.default_model(vendor)}")
        self.models.key.secret.setFocus()

    def share_page(self):
        r = onboarding.recipients(self.prefs)
        self.shown = r.names  # "I understand" accepts these, and only these
        for line in onboarding.disclosure(r):
            self.body.addWidget(note(line))
        if new := onboarding.new_line(onboarding.Consent.load(self.prefs["consent"]), r.names):
            self.body.addWidget(note(new, "heading"))

    def permissions_page(self):
        self.microphone = onboarding.microphone_allowed()
        self.body.addWidget(note("Microphone", "heading"))
        if self.microphone:
            self.body.addWidget(note("On. Hold to talk and Live voice can hear you."))
        else:
            self.body.addWidget(
                note(
                    "Off. Turn on Microphone access and Let desktop apps access your microphone, then come back. "
                    "You can skip this and type your tasks."
                )
            )
            self.body.addWidget(
                button("Open microphone settings", lambda: os.startfile("ms-settings:privacy-microphone"), "normal"),
                0,
                Qt.AlignLeft,
            )
        self.body.addWidget(note("Screen", "heading"))
        self.body.addWidget(note(SCREEN))
        self.body.addWidget(note("Control", "heading"))
        self.body.addWidget(note(CONTROL))

    def voice_page(self):
        self.voice = self.tab(Voice(self.prefs, self.panel.library))

    def practice_page(self):
        demo = self.prefs["model"] == DEMO
        self.body.addWidget(
            note(
                "Try the demo on its sample screen. Pick a real model in Settings when you want Kitewake on your own apps."
                if demo
                else f"Try a dry run on your own screen: Kitewake plans “{FIRST_LOOK}” and shows it, without "
                "scrolling. It asks before it looks at your screen."
            )
        )
        self.body.addWidget(
            button("Finish and try the demo" if demo else f"Finish and try “{FIRST_LOOK}”", self.practice, "normal"),
            0,
            Qt.AlignLeft,
        )
        self.body.addWidget(note("Press Esc twice to stop any task. Kitewake waits in the tray.", "small"))

    # Moves

    def save(self, tab):
        """Store a Settings tab shown on this page. False keeps the page, after saying why."""
        if error := tab.validate():
            QMessageBox.warning(self, "Kitewake", error)
            return False
        if not tab.save():
            return False
        self.panel.load()
        return True

    def forward(self):
        f = self.facts()
        if self.flow.review(f):
            return self.show_page()
        step = self.flow.step
        if (
            step == onboarding.Step.AGENT
            and not self.save(self.models)
            or step == onboarding.Step.VOICE
            and not self.save(self.voice)
        ):
            return None
        if step == onboarding.Step.SHARE:
            self.prefs["consent"] = onboarding.Consent.load(self.prefs["consent"]).accept(self.shown).stored
        f = self.facts()
        if self.flow.next(f) or self.flow.review(f):
            return self.finish() if self.flow.finished else self.show_page()
        return None

    def back(self):
        if self.flow.back():
            self.show_page()

    def skip(self):
        f = self.facts()
        if self.flow.skip(f) or self.flow.review(f):
            self.show_page()

    def picked(self):
        """The launch's first-model checks answered, and may have changed the planner.

        An untouched planner box follows the pick. The disclosure is drawn again for whoever receives data now,
        and a later page offers to review it when the consent no longer covers them."""
        step = self.flow.step
        if step == onboarding.Step.SHARE:
            return self.show_page()
        if step != onboarding.Step.AGENT:
            return self.update_buttons()
        if self.models.model.currentText() != self.built_model:
            return None
        if self.models.key.secret.text():
            self.models.model.setCurrentText(self.prefs["model"])  # keeps the pasted key
            self.built_model = self.prefs["model"]
        else:
            self.show_page()  # the pick, and the offer the checks found
        return None

    def practice(self):
        if self.flow.may_send(self.facts()) and self.flow.next(self.facts()):
            self.finish(practice=True)
        else:
            self.update_buttons()

    def finish(self, practice=False):
        self.prefs["onboarding"] = "done"
        self.close()
        if practice:
            self.panel.practice(FIRST_LOOK)

    # The first look

    def look(self):
        if self.job:
            return
        self.look_text = "Planning on the sample screen…"
        self.lines = []
        self.job = Job(Request(FIRST_LOOK))
        self.job.event.connect(self.look_event)
        self.job.finished.connect(self.looked_done)
        self.job.start()
        self.show_look()

    def show_look(self):
        self.look_button.setEnabled(self.job is None)
        self.looked.setText(self.look_text)
        self.looked.setVisible(bool(self.look_text))

    def look_event(self, kind, data):
        if kind == "computer.commands":
            self.lines += ["›  " + cmd["line"] for cmd in data["cmds"] if not cmd["line"].startswith(("say", "done"))]
        elif kind == "task.updated" and data["notes"]:
            self.lines.append(data["notes"][-1])

    def looked_done(self):
        job, self.job = self.job, None
        if job.result == "Done":
            self.look_text = "\n".join(
                [*self.lines, "That is a dry run: the plan, shown, with nothing scrolled or sent."]
            )
        else:
            self.look_text = "The first look did not finish. Try it again, or continue."
        job.deleteLater()
        if self.flow.step == onboarding.Step.AGENT:
            self.show_look()

    def changeEvent(self, event):
        # Back from Windows Settings: show a microphone switch turned on there.
        if (
            event.type() == QEvent.ActivationChange
            and self.isActiveWindow()
            and self.flow.step == onboarding.Step.PERMISSIONS
        ):
            if onboarding.microphone_allowed() != self.microphone:
                self.show_page()
        super().changeEvent(event)

    def closeEvent(self, event):
        if self.job:
            self.job.stop()
            self.job.wait()  # the Demo session closes within a few seconds; a running QThread must not be freed
        self.closed.emit()
        super().closeEvent(event)


# Each page's heading and how it is drawn. The Agent and Voice tabs bring their own heading.
PAGES = {
    onboarding.Step.AGENT: (None, Wizard.agent_page),
    onboarding.Step.SHARE: ("What is sent, and to whom", Wizard.share_page),
    onboarding.Step.PERMISSIONS: ("What Windows lets Kitewake do", Wizard.permissions_page),
    onboarding.Step.VOICE: (None, Wizard.voice_page),
    onboarding.Step.PRACTICE: ("Try it", Wizard.practice_page),
}
