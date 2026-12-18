"""Open Kitewake when the user signs in to Windows: a value under the user's Run key.

Only the installed or portable app can do this. A development run has no single command to start it.
"""

import contextlib
import sys
import winreg

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "Kitewake"
TRAY = "--tray"  # started at sign-in: wait in the tray instead of showing the panel


def command():
    """What Windows runs at sign-in, or None when this copy cannot be started that way."""
    return f'"{sys.executable}" {TRAY}' if getattr(sys, "frozen", False) else None


def enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            winreg.QueryValueEx(key, NAME)
        return True
    except OSError:
        return False


def enable(on):
    """Add or remove the sign-in entry. Raises OSError when Windows refuses."""
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            if not (run := command()):
                raise OSError("Only the installed or portable Kitewake can open at sign-in.")
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, run)
        elif enabled():
            winreg.DeleteValue(key, NAME)


def refresh():
    """Point an existing entry at this copy, so a moved portable folder still opens at sign-in."""
    if enabled() and command():
        with contextlib.suppress(OSError):  # a refused write keeps the old entry, which Settings still shows
            enable(True)
