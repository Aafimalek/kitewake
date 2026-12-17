"""Windows shell integration and presentation for the Kitewake popover."""

import ctypes
import os
from pathlib import Path

import win32api
import win32gui
import win32process
from engine import DEFAULT_KEY_ENVS, LIVE, MODELS, SPEECH, VENDORS, Request, credential, input_devices
from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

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


BINDINGS = {
    "Ctrl + Space": (2, (17, 32)),
    "Ctrl + Shift + Space": (6, (17, 16, 32)),
    "Alt + Space": (1, (18, 32)),
    "Ctrl + Alt + F": (3, (17, 18, 70)),
}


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


class Settings(QDialog):
    def __init__(self, parent, storage):
        super().__init__(parent)
        self.setWindowTitle("Kitewake settings")
        self.setMinimumWidth(490)
        self.store = storage
        self.library = parent.library
        layout = QVBoxLayout(self)
        layout.setContentsMargins(19, 15, 19, 16)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        def tab(title):
            page = QWidget()
            self.tabs.addTab(page, title)
            form = QFormLayout(page)
            form.setContentsMargins(15, 16, 15, 16)
            form.setSpacing(12)
            return form

        form = tab("Models")
        form.addRow(note("Choose a planner", "brand"))
        self.fields = {}
        self.toggles = {}

        def select(key, title, choices):
            field = QComboBox()
            field.setEditable(key == "model")
            field.addItems(choices)
            value = storage.value(key, choices[0])
            if key == "microphone" and value and value not in choices:
                field.addItem(value)
            field.setCurrentText(value or choices[0])
            form.addRow(title, field)
            self.fields[key] = field
            return field

        def toggle(key, title, default=False):
            box = QCheckBox(title)
            box.setChecked(storage.value(key, default, type=bool))
            self.toggles[key] = box
            form.addRow(box)
            return box

        select("model", "Planner", MODELS)
        select("decision", "Safety decisions", ["local", "openai:gpt-6-luna"])
        form.addRow(
            note(
                "Choose a preset or edit the model ID. For ChatGPT, install Codex from the Microsoft Store and sign in there. Local planners require a running vision model."
            )
        )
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
        form = tab("Voice")
        form.addRow(note("Speech and playback", "brand"))
        select("speech", "Hold to talk", SPEECH)
        select("live", "Live voice", LIVE)
        devices = ["System default"]
        try:
            import sounddevice as sd

            devices.extend(input_devices(sd))
        except Exception:
            pass
        mic = select("microphone", "Microphone", devices)
        mic.setMinimumContentsLength(18)
        mic.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.language = QLineEdit(storage.value("language", ""))
        self.language.setPlaceholderText("Auto detect • en, fr, de…")
        form.addRow("Language", self.language)
        toggle("speak", "Read planner replies aloud with Windows")
        toggle("autorun", "Submit dictation as soon as I release the shortcut")
        form.addRow(
            note(
                "Windows offline uses an installed speech language. Cloud dictation sends audio to the chosen service. Local Whisper uses port 8178. Live voice detects language automatically."
            )
        )
        form.addRow(
            button("Microphone privacy settings", lambda: os.startfile("ms-settings:privacy-microphone"), "normal")
        )
        form = tab("Personalize")
        form.addRow(note("Desktop preferences", "brand"))
        select("theme", "Appearance", ["System", "Light", "Dark"])
        toggle("hotkey", "Enable global push to talk")
        select("binding", "Shortcut", list(BINDINGS))
        toggle("draw", "Show Guide annotations and answer cards", True)
        toggle("buddy", "Show the companion at action targets", True)
        toggle("drive", "Allow Drive after confirming each task")
        self.keep = QCheckBox("Remember my last 50 tasks on this PC")
        self.keep.setChecked(self.library.remember)
        form.addRow(self.keep)
        form.addRow(
            note(
                "Saved history includes prompts and activity. Turning this off removes the saved history on disk. Clear the current session from History."
            )
        )
        form = tab("Memory")
        form.addRow(note("Notes for the planner", "brand"))
        self.notes = dict(self.library.notes)
        self.scope = QComboBox()
        self.scope.addItem("Every real task", "*")
        for name in sorted(set(apps()) | set(self.notes) - {"*"}, key=str.casefold):
            if self.scope.findData(name.casefold()) < 0:
                self.scope.addItem(name, name.casefold())
        form.addRow("Use for", self.scope)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("Example • Prefer keyboard shortcuts and respond in French.")
        self.editor.setPlainText(self.notes.get("*", ""))
        self.editor.textChanged.connect(self.change_note)
        self.scope.currentIndexChanged.connect(
            lambda: self.editor.setPlainText(self.notes.get(self.scope.currentData(), ""))
        )
        form.addRow(self.editor)
        form.addRow(
            note(
                "Up to 990 characters per note. Notes are encrypted locally and sent to the planner when the scope matches. App notes only apply to a private target. Leave blank to delete."
            )
        )
        form = tab("Setup")
        form.addRow(note("Welcome to Kitewake", "brand"))
        for title, body in (
            (
                "1   Try it offline",
                "Save with fake:demo selected. Try demo uses a sample screen and never sends input.",
            ),
            ("2   Connect a model", "Choose a planner and add its key in Models. Start with Dry-run, then try Guide."),
            (
                "3   Share only what you need",
                "Choose a single visible app for Private. Background requires one. Hide private content before approving a screen.",
            ),
            (
                "4   Stay in control",
                "Press Esc twice to stop. Drive uses your real pointer. Close hides Kitewake in the tray.",
            ),
        ):
            form.addRow(note(title, "heading"))
            form.addRow(note(body))
        form.addRow(button("Check this PC", self.diagnostics, "normal"))
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(self.save)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def diagnostics(self):
        from engine import worker_path

        from freefall.providers._store import store_codex

        try:
            import sounddevice as sd

            audio = len(input_devices(sd))
        except Exception:
            audio = "Unavailable"
        checks = {
            "Windows worker": worker_path().is_file(),
            "Speech helper": worker_path().with_name("KitewakeSpeech.exe").is_file(),
            "Codex Store package": bool(store_codex()),
            "Local library": not self.library.unavailable,
        }
        details = [f"{name}    {'Ready' if state else 'Unavailable'}" for name, state in checks.items()]
        details.extend([f"Displays    {len(QApplication.screens())}", f"Microphone inputs    {audio}"])
        QMessageBox.information(self, "Kitewake • This PC", "\n".join(details))

    def change_note(self):
        scope = self.scope.currentData()
        value = self.editor.toPlainText().strip()
        if value:
            self.notes[scope] = value
        else:
            self.notes.pop(scope, None)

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
            QMessageBox.warning(self, "Kitewake", "Windows could not save this key.")
            return False

    def remove(self):
        if (
            QMessageBox.question(
                self, "Kitewake", "Delete the saved key for this provider?", defaultButton=QMessageBox.No
            )
            == QMessageBox.Yes
        ):
            try:
                credential(self.vendor.currentText(), "")
                self.check()
            except Exception:
                QMessageBox.warning(self, "Kitewake", "Windows could not remove this key.")

    def save(self):
        try:
            import re

            if any(len(v) > 990 for v in self.notes.values()):
                raise ValueError("Shorten the notes to 990 characters each.")
            if not re.fullmatch("[a-zA-Z]{2}|", self.language.text().strip()):
                raise ValueError("Enter a two-letter language code, or leave it blank.")
            Request("Check", self.fields["model"].currentText().strip()).validate()
        except ValueError as exc:
            QMessageBox.warning(self, "Kitewake", str(exc))
            return
        if self.save_key():
            for key, field in self.fields.items():
                self.store.setValue(key, field.currentText().strip())
            self.store.setValue("language", self.language.text().strip().lower())
            for key, box in self.toggles.items():
                self.store.setValue(key, box.isChecked())
            if self.library.notes != self.notes or self.keep.isChecked() != self.library.remember:
                old = self.library.notes, self.library.remember
                self.library.notes, self.library.remember = self.notes, self.keep.isChecked()
                try:
                    self.library.save()
                except Exception:
                    self.library.notes, self.library.remember = old
                    QMessageBox.warning(self, "Kitewake", "Could not update the encrypted library.")
                    return
            self.accept()
