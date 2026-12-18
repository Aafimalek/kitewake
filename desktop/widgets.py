"""Windows shell integration and presentation for the Kitewake popover."""

import contextlib
import ctypes
import os
import threading
from pathlib import Path

import win32api
import win32gui
import win32process
from PySide6.QtCore import QEasingCurve, QObject, QPoint, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton

STYLE = """
QWidget {font: 10.5pt 'Segoe UI'; color:#191b23; background:#ffffff}
QLabel {background:transparent}
QLabel#brand {font-size:20px; font-weight:700;letter-spacing:-0.5px}
QWidget#home {background:#f7f8fb}
QLabel#heading {font-weight:650; background:transparent}
QLabel#small {font-size:12px; color:#636977}
QFrame#composer {border:1px solid #dbdde3; border-radius:15px; background:#ffffff}
QFrame#welcome {background:#fff0ea; border-radius:13px}
QLabel#status {background:#e2f5eb; padding:5px 11px; border-radius:12px}
QTabWidget::pane {border:1px solid #dbdde3; border-radius:10px}
QTabBar::tab {padding:9px; background:transparent; color:#636977}
QTabBar::tab:selected {color:#eb481e; border-bottom:2px solid #eb481e}
QListWidget,QPlainTextEdit {border:1px solid #dbdde3; border-radius:9px; padding:7px}
QListWidget::item {padding:5px}
QListWidget::item:selected {background:#fff0ea; color:#191b23}
QPushButton:focus {border:1px solid #ff633d}
QLabel#muted {color:#636977;font-size:13px}
QLabel#status {color:#217457; font-size:13px; font-weight:600}
QPushButton {padding:6px 10px; background:#ffffff; border:1px solid #dfe1e6; border-radius:9px; font-weight:600}
QPushButton:hover {background:#f0f2f5}
QPushButton:disabled {color:#9599a4}
QPushButton#flat {border:none; background:transparent; color:#535b6f}
QPushButton#flat:hover {background:#f1f2f5}
QPushButton#run {background:#eb481e; color:white; border:0; min-height:21px}
QPushButton#run:hover {background:#cb3812}
QPushButton#mic {border-radius:17px; border:1px solid #fa512a; padding:0; color:#e64012; font:16px 'Segoe MDL2 Assets'}
QPushButton#mic:pressed {background:#ffded4}
QPushButton#choice {background:transparent; border:none; color:#565d6b; padding:5px 8px}
QPushButton#choice:checked {background:#ffffff; color:#191b23; border:1px solid #e8e9ec}
QFrame#panel, QTextBrowser {background:#f2f3f5; border:none; border-radius:11px}
QTextBrowser {padding:13px;background:#ffffff; border:1px solid #e8e9ec; selection-background-color:#ffd4c6; selection-color:black}
QLineEdit, QComboBox {background:#ffffff; padding:6px; border:1px solid #dbdde3; border-radius:7px}
QLineEdit#ask {background:transparent; border:none; padding:4px; font-size:15px}
QLineEdit:focus, QComboBox:focus {border-color:#ff633d}
QPushButton#choice:disabled {color:#9a9da8}
QMenu::item {padding:6px 18px}
QMenu::item:selected, QComboBox QAbstractItemView::item:selected {background:#ffe6de; color:#191b23}
QComboBox::drop-down {border:0px; width:24px}
QComboBox::down-arrow {width:0; height:0; border-left:5px solid transparent; border-right:5px solid transparent; border-top:6px solid #9599a4}
QToolTip {background:#ffffff; color:#191b23; padding:5px}
"""


