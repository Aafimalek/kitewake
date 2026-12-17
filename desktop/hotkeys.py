"""Global hotkeys for one window. Windows posts WM_HOTKEY to it while other apps have focus."""

import ctypes

from PySide6.QtCore import QTimer

BINDINGS = {
    "Ctrl + Space": (2, (17, 32)),
    "Ctrl + Shift + Space": (6, (17, 16, 32)),
    "Alt + Space": (1, (18, 32)),
    "Ctrl + Alt + F": (3, (17, 18, 70)),
}
WM_HOTKEY = 0x312
MOD_NOREPEAT = 0x4000
user32 = ctypes.windll.user32


class Hotkeys:
    """Hotkeys by id. The window passes its native messages to handle()."""

    def __init__(self, window):
        self.window = window  # its native window is created on the first register()
        self.bound = {}  # id -> (virtual keys, on_press)

    def register(self, id, binding, on_press):
        """Bind a BINDINGS name to id. False when another app holds that shortcut."""
        self.unregister(id)
        modifiers, keys = BINDINGS.get(binding, BINDINGS["Ctrl + Space"])
        if not user32.RegisterHotKey(ctypes.c_void_p(self.window.winId()), id, MOD_NOREPEAT | modifiers, keys[-1]):
            return False
        self.bound[id] = keys, on_press
        return True

    def unregister(self, id):
        if self.bound.pop(id, None):
            user32.UnregisterHotKey(ctypes.c_void_p(self.window.winId()), id)

    def handle(self, msg):
        """Run on_press for a WM_HOTKEY of ours. True when on_press says it acted."""
        if msg.message != WM_HOTKEY or msg.wParam not in self.bound:
            return False
        return self.bound[msg.wParam][1]()

    def hold(self, id, holding, on_release):
        """Call on_release once the keys of hotkey id are let go. Stop early once holding() is false."""
        keys = self.bound[id][0]

        def poll():
            if holding():
                if all(user32.GetAsyncKeyState(k) & 0x8000 for k in keys):
                    QTimer.singleShot(40, poll)
                else:
                    on_release()

        poll()
