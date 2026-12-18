"""Panel layout at the display scales Windows offers. Each scale runs in its own offscreen process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

MODE_BUTTONS_FIT = """
import sys

sys.path.insert(0, sys.argv[1])
import pywintypes
import win32cred
from PySide6.QtGui import QFontInfo


def missing(*args):
    raise pywintypes.error(1168, "CredRead", "Element not found.")


win32cred.CredRead = missing  # no saved keys, and no read of the real Credential Manager
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionButton

app = QApplication([])
from main import Panel
from widgets import STYLE

app.setStyle("Fusion")
app.setStyleSheet(STYLE)
panel = Panel(testing=True)
assert panel.devicePixelRatioF() == float(sys.argv[2])
panel.resize(panel.minimumWidth(), panel.height())
panel.show()
for button in panel.group.buttons():
    button.setChecked(True)  # the checked button draws a border, so it has the least room
    app.processEvents()
    option = QStyleOptionButton()
    button.initStyleOption(option)
    room = button.style().subElementRect(QStyle.SE_PushButtonContents, option, button).width()
    assert QFontInfo(button.font()).family() == "Segoe UI"
    assert room >= button.fontMetrics().horizontalAdvance(button.text()), (button.text(), room)
"""


WIZARD_FITS = """
import sys

sys.path.insert(0, sys.argv[1])
import onboarding
import pywintypes
import win32cred


def missing(*args):
    raise pywintypes.error(1168, "CredRead", "Element not found.")


win32cred.CredRead = missing
onboarding.microphone_allowed = lambda: False  # the permissions page with its button
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionButton

app = QApplication([])
from main import Panel
from widgets import STYLE

app.setStyle("Fusion")
app.setStyleSheet(STYLE)
panel = Panel(testing=True)
panel.onboard()
w = panel.wizard
w.resize(w.minimumSize())
for step in onboarding.Step:
    w.flow = onboarding.Flow.walked(step)
    w.show_page()
    app.processEvents()
    assert not w.scroll.horizontalScrollBar().isVisible(), step
    for button in w.findChildren(QPushButton):
        if button.isVisibleTo(w):
            option = QStyleOptionButton()
            button.initStyleOption(option)
            room = button.style().subElementRect(QStyle.SE_PushButtonContents, option, button).width()
            assert room >= button.fontMetrics().horizontalAdvance(button.text()), (step, button.text(), room)
"""


SETTINGS_TABS_FIT = """
import sys

sys.path.insert(0, sys.argv[1])
import pywintypes
import win32cred


def missing(*args):
    raise pywintypes.error(1168, "CredRead", "Element not found.")


win32cred.CredRead = missing
from PySide6.QtWidgets import QApplication

app = QApplication([])
from main import Panel
from settings import Settings
from widgets import STYLE

app.setStyle("Fusion")
app.setStyleSheet(STYLE)
panel = Panel(testing=True)
dialog = Settings(panel, panel.prefs, panel.library)
dialog.resize(dialog.minimumWidth(), 500)
dialog.show()
app.processEvents()
bar = dialog.tabs.tabBar()
assert bar.sizeHint().width() <= dialog.tabs.width(), (bar.sizeHint().width(), dialog.tabs.width())
assert all(bar.tabRect(i).right() <= bar.width() for i in range(bar.count()))

from PySide6.QtWidgets import QLabel
dialog.tabs.setCurrentIndex(next(i for i in range(bar.count()) if bar.tabText(i) == "Voice"))
app.processEvents()
privacy = next(w for w in dialog.tabs.currentWidget().findChildren(QLabel) if "Cloud dictation" in w.text())
needed = privacy.heightForWidth(privacy.width())
assert privacy.height() >= needed, (privacy.height(), needed)
"""


HISTORY_FITS = """
import sys
import time

sys.path.insert(0, sys.argv[1])
import pywintypes
import win32cred


def missing(*args):
    raise pywintypes.error(1168, "CredRead", "Element not found.")


win32cred.CredRead = missing
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QStyle, QStyleOptionButton, QTextBrowser

app = QApplication([])
from history import HEADER, show_history
from main import Panel
from tasks import Step, Task
from widgets import STYLE

app.setStyle("Fusion")
app.setStyleSheet(STYLE)
panel = Panel(testing=True)
panel.history[:] = [
    Task(at="18:00", result="Stopped", log="Opened Notepad.", mode="dry-run",
         request="summarize every paragraph of this page and mail it to my team",
         started=time.time() - 400000, seconds=2400.0,
         steps=[Step(line="press ctrl+shift+n", ms=[64.8, 0.5, 15300.0, 7.6, 1200.0, 940.0], waited=2200.0)])
]
panel.refresh_recent()
panel.resize(panel.minimumWidth(), panel.height())
panel.show()
app.processEvents()


def fits(window, widget=None):
    for button in window.findChildren(QPushButton):
        if button.isVisibleTo(window):
            option = QStyleOptionButton()
            button.initStyleOption(option)
            room = button.style().subElementRect(QStyle.SE_PushButtonContents, option, button).width()
            assert room >= button.fontMetrics().horizontalAdvance(button.text()), (button.text(), room)


fits(panel)
for label in panel.findChildren(QLabel):  # the recent row: the request is cut, the rest must be whole
    if label.isVisibleTo(panel) and not label.wordWrap():
        assert label.width() >= label.fontMetrics().horizontalAdvance(label.text()), (label.text(), label.width())


measured = []


def look():
    dialog = app.activeModalWidget()
    try:
        app.processEvents()
        fits(dialog)
        detail = dialog.findChild(QTextBrowser)
        lines = detail.toPlainText().splitlines()
        widest = max(lines, key=lambda line: detail.fontMetrics().horizontalAdvance(line))
        measured.append((HEADER in lines, detail.fontMetrics().horizontalAdvance(widest), detail.viewport().width()))
    finally:
        dialog.reject()  # a failed check must still close the window, or exec() never returns


QTimer.singleShot(0, look)
show_history(panel)
[(headed, widest, room)] = measured
assert headed, "the clocks table is missing"
assert widest <= room, (widest, room)
"""


def run_at(script, scale):
    env = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        QT_QPA_FONTDIR=os.path.join(os.environ["WINDIR"], "Fonts"),
        QT_SCALE_FACTOR=scale,
    )
    desktop = str(Path(__file__).parent)
    check = subprocess.run(
        [sys.executable, "-c", script, desktop, scale], env=env, capture_output=True, text=True, timeout=60
    )
    assert check.returncode == 0, check.stderr


@pytest.mark.parametrize("scale", ["1", "1.5", "2"])
def test_every_first_run_page_fits_at_every_scale(scale):
    run_at(WIZARD_FITS, scale)


@pytest.mark.parametrize("scale", ["1", "1.5", "2"])
def test_every_settings_tab_is_in_view_at_every_scale(scale):
    run_at(SETTINGS_TABS_FIT, scale)


@pytest.mark.parametrize("scale", ["1", "1.5", "2"])
def test_mode_buttons_fit_at_every_scale(scale):
    run_at(MODE_BUTTONS_FIT, scale)


@pytest.mark.parametrize("scale", ["1", "1.5", "2"])
def test_the_recent_list_and_the_clocks_of_each_action_fit_at_every_scale(scale):
    run_at(HISTORY_FITS, scale)
