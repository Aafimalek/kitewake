"""Insert types the last reply into the field the user was in: one line through the safety gate, in this mode."""

import asyncio
import sys
from types import SimpleNamespace

import pytest
from engine import DEMO, Desktop, Request, credential
from PySide6.QtWidgets import QApplication
from test_first_model import launched  # noqa: F401  (fixture)

MODEL = "anthropic:claude-sonnet-4-6"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.mark.parametrize(
    "req",
    [
        Request("Paris", DEMO, insert=True),
        Request("Paris", MODEL, "guide", insert=True),
        Request("Paris", MODEL, live="gemini-live:gemini-live-1", insert=True),
    ],
)
def test_insert_needs_a_real_model_and_a_mode_that_types(req):
    with pytest.raises(ValueError, match="Insert types into an app"):
        req.validate()


def test_an_insert_asks_no_planner_and_needs_no_planner_key(launched):  # noqa: F811
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(Desktop(Request("Paris", MODEL, insert=True), lambda *a: None).run())
    [(*flags, mode, target, recipients, screen)] = launched
    assert mode == "dry-run" and recipients == "Kitewake on this PC (Insert, no model)"
    launched.clear()
    credential("openai", "test key 4821")  # the cloud safety check needs its own key
    with pytest.raises(OSError, match="no worker"):
        asyncio.run(Desktop(Request("Paris", MODEL, insert=True, decision="openai:gpt-6-luna"), lambda *a: None).run())
    assert launched[0][-2] == "openai:gpt-6-luna"  # the safety check still sees the frame


def finish(lines=None, error=None, refused=False):
    """Run start_insert against a session whose insert job ends with lines, raises error, or is refused."""

    async def run():
        desktop = Desktop(Request("Paris", MODEL, insert=True), lambda *a: None)

        async def job():
            if error:
                raise error
            return lines

        async def insert_answer(text):
            assert text == "Paris"
            return None if refused else asyncio.create_task(job())

        desktop.session = SimpleNamespace(insert_answer=insert_answer)
        await desktop.start_insert()
        await asyncio.wait_for(desktop.finished.wait(), 5)
        return desktop.result

    return asyncio.run(run())


def test_an_insert_is_done_only_when_the_line_ran():
    assert finish(['type "Paris" (ok)']) == "Done"
    assert finish(['type "Paris" (denied: the focused element is a password field)']) == "Failed"
    assert finish([]) == "Failed"
    assert finish(error=RuntimeError("stopped")) == "Failed"
    assert finish(refused=True) == "Failed"


@pytest.fixture
def panel(app, tmp_path):
    from main import Panel

    panel = Panel(testing=True)
    panel.library.path = tmp_path / "library"
    panel.prefs["model"] = MODEL
    panel.load()
    yield panel
    panel.job = None
    panel.deleteLater()


def test_insert_reply_types_the_last_reply_and_keeps_it(panel, monkeypatch):
    started = []
    monkeypatch.setattr(type(panel), "start", lambda self, job, status: started.append((job.engine.req, status)))
    panel.job = SimpleNamespace(engine=SimpleNamespace(req=SimpleNamespace(live="")))
    panel.speak("Paris is the capital.")
    panel.job = None
    assert panel.insert_answer.isVisibleTo(panel) and panel.copy_answer.isVisibleTo(panel)
    panel.insert_answer.click()
    [(req, status)] = started
    assert (req.text, req.insert, req.mode, status) == ("Paris is the capital.", True, "dry-run", "Inserting")
    assert panel.history == []


def test_the_demo_offers_no_insert_and_guide_refuses_it(panel, monkeypatch):
    started = []
    monkeypatch.setattr(type(panel), "start", lambda self, job, status: started.append(job))
    panel.job = SimpleNamespace(engine=SimpleNamespace(req=SimpleNamespace(live="")))
    panel.speak("Paris")
    panel.job = None
    next(b for b in panel.group.buttons() if b.property("mode") == "guide").click()
    panel.insert_reply()
    assert started == [] and "Insert types into an app" in panel.log.toPlainText()
    panel.prefs["model"] = DEMO
    panel.load()
    panel.job = SimpleNamespace(engine=SimpleNamespace(req=SimpleNamespace(live="")))
    panel.speak("A scripted reply")
    panel.job = None
    assert not panel.insert_answer.isVisibleTo(panel)


def test_a_finished_insert_says_what_happened_and_keeps_the_reply(panel):
    import time

    from job import Job

    panel.last_answer = "Paris"
    panel.began = time.monotonic()
    for mode, result, words in [
        ("dry-run", "Done", "Dry run: planned, nothing typed"),
        ("drive", "Done", "Inserted"),
        ("dry-run", "Failed", "Insert did not run"),
    ]:
        job = Job(Request("Paris", MODEL, mode, insert=True))
        job.result = result
        panel.job = job
        panel.complete()
        assert panel.log.toPlainText().endswith(words)
        assert panel.last_answer == "Paris" and panel.history == []
