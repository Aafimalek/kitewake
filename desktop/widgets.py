"""Windows shell integration and presentation for the Freefall popover."""

import ctypes
import os
from pathlib import Path

import win32api
import win32gui
import win32process
from engine import DEFAULT_KEY_ENVS, LIVE, MODELS, SPEECH, VENDORS, Request, credential
from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
)

STYLE = """
QWidget {font: 10.5pt 'Segoe UI'; color:#191b23; background:#ffffff}
QLabel {background:transparent}
QLabel#brand {font-size:17px; font-weight:700}
QLabel#muted {color:#636977;font-size:13px}
QLabel#status {color:#217457; font-size:13px; font-weight:600}
QPushButton {padding:6px 10px; background:#fff; border:1px solid #dfe1e6; border-radius:9px; font-weight:600}
QPushButton:hover {background:#f0f2f5}
QPushButton:disabled {color:#9599a4}
QPushButton#flat {border:none; background:transparent; color:#535b6f}
QPushButton#flat:hover {background:#f1f2f5}
QPushButton#run {background:#eb481e; color:white; border:0; min-height:21px}
QPushButton#run:hover {background:#cb3812}
QPushButton#mic {border-radius:17px; border:1px solid #fa512a; padding:0; color:#e64012; font:16px 'Segoe MDL2 Assets'}
QPushButton#mic:pressed {background:#ffded4}
QPushButton#choice {background:transparent; border:none; color:#565d6b; padding:5px 8px}
QPushButton#choice:checked {background:white; color:#191b23; border:1px solid #e8e9ec}
QFrame#panel, QTextBrowser {background:#f2f3f5; border:none; border-radius:11px}
QTextBrowser {padding:9px; selection-background-color:#ffd4c6; selection-color:black}
QLineEdit, QComboBox {background:white; padding:6px; border:1px solid #dbdde3; border-radius:7px}
QLineEdit#ask {background:transparent; border:none; padding:4px; font-size:15px}
QLineEdit:focus, QComboBox:focus {border-color:#ff633d}
QPushButton#choice:disabled {color:#9a9da8}
QMenu::item {padding:6px 18px}
QMenu::item:selected, QComboBox QAbstractItemView::item:selected {background:#ffe6de; color:#191b23}
QToolTip {background:white; color:#20242c; padding:5px}
"""


def drop(size):
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 28, size / 28)
    path = QPainterPath()
    path.moveTo(3, 3)
    path.lineTo(18.43, 7.34)
    path.arcTo(7, 7, 18, 18, 74.3, -238.6)
    path.closeSubpath()
    p.fillPath(path, QColor("#ff5128"))
    p.end()
    return pix


def icon():
    result = QIcon()
    for n in (16, 24, 32, 48, 64, 128, 256):
        result.addPixmap(drop(n))
    return result


def note(text, name="muted"):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(True)
    w.setObjectName(name)
    return w


def button(text, fn, name="flat"):
    w = QPushButton(text)
    w.setObjectName(name)
    w.clicked.connect(fn)
    w.setCursor(Qt.PointingHandCursor)
    return w


def apps():
    found = set()

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd) or not win32gui.GetWindowTextLength(hwnd):
            return
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if pid == os.getpid():
            return
        try:
            handle = win32api.OpenProcess(0x1000, False, pid)
            buf = ctypes.create_unicode_buffer(32768)
            length = ctypes.c_uint(len(buf))
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(
                ctypes.c_void_p(int(handle)), 0, buf, ctypes.byref(length)
            ):
                name = Path(buf.value).stem
                if name.lower() not in ("applicationframehost", "windowsterminal", "shellexperiencehost"):
                    found.add(name)
        except win32api.error:
            pass

    win32gui.EnumWindows(visit, None)
    return sorted(found, key=str.casefold)


class Target(QComboBox):
    def __init__(self):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.lineEdit().setPlaceholderText("Primary screen  •  choose an app for Private")
        self.setMinimumContentsLength(20)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)

    def showPopup(self):
        current = self.currentText()
        self.clear()
        self.addItem("Primary screen", "")
        self.addItems(apps())
        self.setCurrentText(current)
        super().showPopup()

    def target(self):
        value = self.currentText().strip()
        return "" if value == "Primary screen" else value.removesuffix(".exe")


