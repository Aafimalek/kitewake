"""Memory keeps the user's recent tasks and stated preferences, encrypted, and sends them with the next requests."""

import sys

import pytest
import recall
from library import Library
from PySide6.QtWidgets import QApplication

MODEL = "anthropic:claude-sonnet-4-6"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.mark.parametrize(
    ("text", "preference"),
    [
        ("Remember that I use Arc", "I use Arc"),
        ("remember: reply in French", "reply in French"),
        ("I prefer dark mode", "I prefer dark mode"),
        ("always reply in French", "always reply in French"),
        ("My name is Sam", "My name is Sam"),
        ("open Notepad", None),
        ("Can you remember this?", None),
    ],
)
def test_a_stated_preference_is_found(text, preference):
    assert recall.stated_preference(text) == preference


def test_secrets_are_never_remembered():
    contents = recall.empty()
    for task in ("my password is hunter2", "use the api key I gave you", "log in with token abc"):
        recall.record(contents, task, 1)
    assert contents == recall.empty()
    recall.record(contents, "paste sk2x9Q81mZpL0aB7cD4eF6gH in the box", 2)  # a key-shaped word is dropped
    assert contents["tasks"][0]["text"] == "paste in the box"
    assert recall.clean("a " * 300).startswith("a a") and len(recall.clean("a " * 300)) == recall.MAX_ENTRY_CHARS


def test_tasks_stay_newest_first_without_repeats_and_capped():
    contents = recall.empty()
    for n in range(15):
        recall.record(contents, f"task {n}", n)
    recall.record(contents, "TASK 3", 20)
    texts = [e["text"] for e in contents["tasks"]]
    assert texts[0] == "TASK 3" and texts.count("task 3") == 0 and len(texts) == recall.MAX_TASKS
    recall.record(contents, "I prefer the keyboard", 21)
    assert recall.context(contents) == (
        "Stated preferences: I prefer the keyboard\nRecent tasks (newest first): I prefer the keyboard | TASK 3 | "
        + " | ".join(f"task {n}" for n in range(14, 4, -1))
    )
    assert len(recall.context({"tasks": [{"text": "x" * 200, "at": 0}] * 12, "preferences": []})) == 1500


def test_a_damaged_memory_reads_as_empty():
    for data in ({}, {"tasks": "x"}, {"tasks": [{"text": "a"}], "preferences": []}, None):
        assert recall.valid(data) == recall.empty()
    good = {"tasks": [{"text": "a", "at": 1}], "preferences": []}
    assert recall.valid(good) == {"tasks": [{"text": "a", "at": 1.0}], "preferences": []}


def test_memory_survives_a_relaunch_encrypted(tmp_path):
    first = Library(tmp_path / "library.dat")
    recall.record(first.recall, "open the weekly report", 5)
    first.save()
    assert b"weekly" not in (tmp_path / "library.dat").read_bytes()  # DPAPI, not plain text
    again = Library(tmp_path / "library.dat")
    again.load()
    assert again.recall["tasks"][0]["text"] == "open the weekly report"


def test_notes_come_first_and_memory_fills_what_is_left_of_2000(tmp_path):
    library = Library(tmp_path / "library.dat")
    library.notes = {"*": "n" * 990, "notepad": "m" * 990}
    for n in range(12):
        recall.record(library.recall, "open report " * 16 + str(n), n)  # words, not a key-shaped run
    sent = library.memory("Notepad", True)
    assert len(sent) == 2000 and sent.startswith("n" * 990 + "\n" + "m" * 990 + "\n")
    assert library.memory("Notepad", False) == "n" * 990 + "\n" + "m" * 990


@pytest.fixture
def panel(app, monkeypatch):
    from main import Panel

    panel = Panel(testing=True)
    panel.prefs["model"] = MODEL
    panel.load()
    requests = []
    monkeypatch.setattr(type(panel), "start", lambda self, job, status: requests.append(job.engine.req))
    panel.requests = requests
    yield panel
    panel.deleteLater()


def submit(panel, text):
    panel.ask.setText(text)
    panel.submit()
    return panel.requests[-1]


def test_each_request_carries_the_earlier_tasks_and_is_remembered_after(panel):
    first = submit(panel, "I prefer the keyboard")
    assert first.memory == ""  # nothing earlier
    second = submit(panel, "open the weekly report")
    assert (
        second.memory == "Stated preferences: I prefer the keyboard\nRecent tasks (newest first): I prefer the keyboard"
    )
    again = Library(panel.library.path)
    again.load()
    assert [e["text"] for e in again.recall["tasks"]] == ["open the weekly report", "I prefer the keyboard"]


def test_literal_dictation_is_not_shared_with_the_next_planner_request(panel):
    submit(panel, "Dictate. Meet me at the library, please.")
    submit(panel, "type hello")
    assert submit(panel, "summarize the page").memory == ""


def test_memory_off_neither_keeps_nor_sends(panel):
    submit(panel, "open the weekly report")
    panel.prefs["recall"] = False
    req = submit(panel, "open Notepad")
    assert req.memory == "" and len(panel.library.recall["tasks"]) == 1


def test_settings_shows_what_is_remembered_and_forgets_it(panel, app):
    from settings import Settings

    submit(panel, "open the weekly report")
    dialog = Settings(panel, panel.prefs, panel.library)
    tab = next(dialog.tabs.widget(i) for i in range(dialog.tabs.count()) if dialog.tabs.tabText(i) == "Memory")
    assert tab.remembered.text() == "Recent tasks (newest first): open the weekly report"
    tab.forget.click()
    assert tab.remembered.text() == "Nothing remembered yet." and not tab.forget.isEnabled()
    again = Library(panel.library.path)
    again.load()
    assert again.recall == recall.empty()
    dialog.deleteLater()


def test_test_panels_never_touch_the_users_library(panel):
    import os

    assert not str(panel.library.path).startswith(os.environ["LOCALAPPDATA"] + os.sep + "FreefallWindows")
