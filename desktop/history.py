"""The History and Routines windows: search, reuse, preview and delete past tasks and saved routines."""

from engine import DEMO
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QListWidget, QMessageBox, QTextBrowser, QVBoxLayout
from widgets import button


def show_history(panel, routines=False):
    dlg = QDialog(panel)
    dlg.setWindowTitle(
        "Saved routines" if routines else "History • " + ("Encrypted" if panel.library.remember else "This session")
    )
    dlg.resize(515, 475)
    layout = QVBoxLayout(dlg)
    search = QLineEdit()
    search.setPlaceholderText("Search routines" if routines else "Search tasks and replies")
    items = QListWidget()
    detail = QTextBrowser()
    layout.addWidget(search)
    layout.addWidget(items)
    layout.addWidget(detail)
    buttons = QHBoxLayout()
    layout.addLayout(buttons)
    data = panel.library.routines if routines else panel.history
    visible = []

    def selected():
        i = items.currentRow()
        return visible[i] if 0 <= i < len(visible) else None

    def refresh():
        items.clear()
        visible.clear()
        for i, row in enumerate(data):
            if search.text().casefold() not in str(row).casefold():
                continue
            visible.append(i)
            items.addItem(
                row["name"] + "   ·   " + row["plan"]["target"]
                if routines
                else f"{row[0]}   {row[1]}    {(row[3] or 'Live voice')[:48]}"
            )
        items.setCurrentRow(0)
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
                detail.setPlainText(row[2])
        use.setEnabled(
            index is not None and not panel.job and (panel.planner != DEMO if routines else bool(data[index][3]))
        )
        remove.setEnabled(index is not None)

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
            panel.ask.setText(row[3])
            panel.ask.setFocus()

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
            panel.log.clear()
            panel.copy_answer.hide()
            panel.last_answer = ""
            panel.candidate = None
            panel.save_plan.hide()
        refresh()

    use = button("Preview" if routines else "Reuse prompt", reuse, "run")
    remove = button("Delete", lambda: delete())
    buttons.addWidget(remove)
    if not routines:
        buttons.addWidget(button("Clear all", lambda: delete(True)))
    buttons.addStretch()
    buttons.addWidget(use)
    items.currentRowChanged.connect(show)
    search.textChanged.connect(refresh)
    refresh()
    dlg.exec()
    dlg.deleteLater()
