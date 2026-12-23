"""What a finished job leaves behind. desktop/tools/soak.py measures the whole process over hundreds of jobs."""

import gc
import sys
import weakref

import pytest
from engine import Desktop, Request
from job import Job
from PySide6.QtWidgets import QApplication
from test_first_model import wait_until
from widgets import Background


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


def freed(app, refs):
    app.processEvents()
    gc.collect()
    return [ref() for ref in refs] == [None] * len(refs)


def test_a_finished_task_is_not_kept(app, panel, monkeypatch):
    """Each one held its session, with the last screenshots, until Kitewake quit: 0.4 MB and more a task."""

    async def connect(self):
        return "Done"

    monkeypatch.setattr(Desktop, "connect", connect)
    engines = []
    for _ in range(3):
        job = Job(Request("scroll down", "ollama:fixture"))
        engines.append(weakref.ref(job.engine))
        panel.start(job, "Permission")
        del job
        wait_until(app, lambda: panel.job is None)
    assert panel.history[0].result == "Done"
    assert freed(app, engines)


def test_a_finished_dictation_or_spoken_update_is_not_kept(app, panel, monkeypatch):
    async def record(self):
        raise ValueError("Hold the mic button while you speak.")

    monkeypatch.setattr(Job, "record", record)
    panel.talk()
    engines = [weakref.ref(panel.job.engine)]
    wait_until(app, lambda: panel.job is None)
    panel.listen_for_update(False)
    engines.append(weakref.ref(panel.listening.engine))
    wait_until(app, lambda: panel.listening is None)
    assert freed(app, engines)


def test_an_answered_background_question_is_not_kept(app, panel):
    class Answer:
        pass

    answers, seen = [], []

    def then(answer):
        answers.append(weakref.ref(answer))
        seen.append(True)
        app.processEvents()  # as a dialog it opens does

    Background(Answer, then, panel)
    wait_until(app, lambda: seen)
    assert freed(app, answers)
    assert not panel.findChildren(Background)