def theme(choice, scheme=None):
    """Apply Light, Dark or System. System keeps following the Windows app mode."""
    app = QApplication.instance()
    if app.property("theme") is None:
        app.styleHints().colorSchemeChanged.connect(lambda scheme: theme(app.property("theme"), scheme))
    app.setProperty("theme", choice)
    if scheme is None:
        scheme = app.styleHints().colorScheme()
    dark = choice == "Dark" or choice == "System" and scheme == Qt.ColorScheme.Dark
    style = STYLE
    if dark:
        for source, target in {
            "#ffffff": "#24262e",
            "#f7f8fb": "#191b20",
            "#f2f3f5": "#30323c",
            "#191b23": "#f7f8fa",
            "#636977": "#b6bdcb",
            "#535b6f": "#ccd1df",
            "#565d6b": "#d1d3dc",
            "#217457": "#71deb0",
            "#e2f5eb": "#153d32",
            "#fff0ea": "#432b24",
            "#dbdde3": "#424653",
            "#dfe1e6": "#414655",
            "#f0f2f5": "#3a3c48",
            "#f1f2f5": "#313544",
            "#e8e9ec": "#41434c",
            "#ffe6de": "#763d31",
            "#e64012": "#ff7957",
        }.items():
            style = style.replace(source, target)
    app.setStyleSheet(style)


def kite(size):
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 28, size / 28)

    # The top-left tip is also the companion's pointing location.
    def facet(color, first, *vertices):
        path = QPainterPath()
        path.moveTo(*first)
        for point in vertices:
            path.lineTo(*point)
        path.closeSubpath()
        p.fillPath(path, QColor(color))

    facet("#ff742e", (1, 1), (27, 8), (17, 15))
    facet("#ed4221", (1, 1), (17, 15), (8, 27))
    facet("#992d37", (9, 10), (17, 15), (13, 21))
    facet("#ff9e49", (16, 21), (20, 17), (26, 26))
    p.end()
    return pix


def icon():
    result = QIcon()
    for n in (16, 24, 32, 48, 64, 128, 256):
        result.addPixmap(kite(n))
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


class Background(QObject):
    """Runs fn on a Python thread, then then(result) on the GUI thread. Nothing runs once owner is deleted."""

    answered = Signal(object)

    def __init__(self, fn, then, owner):
        super().__init__(owner)
        self.then = then
        self.answered.connect(self.deliver, Qt.QueuedConnection)
        threading.Thread(target=self.work, args=(fn,), daemon=True).start()

    def work(self, fn):
        result = fn()
        with contextlib.suppress(RuntimeError):  # the owner, and this object with it, is gone
            self.answered.emit(result)

    def deliver(self, result):
        self.deleteLater()
        self.then(result)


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


class Display(QComboBox):
    def __init__(self):
        super().__init__()
        self.refresh()
        QApplication.instance().screenAdded.connect(self.refresh)
        QApplication.instance().screenRemoved.connect(self.refresh)

    def refresh(self):
        selected = self.currentData()
        self.clear()
        screens = [win32api.GetMonitorInfo(m[0]) for m in win32api.EnumDisplayMonitors()]
        screens.sort(key=lambda m: (not m["Flags"] & 1, m["Monitor"][:2]))
        for index, m in enumerate(screens, 1):
            x, y, right, bottom = m["Monitor"]
            label = "Primary" if m["Flags"] & 1 else f"Display {index}"
            self.addItem(f"{label}  ·  {right - x} × {bottom - y}", f"{x},{y},{right - x},{bottom - y}")
        if selected is not None:
            self.setCurrentIndex(self.findData(selected))

    def showPopup(self):
        self.refresh()
        super().showPopup()


class Target(QComboBox):
    def __init__(self):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.lineEdit().setPlaceholderText("Choose an app for Private")
        self.setMinimumContentsLength(20)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)

    def showPopup(self):
        current = self.currentText()
        self.clear()
        self.addItem("Entire display", "")
        self.addItems(apps())
        self.setCurrentText(current)
        super().showPopup()

    def target(self):
        value = self.currentText().strip()
        return "" if value in ("Primary screen", "Entire display") else value.removesuffix(".exe")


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
        self.setPixmap(kite(40))
        self.resize(40, 40)
        self.flight = QPropertyAnimation(self, b"pos")
        self.flight.setDuration(260)
        self.flight.setEasingCurve(QEasingCurve.OutCubic)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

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
