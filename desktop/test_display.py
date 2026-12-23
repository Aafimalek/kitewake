"""The display to share, while Windows changes the displays: a monitor that sleeps, a dock, another resolution."""

import sys

import pytest
from PySide6.QtWidgets import QApplication

WIDE, LAPTOP = (0, 0, 1920, 1080), (0, 0, 1280, 720)
SECOND = (1920, 0, 3840, 1080)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def display(app, monkeypatch):
    """A Display over made-up monitors, the primary one first. change() swaps them, as Windows does."""
    import widgets

    monitors = [WIDE, SECOND]
    monkeypatch.setattr(widgets.win32api, "EnumDisplayMonitors", lambda *args: [(m, None, m) for m in monitors])
    monkeypatch.setattr(widgets.win32api, "GetMonitorInfo", lambda m: {"Monitor": m, "Flags": int(m is monitors[0])})
    display = widgets.Display()

    def change(signal, *now):
        monitors[:] = now
        signal.emit(
            app.primaryScreen() if signal != app.primaryScreen().geometryChanged else app.primaryScreen().geometry()
        )

    display.change = change
    yield display
    display.deleteLater()


def test_another_resolution_reaches_the_next_task(app, display):
    """Before, the task went out for the old size and the worker refused it: "Display layout changed"."""
    display.change(app.primaryScreen().geometryChanged, LAPTOP)
    assert display.currentData() == "0,0,1280,720"


def test_a_display_that_slept_is_selected_again_and_never_swapped_for_another(app, display):
    display.setCurrentIndex(1)
    display.change(app.screenRemoved, WIDE)
    assert display.currentData() is None  # the panel asks to choose one
    display.change(app.screenAdded, WIDE, SECOND)
    assert display.currentData() == "1920,0,1920,1080"  # before: the primary one, silently
