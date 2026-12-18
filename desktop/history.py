"""The History and Routines windows: search, reuse, preview and delete past tasks and saved routines."""

import time

from engine import DEMO
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QTextBrowser,
    QVBoxLayout,
)
from tasks import CLOCKS, day, duration, pace
from widgets import button

HEADER = "  #  " + "Action".ljust(24) + "".join(name.rjust(7) for name, _ in CLOCKS) + "Total".rjust(9)


def actions(task):
    """One line per action: the command line, its six clocks in ms, and what it cost."""
    lines = [HEADER]
    for number, step in enumerate(task.steps, 1):
        clocks = "".join(("-" if value is None else f"{value:.0f}").rjust(7) for value in step.ms)
        lines.append(f"{number:>3}  {(step.line or 'not done')[:24]:<24}{clocks}{pace(step.total):>9}")
        if step.waited:
            lines.append(f"{'':>5}waited {duration(step.waited / 1000)} for you")
    return lines


def report(task):
    """What one task did, in the order the Mac window shows it: when and how long, the actions, the activity."""
    parts = [f"{day(task.started, time.time())} {task.at}"]
    if task.mode:
        parts.append(task.mode.capitalize())
    if task.steps:
        parts.append(f"{len(task.steps)} action{'' if len(task.steps) == 1 else 's'}")
    if task.seconds:
        waited = f", {duration(task.waited / 1000)} of it waiting for you" if task.waited else ""
        parts.append(duration(task.seconds) + waited)
    meta = "  ·  ".join(parts)
    return "\n".join([meta, ""] + (actions(task) + [""] if task.steps else []) + [task.log])


def show_history(panel, routines=False):
    dlg = QDialog(panel)
    dlg.setWindowTitle(
        "Saved routines" if routines else "History • " + ("Encrypted" if panel.library.remember else "This session")
    )
    dlg.resize(515, 475) if routines else dlg.resize(780, 520)  # room for the clocks of each action
    layout = QVBoxLayout(dlg)
    search = QLineEdit()
    search.setPlaceholderText("Search routines" if routines else "Search tasks and replies")
    items = QListWidget()
    detail = QTextBrowser()
    if not routines:
        detail.setStyleSheet("font-family:'Cascadia Mono','Consolas',monospace")  # the clocks line up
    layout.addWidget(search)
    layout.addWidget(items)
    layout.addWidget(detail)
    buttons = QHBoxLayout()
    layout.addLayout(buttons)
    data = panel.library.routines if routines else panel.history

    def matches(row):
        term = search.text().casefold()
        return term in (str(row) if routines else row.request + "\n" + row.log).casefold()

    def selected():
        item = items.currentItem()
        return item.data(Qt.UserRole) if item else None

    def refresh():
        items.clear()
        heading = None
        now = time.time()
        for i, row in enumerate(data):
            if not matches(row):
                continue
            if not routines and (today := day(row.started, now)) != heading:
                heading = today
                head = QListWidgetItem(heading)
                head.setFlags(Qt.NoItemFlags)
                items.addItem(head)
            item = QListWidgetItem(
                row["name"] + "   ·   " + row["plan"]["target"]
                if routines
                else f"{row.at}   {row.result}    {(row.request or 'Live voice')[:48]}"
                + (f"   {duration(row.seconds)}" if row.seconds else "")
            )
            item.setData(Qt.UserRole, i)
            items.addItem(item)
        for position in range(items.count()):  # never a day heading
            if items.item(position).data(Qt.UserRole) is not None:
                items.setCurrentRow(position)
                break
        show()

    def show():
        index = selected()
        if index is None:
            detail.setPlainText(
                "No matches."
                if data
                else (
                    "Finish a repeatable task in a private app and choose Save routine. Only eligible steps can be saved."
                    if routines
                    else "Your recent tasks will appear here."
                )
            )
        else:
            row = data[index]
            if routines:
                plan = row["plan"]
                detail.setPlainText(
                    plan["request"]
                    + f"\n\n{len(plan['steps'])} steps. Preview uses Dry-run. The planner can take over if the app changes. To act, select Background and enter run "
                    + row["name"]
                    + "."
                )
            else:
                detail.setPlainText(report(row))
        use.setEnabled(
            index is not None and not panel.job and (panel.planner != DEMO if routines else bool(data[index].request))
        )
        remove.setEnabled(index is not None)
        if copy:
            copy.setEnabled(index is not None and bool(data[index].steps))
            copy.setText("Copy log")

    def reuse():
        index = selected()
        if index is None or panel.job:
            return
        row = data[index]
        dlg.accept()
        if routines:
            panel.target.setCurrentText(row["plan"]["target"])
            panel.ask.setText("run " + row["name"])
            panel.group.buttons()[0].click()
            panel.submit(routine=True)
        else:
            panel.ask.setText(row.request)
            panel.ask.setFocus()

    def copy_log():
        index = selected()
        if index is None:
            return
        task = data[index]
        QApplication.clipboard().setText("\n".join(f"{step.line}\t{step.total / 1000:.2f} s" for step in task.steps))
        copy.setText("Copied")

    def delete(all_rows=False):
        index = selected()
        if index is None and not all_rows:
            return
        if (
            QMessageBox.question(
                dlg,
                "Kitewake",
                "Clear all history?" if all_rows else "Delete this entry?",
                defaultButton=QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        old = data.copy()
        if all_rows:
            data.clear()
        else:
            data.pop(index)
        if (routines or panel.library.remember) and not panel.persist():
            data[:] = old
        if not panel.job and not routines:
            panel.show_activity()
            panel.copy_answer.hide()
            panel.last_answer = ""
            panel.candidate = None
            panel.save_plan.hide()
        if not routines:
            panel.refresh_recent()
        refresh()

    use = button("Preview" if routines else "Reuse prompt", reuse, "run")
    remove = button("Delete", lambda: delete())
    copy = None if routines else button("Copy log", copy_log)
    buttons.addWidget(remove)
    if not routines:
        buttons.addWidget(button("Clear all", lambda: delete(True)))
        buttons.addWidget(copy)
    buttons.addStretch()
    buttons.addWidget(use)
    items.currentRowChanged.connect(show)
    search.textChanged.connect(refresh)
    refresh()
    dlg.exec()
    dlg.deleteLater()
