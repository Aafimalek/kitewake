"""The step timeline, the recent tasks under it, and the History window, driven the way a user reads them.

Nothing here starts a worker: the brain's events are fed to the panel the way a run delivers them.
"""

import sys
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QMessageBox, QPushButton, QTextBrowser
from tasks import Step, Task, age, day, duration, safe_line, shorten


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture
def panel(app, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    yield panel
    panel.deleteLater()


@pytest.fixture
def running(panel):
    """A task in flight: the panel dispatches brain events only while a job is running."""
    panel.job = SimpleNamespace(
        cancelled=threading.Event(),
        post=lambda *args: None,
        engine=SimpleNamespace(session=SimpleNamespace(resolve=None)),
    )
    panel.show_activity("open notepad")
    yield panel.job
    panel.job = None


def command(panel, cmd_id, line):
    panel.event_received("computer.commands", {"cmds": [{"cmd_id": cmd_id, "line": line}]})


def clocks(panel, cmd_id, obs=64.8, net=0.5, inf=820.0, disp=7.6, app=None, fb=None):
    panel.event_received(
        "clock.report",
        {"cmd_id": cmd_id, "obs": obs, "net": net, "inf": inf, "line": 0.1, "disp": disp, "app": app, "fb": fb},
    )


def open_history(app, panel, read):
    """Open History, let read(dialog) look at it, and close it."""
    from history import show_history

    seen = []

    def look():
        dialog = app.activeModalWidget()
        try:
            seen.append(read(dialog))
        finally:
            dialog.reject()

    QTimer.singleShot(0, look)
    show_history(panel)
    return seen[0]


def rows(dialog):
    items = dialog.findChild(QListWidget)
    return [items.item(i).text() for i in range(items.count())]


def test_each_step_of_a_running_task_shows_its_command_and_how_long_it_took(panel, running):
    command(panel, "c_1", "click 640 360")
    assert "›  click 640 360" in panel.log.toPlainText()
    clocks(panel, "c_1", obs=64.8, net=0.5, inf=820.0, disp=7.6)
    assert "›  click 640 360   ·   893 ms" in panel.log.toPlainText()
    command(panel, "c_2", "press ctrl+s")
    clocks(panel, "c_2", obs=10.0, net=0.0, inf=90.0, disp=100.0)
    assert panel.log.toPlainText().splitlines() == [
        "open notepad",
        "›  click 640 360   ·   893 ms",
        "›  press ctrl+s   ·   200 ms",
    ]


def test_a_command_the_panel_never_showed_opens_no_row_of_its_own(panel, running):
    """A screenshot, a drawing and a command the gate blocked are timed too, and reach the panel another way."""
    clocks(panel, "c_1", obs=64.8, net=0.5, inf=820.0, disp=7.6)
    assert panel.log.toPlainText() == "open notepad"
    assert panel.steps == {}


def test_a_clock_the_brain_sends_again_replaces_the_first_one(panel, running):
    """The brain re-sends a report once the app response and the feedback land."""
    command(panel, "c_1", "click 640 360")
    clocks(panel, "c_1", obs=100.0, net=0.0, inf=0.0, disp=0.0)
    clocks(panel, "c_1", obs=100.0, net=0.0, inf=0.0, disp=0.0, app=400.0, fb=500.0)
    assert "›  click 640 360   ·   1.0 s" in panel.log.toPlainText()


def test_a_confirmation_counts_down_on_the_timeline_and_the_wait_is_charged_to_its_step(app, panel, running):
    panel.prefs["countdown"] = 2
    seen = []

    def read_then_allow():
        seen.append(panel.log.toPlainText())
        app.activeModalWidget().button(QMessageBox.Yes).click()

    QTimer.singleShot(0, read_then_allow)
    panel.confirm(running, {"confirm_id": "k1", "cmd_id": "c_1", "summary": 'type "my password"'})
    assert "›  Waiting for you   ·   in 2 s" in seen[0]
    command(panel, "c_1", 'type "my password"')
    [step] = panel.steps.values()
    assert step.waited > 0
    assert "›  type text" in panel.log.toPlainText()


def test_an_action_you_refused_leaves_the_timeline(app, panel, running):
    QTimer.singleShot(0, lambda: app.activeModalWidget().button(QMessageBox.No).click())
    panel.confirm(running, {"confirm_id": "k1", "cmd_id": "c_1", "summary": "press delete"})
    assert panel.log.toPlainText() == "open notepad"
    assert panel.steps == {}


def test_a_second_confirmation_never_shortens_the_one_already_open(app, panel, running):
    """A new request can arrive while an older box is open, and each box counts down its own seconds."""
    panel.prefs["countdown"] = 9
    seen = []

    def inner():
        outer = app.activeModalWidget()
        panel.prefs["countdown"] = 2

        def answer_both():
            seen.append((outer.informativeText(), app.activeModalWidget().informativeText()))
            app.activeModalWidget().button(QMessageBox.No).click()
            outer.button(QMessageBox.No).click()

        QTimer.singleShot(0, answer_both)
        panel.confirm(running, {"confirm_id": "k2", "cmd_id": "c_2", "summary": "press delete"})

    QTimer.singleShot(0, inner)
    panel.confirm(running, {"confirm_id": "k1", "cmd_id": "c_1", "summary": "press enter"})
    outer, nested = seen[0]
    assert "within 9 s" in outer
    assert "within 2 s" in nested


def test_no_typed_value_reaches_the_timeline_or_the_saved_history(panel, running):
    command(panel, "c_1", 'type "hello from Freefall"')
    command(panel, "c_2", "type hello from Freefall")  # the brain also takes the text bare or single-quoted
    command(panel, "c_3", "type 'hello from Freefall'")
    command(panel, "c_4", 'say "I opened Notepad"')
    assert panel.log.toPlainText().splitlines()[1:] == ["›  type text", "›  type text", "›  type text", "›  say"]
    assert "hello from Freefall" not in str(list(panel.steps.values()))


def test_the_panel_lists_the_last_three_tasks_with_result_duration_and_age(panel):
    now = time.time()
    panel.history[:] = [
        Task(at="18:00", result="Done", log="", request=f"task {n}", started=now - 120 * n, seconds=1.5 * n)
        for n in range(1, 5)
    ]
    panel.refresh_recent()
    shown = [label.text() for label in panel.findChildren(QLabel) if label.isVisibleTo(panel)]
    assert "task 1" in shown and "task 3" in shown
    assert "task 4" not in shown  # only the last three
    assert "1.5 s" in shown and "2 m" in shown


def test_the_panel_says_so_when_no_task_has_run(panel):
    panel.refresh_recent()
    assert "Nothing yet. Ask for something above." in [label.text() for label in panel.findChildren(QLabel)]


def test_see_all_opens_the_history_window(app, panel):
    panel.history[:] = [Task(at="18:00", result="Done", log="opened it", request="open notepad")]
    titles = []

    def look():
        dialog = app.activeModalWidget()
        titles.append(dialog.windowTitle())
        dialog.reject()

    QTimer.singleShot(0, look)
    [see_all] = [b for b in panel.findChildren(QPushButton) if b.text() == "See all"]
    see_all.click()
    assert titles == ["History • This session"]


def test_history_groups_tasks_under_day_headings(app, panel):
    now = time.time()
    panel.history[:] = [
        Task(at="18:00", result="Done", log="", request="today's task", started=now - 60),
        Task(at="17:00", result="Done", log="", request="yesterday's task", started=now - 86400 - 60),
        Task(at="16:00", result="Done", log="", request="an older task"),
    ]
    assert open_history(app, panel, rows) == [
        "Today",
        "18:00   Done    today's task",
        "Yesterday",
        "17:00   Done    yesterday's task",
        "Earlier",
        "16:00   Done    an older task",
    ]


def test_a_day_heading_is_never_selected_in_place_of_a_task(app, panel):
    panel.history[:] = [Task(at="18:00", result="Done", log="opened it", request="open notepad", started=time.time())]
    assert "opened it" in open_history(app, panel, lambda d: d.findChild(QTextBrowser).toPlainText())


def test_history_shows_the_six_clocks_and_the_waited_time_of_every_action(app, panel):
    panel.history[:] = [
        Task(
            at="18:00",
            result="Done",
            log="Opened Notepad.",
            request="open notepad",
            mode="dry-run",
            started=time.time(),
            seconds=2.4,
            steps=[
                Step(line="click 640 360", ms=[64.8, 0.5, 820.0, 7.6, None, None]),
                Step(line="type text", ms=[61.0, 0.4, 410.0, 1210.0, None, None], waited=900.0),
            ],
        )
    ]
    shown = open_history(app, panel, lambda d: d.findChild(QTextBrowser).toPlainText())
    assert "Today 18:00  ·  Dry-run  ·  2 actions  ·  2.4 s, 0.9 s of it waiting for you" in shown
    assert "    See   Send  Think    Act    App  Check    Total" in shown
    assert "  1  click 640 360                65      0    820      8      -      -   893 ms" in shown
    assert "waited 0.9 s for you" in shown
    assert "Opened Notepad." in shown


def test_copy_log_puts_every_action_and_its_time_on_the_clipboard(app, panel):
    panel.history[:] = [
        Task(
            at="18:00",
            result="Done",
            log="",
            request="open notepad",
            started=time.time(),
            steps=[Step(line="click 640 360", ms=[64.8, 0.5, 820.0, 7.6, None, None]), Step(line="type text")],
        )
    ]

    def copy(dialog):
        [item] = [b for b in dialog.findChildren(QPushButton) if b.text() == "Copy log"]
        item.click()
        return item.text()

    assert open_history(app, panel, copy) == "Copied"
    assert QApplication.clipboard().text() == "click 640 360\t0.89 s\ntype text\t0.00 s"


def test_copy_log_is_offered_only_for_a_task_with_actions(app, panel):
    panel.history[:] = [Task(at="18:00", result="Done", log="nothing ran", request="open notepad")]
    enabled = open_history(
        app, panel, lambda d: [b.isEnabled() for b in d.findChildren(QPushButton) if b.text() == "Copy log"]
    )
    assert enabled == [False]


def test_history_search_never_matches_a_clock_or_a_field_name(app, panel):
    panel.history[:] = [
        Task(at="18:00", result="Done", log="", request="open notepad", seconds=2.4, steps=[Step(line="click 1 2")])
    ]

    def look(dialog):
        from PySide6.QtWidgets import QLineEdit

        dialog.findChild(QLineEdit).setText("seconds")
        return rows(dialog)

    assert open_history(app, panel, look) == []


def test_a_finished_task_keeps_its_actions_and_its_waits_across_a_save(panel, tmp_path):
    from library import Library

    kept = Library(tmp_path / "data")
    kept.remember = True
    kept.history.append(
        Task(
            at="18:00",
            result="Done",
            log="Opened Notepad.",
            request="open notepad",
            mode="drive",
            started=1_765_000_000.0,
            seconds=2.4,
            steps=[Step(line="click 640 360", ms=[64.8, 0.5, 820.0, 7.6, None, None], waited=900.0)],
        )
    )
    kept.save()
    read = Library(tmp_path / "data")
    read.load()
    assert read.history == kept.history


def test_history_saved_before_actions_were_recorded_still_opens(app, panel, tmp_path):
    """A record written by an earlier Kitewake is four values: stamp, result, log, request."""
    import json

    import win32crypt
    from library import Library

    path = tmp_path / "old"
    payload = dict(
        notes={},
        routines=[],
        remember=True,
        history=[["17 Dec 18:00", "Done", "Opened Notepad.", "open notepad"]],
    )
    path.write_bytes(win32crypt.CryptProtectData(json.dumps(payload).encode(), "Kitewake", None, None, None, 1))
    old = Library(path)
    old.load()
    assert old.history == [Task(at="17 Dec 18:00", result="Done", log="Opened Notepad.", request="open notepad")]
    panel.history[:] = old.history
    shown = open_history(app, panel, lambda d: d.findChild(QTextBrowser).toPlainText())
    assert shown.splitlines()[0] == "Earlier 17 Dec 18:00"
    assert "Opened Notepad." in shown


def test_how_long_and_how_long_ago_are_said_the_way_the_mac_says_them():
    assert [duration(s) for s in (0.44, 9.2, 42.0, 300.0, 7200.0)] == ["0.4 s", "9.2 s", "42 s", "5 min", "2 h"]
    now = 1_765_000_000.0
    assert [age(now - s, now) for s in (5, 400, 7300)] == ["1 m", "6 m", "2 h"]
    assert age(now - 400000, now) == datetime.fromtimestamp(now - 400000).strftime("%a")  # older: the weekday
    assert age(0.0, now) == ""
    assert [day(now - s, now) for s in (60, 86400, 400000)] == ["Today", "Yesterday", "Earlier"]
    assert day(0.0, now) == "Earlier"


def test_a_command_line_keeps_its_numbers_and_loses_its_text():
    assert safe_line("click 640 360") == "click 640 360"
    assert safe_line("press ctrl+shift+n") == "press ctrl+shift+n"
    assert safe_line("open notepad") == "open notepad"
    assert [safe_line(line) for line in ('type "pw"', "type pw", "type 'pw'", 'type #3 "pw"')] == ["type text"] * 4
    # Every spelling the brain runs as typing: an alias, any case, no space before the quote.
    typed = ("write hunter2", 'type"hunter2"', "WRITE 'pw'", "Type pw")
    assert [safe_line(line) for line in typed] == ["type text"] * 4
    assert safe_line('done "it is open"') == "done"
    assert safe_line("open 'https://example.com/?token=secret'") == "open"


def test_a_long_request_is_cut_in_the_middle_for_a_recent_row():
    assert shorten("open notepad") == "open notepad"
    assert shorten("summarize the third paragraph of this page") == "summarize the …ph of this page"
