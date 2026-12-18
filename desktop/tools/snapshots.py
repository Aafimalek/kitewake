"""Render the Kitewake panel, every Settings tab, History, Routines and About to PNG files, offscreen.

    python desktop/tools/snapshots.py OUT [BASELINE]

Each window is drawn in Light and Dark, with the demo planner and with a configured one, the panel
once more with the offer for a planner whose key is missing, and every page of the first-run window. With BASELINE, every image is
compared pixel by pixel with the file of the same name there, and the exit code is 1 on any
difference. Run it before and after a refactor that should not change pixels.

Nothing reads or writes the real registry, library, credentials, key variables, windows, displays or
microphones, and nothing asks Codex or Ollama. This PC is signed in to ChatGPT in Codex and has no keys.
"""

import os
import sys
import tempfile
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]
SCENARIOS = [(theme, model) for theme in ("Light", "Dark") for model in ("", "ollama:test")]
NOW = 1_766_000_000.0  # the wall clock every render reads, so stamps, ages and day headings never drift


def isolate(scratch):
    """Replace every outside source the panel reads with a fixed one."""
    import accounts
    import time

    import choice
    import onboarding
    import pywintypes
    import sounddevice
    import win32api
    import win32cred
    import win32gui
    from PySide6 import QtCore

    from freefall.config import DEFAULT_KEY_ENVS

    time.time = lambda: NOW

    def no_credential(*args):
        raise pywintypes.error(1168, "CredRead", "Element not found.")

    win32cred.CredRead = no_credential
    keys = [name for names in DEFAULT_KEY_ENVS.values() for name in names]
    for name in keys + [name for name in os.environ if name.startswith("FREEFALL_") and name.endswith("_BASE_URL")]:
        os.environ.pop(name, None)
    choice.chatgpt_signed_in = lambda: True
    choice.chatgpt_models = lambda: {}
    choice.ollama_models = lambda: []
    accounts.installed = lambda env=None: []
    onboarding.microphone_allowed = lambda: False  # the permissions page with its button
    win32gui.EnumWindows = lambda callback, extra: None
    sounddevice.query_devices = lambda *args, **kwargs: []
    win32api.EnumDisplayMonitors = lambda *args: [(1, None, (0, 0, 1920, 1080))]
    win32api.GetMonitorInfo = lambda monitor: {"Monitor": (0, 0, 1920, 1080), "Flags": 1}
    os.environ["LOCALAPPDATA"] = str(scratch)  # an empty library
    ini = str(scratch / "prefs.ini")

    class Prefs(QtCore.QSettings):
        """Every QSettings the app opens is this one INI file."""

        def __init__(self, *args):
            super().__init__(ini, QtCore.QSettings.IniFormat)

    QtCore.QSettings = Prefs
    return Prefs


def seed():
    """Two saved tasks: one with its actions and clocks, one saved before this app recorded them."""
    from datetime import datetime

    from tasks import Step, Task

    started = NOW - 600
    return [
        Task(
            at=datetime.fromtimestamp(started).strftime("%d %b %H:%M"),
            result="Done",
            log="›  open notepad\n›  type text\nOpened Notepad.",
            request="open notepad",
            mode="dry-run",
            started=started,
            seconds=2.4,
            steps=[
                Step(line="open notepad", ms=[64.8, 0.5, 820.0, 7.6, 140.0, None]),
                Step(line="type text", ms=[61.2, 0.4, 410.0, 1210.0, None, None], waited=900.0),
            ],
        ),
        Task(at="16 Dec 09:12", result="Failed", log="Could not reach the model.", request="summarize this page"),
    ]


