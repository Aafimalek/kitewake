"""Kitewake settings. Each tab lives in its own module, and TABS sets their order."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox, QTabWidget, QVBoxLayout
from settings.companion import Companion
from settings.memory import Memory
from settings.models import Models
from settings.personalize import Personalize
from settings.safety import Safety
from settings.setup import Setup
from settings.voice import Voice

TABS = [Models, Voice, Personalize, Companion, Safety, Memory, Setup]


class Settings(QDialog):
    def __init__(self, parent, prefs, library):
        super().__init__(parent)
        self.setWindowTitle("Kitewake settings")
        self.setMinimumWidth(490)
        self.library = library
        self.onboard = False  # Run onboarding again was clicked: the panel opens the first-run window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(19, 15, 19, 16)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        for tab in TABS:
            self.tabs.addTab(tab(prefs, library), tab.title)
        self.ensurePolished()  # the stylesheet's tab padding counts
        margins = layout.contentsMargins()
        bar = self.tabs.tabBar().sizeHint().width() + margins.left() + margins.right() + 2
        self.setMinimumWidth(max(self.minimumWidth(), bar))  # every tab in view, none behind scroll arrows
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(self.save)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def save(self):
        pages = [self.tabs.widget(i) for i in range(self.tabs.count())]
        for page in reversed(pages):  # a notes problem first, then the language, then the planner
            if error := page.validate():
                QMessageBox.warning(self, "Kitewake", error)
                return
        library = self.library.notes, self.library.remember
        safety = self.findChild(Safety)
        for page in pages:
            if page is safety:
                continue
            if not page.save():
                self.tabs.setCurrentWidget(page)  # the page that says why
                return
        if (self.library.notes, self.library.remember) != library:
            try:
                self.library.save()
            except Exception:
                self.library.notes, self.library.remember = library
                QMessageBox.warning(self, "Kitewake", "Could not update the encrypted library.")
                return
        # A failed save must never grant task access.
        safety.save()
        self.accept()
