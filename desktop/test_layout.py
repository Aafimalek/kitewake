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


@pytest.mark.parametrize("scale", ["1", "1.5", "2"])
def test_mode_buttons_fit_at_every_scale(scale):
    env = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        QT_QPA_FONTDIR=os.path.join(os.environ["WINDIR"], "Fonts"),
        QT_SCALE_FACTOR=scale,
    )
    desktop = str(Path(__file__).parent)
    check = subprocess.run(
        [sys.executable, "-c", MODE_BUTTONS_FIT, desktop, scale], env=env, capture_output=True, text=True, timeout=60
    )
    assert check.returncode == 0, check.stderr
