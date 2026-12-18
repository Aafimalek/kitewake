"""Kitewake in the notification area. A click shows the panel, and the menu holds its actions."""

from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QMenu, QSystemTrayIcon
from widgets import icon

DOT = "#eb481e"


def dotted(base, size=32):
    """The icon with an orange dot in its lower right corner: a task runs, or the microphone is open."""
    pixmap = base.pixmap(size, size)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QColor("white"))
    painter.setBrush(QColor(DOT))
    d = size * 7 // 16
    painter.drawEllipse(size - d - 1, size - d - 1, d, d)
    painter.end()
    return QIcon(pixmap)


class Tray(QSystemTrayIcon):
    def __init__(self, parent, reveal, settings, check_updates, erase, cancel, about, quit):
        self.idle_icon = icon()
        self.busy_icon = dotted(self.idle_icon)
        super().__init__(self.idle_icon, parent)
        self.reveal = reveal
        self.talk = None  # the push-to-talk shortcut while it is registered
        self.state = ""  # "Working" or "Listening" while busy
        self.menu = QMenu()
        self.menu.addAction("Show Kitewake", reveal)
        self.menu.addAction("Settings…", settings)
        self.menu.addAction("Check for updates…", check_updates)
        self.menu.addSeparator()
        self.menu.addAction("Clear annotations", erase)
        self.menu.addAction("Stop", cancel)
        self.menu.addSeparator()
        self.menu.addAction("About Kitewake", about)
        self.menu.addAction("Quit", quit)
        self.setContextMenu(self.menu)
        self.activated.connect(self.clicked)
        self.describe()

    def clicked(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.reveal()

    def set_busy(self, busy, listening=False):
        """A task or recording started or ended: the dot shows while one runs."""
        self.state = ("Listening" if listening else "Working") if busy else ""
        self.setIcon(self.busy_icon if busy else self.idle_icon)
        self.describe()

    def set_talk(self, binding):
        self.talk = binding
        self.describe()

    def describe(self):
        """The tooltip: Kitewake, then Working or Listening, or else the talk shortcut."""
        parts = ["Kitewake", self.state, f"Hold {self.talk} to talk" if self.talk and not self.state else ""]
        self.setToolTip("  ·  ".join(filter(None, parts)))