class Buddy(QLabel):
    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setPixmap(drop(40))
        self.resize(40, 40)
        self.flight = QPropertyAnimation(self, b"pos")
        self.flight.setDuration(260)
        self.flight.setEasingCurve(QEasingCurve.OutCubic)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)
        ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(self.winId()), 0x11)

    def fly(self, region, target):
        if not region or not target:
            return
        left, top, width, height, fw, fh = region
        x = int(left + target["x"] * width / fw)
        y = int(top + target["y"] * height / fh)
        for screen in self.screen().virtualSiblings():
            g = screen.geometry()
            ratio = screen.devicePixelRatio()
            pos = g.topLeft() + QPoint(round((x - g.x()) / ratio), round((y - g.y()) / ratio))
            if g.contains(pos):
                self.flight.stop()
                self.flight.setStartValue(self.pos() if self.isVisible() else pos + QPoint(36, 46))
                self.flight.setEndValue(pos - QPoint(4, 4))
                self.show()
                self.flight.start()
                self.timer.start(1600)
                return


class Settings(QDialog):
    def __init__(self, parent, storage):
        super().__init__(parent)
        self.setWindowTitle("Freefall settings")
        self.setMinimumWidth(490)
        self.store = storage
        form = QFormLayout(self)
        form.setSpacing(12)
        form.addRow(note("Models and voice", "brand"))
        self.fields = {}
        for key, title, choices in (
            ("model", "Planner", MODELS),
            ("decision", "Safety decisions", ["local", "openai:gpt-6-luna"]),
            ("speech", "Push to talk", SPEECH),
            ("live", "Live voice", LIVE),
        ):
            field = QComboBox()
            field.setEditable(key == "model")
            field.addItems(choices)
            field.setCurrentText(storage.value(key, choices[0]))
            form.addRow(title, field)
            self.fields[key] = field
        form.addRow(
            note(
                "Edit the planner’s model ID to match your account. Local Whisper uses port 8178. Cloud speech sends your recording to the selected provider."
            )
        )
        self.shortcut = QCheckBox("Enable global Ctrl + Space for push to talk")
        self.shortcut.setChecked(storage.value("hotkey", False, type=bool))
        form.addRow(self.shortcut)
        form.addRow(note("Windows Credential Manager", "brand"))
        self.vendor = QComboBox()
        self.vendor.addItems(sorted(VENDORS.intersection(DEFAULT_KEY_ENVS)))
        self.vendor.setCurrentText(self.fields["model"].currentText().split(":")[0])
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.vendor.currentTextChanged.connect(self.check)
        self.fields["model"].currentTextChanged.connect(lambda value: self.vendor.setCurrentText(value.split(":")[0]))
        self.check()
        form.addRow("Provider", self.vendor)
        form.addRow("API key", self.secret)
        row = QHBoxLayout()
        row.addWidget(button("Save key", self.save_key, "normal"))
        row.addWidget(button("Remove key", self.remove))
        form.addRow(row)
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(self.save)
        actions.rejected.connect(self.reject)
        form.addRow(actions)

    def check(self):
        self.secret.clear()
        try:
            saved = credential(self.vendor.currentText())
            self.secret.setPlaceholderText("Key saved" if saved else "Paste a key")
        except Exception:
            self.secret.setPlaceholderText("Credential Manager unavailable")

    def save_key(self):
        if not self.secret.text().strip():
            return True
        try:
            credential(self.vendor.currentText(), self.secret.text().strip())
            self.check()
            return True
        except Exception:
            QMessageBox.warning(self, "Freefall", "Windows could not save this key.")
            return False

    def remove(self):
        if (
            QMessageBox.question(
                self, "Freefall", "Delete the saved key for this provider?", defaultButton=QMessageBox.No
            )
            == QMessageBox.Yes
        ):
            try:
                credential(self.vendor.currentText(), "")
                self.check()
            except Exception:
                QMessageBox.warning(self, "Freefall", "Windows could not remove this key.")

    def save(self):
        try:
            Request("Check", self.fields["model"].currentText().strip()).validate()
        except ValueError as exc:
            QMessageBox.warning(self, "Freefall", str(exc))
            return
        if self.save_key():
            for key, field in self.fields.items():
                self.store.setValue(key, field.currentText().strip())
            self.store.setValue("hotkey", self.shortcut.isChecked())
            self.accept()