def render(out):
    from PySide6.QtCore import QEvent, QTimer
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QPushButton, QSystemTrayIcon, QTabWidget

    app = QApplication(sys.argv[:1])
    if QSystemTrayIcon.isSystemTrayAvailable():
        sys.exit("A tray icon would appear. Run with QT_QPA_PLATFORM=offscreen.")
    app.setFont(QFont("Segoe UI", 9))
    app.setCursorFlashTime(0)  # a steady caret in the focused field
    prefs = isolate(Path(tempfile.mkdtemp(prefix="kitewake-snapshots-")))
    from main import Panel
    from widgets import STYLE

    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    for theme, model in SCENARIOS:
        store = prefs()
        store.clear()
        store.setValue("theme", theme)
        if model:
            store.setValue("model", model)
        store.sync()
        name = f"{theme.lower()}-{'model' if model else 'demo'}"
        panel = Panel()
        panel.history.extend(seed())
        panel.refresh_recent()
        panel.show()
        app.processEvents()
        panel.grab().save(str(out / f"panel-{name}.png"))

        def settings_tabs(name=name):
            dialog = app.activeModalWidget()
            tabs = dialog.findChild(QTabWidget)
            for i in range(tabs.count()):
                tabs.setCurrentIndex(i)
                app.processEvents()
                dialog.grab().save(str(out / f"settings-{name}-{i}-{tabs.tabText(i).lower()}.png"))
            dialog.reject()

        QTimer.singleShot(0, settings_tabs)
        panel.configure()
        for title, kind in (("History", "history"), ("Routines", "routines"), ("Built on Freefall", "about")):

            def window(path=out / f"{kind}-{name}.png"):
                dialog = app.activeModalWidget()
                app.processEvents()
                dialog.grab().save(str(path))
                dialog.reject()

            QTimer.singleShot(0, window)
            next(b for b in panel.findChildren(QPushButton) if b.text() == title).click()
        panel.hide()
        panel.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
    for theme in ("Light", "Dark"):
        store = prefs()
        store.clear()
        store.setValue("theme", theme)
        store.setValue("model", "openai:gpt-6-luna")  # chosen, with no key saved
        store.sync()
        panel = Panel()
        panel.show()
        done = []
        panel.first_model_done.connect(lambda done=done: done.append(True))
        panel.pick_first_model()
        while not done:
            app.processEvents()
        app.processEvents()
        panel.grab().save(str(out / f"panel-{theme.lower()}-offer.png"))
        panel.hide()
        panel.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
    import onboarding

    for theme in ("Light", "Dark"):
        store = prefs()
        store.clear()
        store.setValue("theme", theme)
        store.setValue("model", "openrouter:anthropic/claude-haiku-5.5")
        store.setValue("speech", "openai:gpt-4o-mini-transcribe")
        store.setValue("consent", '["OpenAI", "OpenRouter (Anthropic model)"]')
        store.sync()
        panel = Panel()
        panel.onboard()
        for step in onboarding.Step:
            panel.wizard.flow = onboarding.Flow.walked(step)
            panel.wizard.show_page()
            app.processEvents()
            panel.wizard.grab().save(str(out / f"onboarding-{theme.lower()}-{step.value}-{step.key}.png"))
        panel.wizard.close()
        panel.hide()
        panel.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)


def compare(out, baseline):
    from PySide6.QtGui import QImage

    failed = False
    names = sorted({p.name for p in out.glob("*.png")} | {p.name for p in baseline.glob("*.png")})
    for name in names:
        a, b = (QImage(str(folder / name)).convertToFormat(QImage.Format_ARGB32) for folder in (baseline, out))
        if a.isNull() or b.isNull():
            result = "missing in " + ("baseline" if a.isNull() else "output")
        elif a.size() != b.size():
            result = f"size {a.width()}x{a.height()} became {b.width()}x{b.height()}"
        elif (pa := bytes(a.constBits())) == (pb := bytes(b.constBits())):
            result = "identical"
        else:
            changed = sum(pa[i : i + 4] != pb[i : i + 4] for i in range(0, len(pa), 4))
            result = f"{changed} of {a.width() * a.height()} pixels differ"
        failed |= result != "identical"
        print(f"{name}: {result}")
    return failed


def main():
    os.environ.update(
        QT_QPA_PLATFORM="offscreen",
        QT_SCALE_FACTOR="1",
        QT_FONT_DPI="96",
        QT_QPA_FONTDIR=os.path.join(os.environ["WINDIR"], "Fonts"),
    )
    sys.path.insert(0, str(DESKTOP))
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    render(out)
    if len(sys.argv) > 2:
        return 1 if compare(out, Path(sys.argv[2])) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
