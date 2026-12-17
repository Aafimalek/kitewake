"""Kitewake in the notification area. A click shows the panel, and the menu holds its actions."""

from PySide6.QtWidgets import QMenu, QSystemTrayIcon
from widgets import icon


class Tray(QSystemTrayIcon):
    def __init__(self, parent, reveal, erase, cancel, about, quit):
        super().__init__(icon(), parent)
        self.reveal = reveal
        self.setToolTip("Kitewake")
        self.menu = QMenu()
        self.menu.addAction("Show Kitewake", reveal)
        self.menu.addAction("Clear annotations", erase)
        self.menu.addAction("Stop", cancel)
        self.menu.addAction("About Kitewake", about)
        self.menu.addAction("Quit", quit)
        self.setContextMenu(self.menu)
        self.activated.connect(self.clicked)

    def clicked(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.reveal()

    def set_busy(self, busy):
        """A task or recording started or ended. The icon does not show it yet."""
