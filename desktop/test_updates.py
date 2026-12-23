"""The update check asks GitHub only when the user did, the diagnostic report keeps keys and requests out,
and the log rotates with every line redacted. conftest.py answers the releases API and moves the log to a
directory of each test's own."""

import sys
import time

import pytest
import updates
from engine import Request
from identity import VERSION
from prefs import PREFS
from PySide6.QtCore import QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from test_prefs import field

import logs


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


# One release past whatever desktop/identity.py says, so bumping the version never stales these tests.
MAJOR, MINOR, PATCH = updates.version(VERSION)
NEWER = f"{MAJOR}.{MINOR + 1}.0"


def published(tag, draft=False, prerelease=False):
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease}


def settings(app, panel, change):
    """Open Settings, let change(dialog) touch its fields, and save."""

    def edit():
        dialog = app.activeModalWidget()
        change(dialog)
        dialog.save()

    QTimer.singleShot(0, edit)
    panel.configure()


def answer_boxes(monkeypatch, press=None):
    """Press the button named `press` on every message box, so no test waits for a person. Returns the boxes."""
    seen = []

    def shown(box):
        seen.append(box)
        for choice in box.buttons():
            if press and choice.text().replace("&", "") == press:
                choice.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", shown)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.Ok))
    return seen


def came_back(app, panel):
    """Pump the GUI until the check on its way back has been shown."""
    for _ in range(3000):
        if not panel.checking:
            return
        app.processEvents()
        time.sleep(0.001)
    raise AssertionError("the update check never came back")


def check_from_the_tray(app, panel):
    action = next(a for a in panel.tray.menu.actions() if a.text() == "Check for updates…")
    action.trigger()
    came_back(app, panel)


# ----------------------------------------------------------------- the rules


def test_a_version_is_compared_as_numbers_and_never_as_text():
    assert updates.newer("0.10.0", "0.9.0")
    assert updates.newer("1.0.0", "0.99.99")
    assert not updates.newer("0.9.0", "0.10.0")
    assert not updates.newer("0.5.0", "0.5.0")  # the same build is not an update
    assert not updates.newer("0.5", "0.4.0")  # two parts is not a version
    assert not updates.newer("0.05.0", "0.4.0")  # a leading zero is not a version


def test_only_a_published_desktop_release_newer_than_this_one_is_offered():
    payload = [
        published("desktop-v9.9.9", draft=True),
        published("desktop-v8.8.8", prerelease=True),
        published("v7.7.7"),  # the brain's own release tag, never a Kitewake build
        published("desktop-v0.4.0"),  # older
        published("desktop-v0.5.0"),  # the running one
        published("desktop-v0.6.1"),
        published("desktop-v0.6.0"),
    ]
    assert updates.pick(payload, (0, 5, 0))["tag_name"] == "desktop-v0.6.1"
    assert updates.pick([published("desktop-v0.5.0")], (0, 5, 0)) is None
    assert updates.pick([], (0, 5, 0)) is None


def test_a_github_error_is_refused_instead_of_read_as_no_releases():
    with pytest.raises(updates.Refused, match="API rate limit exceeded"):
        updates.pick({"message": "API rate limit exceeded", "documentation_url": "…"}, (0, 5, 0))
    with pytest.raises(updates.Refused, match="not a list of releases"):
        updates.pick("releases", (0, 5, 0))


def test_a_release_page_is_built_from_the_tag_kitewake_matched():
    found = updates.Newer("0.6.1", "desktop-v0.6.1")
    assert found.page == "https://github.com/Aafimalek/kitewake/releases/tag/desktop-v0.6.1"


def test_the_daily_check_waits_a_day_and_a_click_never_waits():
    now = 1_000_000.0
    assert not updates.due(False, 0, now)  # off: never, however long it has been
    assert updates.due(True, 0, now)  # on and never checked
    assert not updates.due(True, now - 3600, now)
    assert updates.due(True, now - updates.DAY, now)
    assert updates.due(True, now + 7200, now)  # the clock moved back: check rather than lock out


# ------------------------------------------------------------------- the app


def test_the_daily_check_is_on_until_personalize_turns_it_off(app, panel, github, monkeypatch):
    answer_boxes(monkeypatch)
    assert PREFS["updates"] is True
    settings(app, panel, lambda dialog: None)  # saved without touching the box: no choice was made
    assert not panel.prefs.stored("updates")
    panel.check_updates(daily=True)
    came_back(app, panel)
    assert github.asked == 1

    settings(app, panel, lambda dialog: field(dialog, "Check GitHub for a newer Kitewake once a day").setChecked(False))
    panel.prefs["update_checked"] = 0.0
    panel.check_updates(daily=True)
    came_back(app, panel)
    assert github.asked == 1 and panel.prefs["updates"] is False


def test_check_for_updates_in_the_tray_names_the_newer_version_and_opens_its_page(app, panel, github, monkeypatch):
    github.payload = [published("desktop-v" + NEWER)]
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    boxes = answer_boxes(monkeypatch, press="Open release page")

    check_from_the_tray(app, panel)

    assert github.asked == 1
    [box] = boxes
    assert NEWER in box.text() and VERSION in box.text()
    assert opened == [f"https://github.com/Aafimalek/kitewake/releases/tag/desktop-v{NEWER}"]


def test_a_check_the_user_asked_for_says_when_there_is_nothing_newer(app, panel, github, monkeypatch):
    github.payload = []
    boxes = answer_boxes(monkeypatch)

    check_from_the_tray(app, panel)

    [box] = boxes
    assert "newest" in box.text()


def test_a_check_the_user_asked_for_says_why_github_refused(app, panel, github, monkeypatch):
    github.payload = {"message": "API rate limit exceeded"}
    boxes = answer_boxes(monkeypatch)

    check_from_the_tray(app, panel)

    [box] = boxes
    assert "API rate limit exceeded" in box.text()


def test_the_daily_check_stays_quiet_when_there_is_nothing_newer(app, panel, github, monkeypatch):
    panel.prefs["updates"] = True
    github.payload = []
    boxes = answer_boxes(monkeypatch)

    panel.check_updates(daily=True)
    came_back(app, panel)

    assert github.asked == 1
    assert boxes == []


def test_the_daily_check_names_a_newer_version_but_not_over_a_running_task(app, panel, github, monkeypatch):
    panel.prefs["updates"] = True
    github.payload = [published("desktop-v" + NEWER)]
    boxes = answer_boxes(monkeypatch)

    panel.job = object()  # a task is running
    panel.check_updates(daily=True)
    came_back(app, panel)
    assert github.asked == 1 and boxes == []

    panel.job = None
    panel.prefs["update_checked"] = 0
    panel.check_updates(daily=True)
    came_back(app, panel)
    [box] = boxes
    assert NEWER in box.text()


def test_an_off_saved_by_an_earlier_version_stays_off(app, panel, github, monkeypatch):
    answer_boxes(monkeypatch)
    panel.prefs["updates"] = False
    panel.prefs["onboarding"] = "done"
    panel.launch(show=False)

    panel.daily.timeout.emit()
    came_back(app, panel)
    assert github.asked == 0

    panel.prefs["updates"] = True
    panel.daily.timeout.emit()
    came_back(app, panel)
    assert github.asked == 1


def test_the_daily_check_asks_github_once_a_day(app, panel, github, monkeypatch):
    panel.prefs["updates"] = True
    answer_boxes(monkeypatch)

    panel.check_updates(daily=True)
    came_back(app, panel)
    panel.check_updates(daily=True)
    came_back(app, panel)
    assert github.asked == 1

    panel.prefs["update_checked"] = time.time() - updates.DAY - 1
    panel.check_updates(daily=True)
    came_back(app, panel)
    assert github.asked == 2


# --------------------------------------------------------- report and the log


def test_the_diagnostic_report_leaves_out_the_saved_key_and_the_request(app, panel, monkeypatch, credentials):
    from engine import credential

    credential("openai", "nonrandomsavedsecret")
    assert credentials  # the key really is in the store the app reads
    logs.log.error("provider refused: key=nonrandomsavedsecret for “email my bank the password”")
    panel.prefs["model"] = "openai:gpt-6-luna"
    answer_boxes(monkeypatch)

    def press_copy(dialog):
        next(w for w in dialog.findChildren(QPushButton) if w.text() == "Copy diagnostic report").click()

    QTimer.singleShot(0, lambda: (press_copy(app.activeModalWidget()), app.activeModalWidget().reject()))
    panel.configure()

    text = QApplication.clipboard().text()
    assert "nonrandomsavedsecret" not in text
    assert "email my bank" not in text
    assert "openai:gpt-6-luna" in text and "key saved" in text
    assert "ChatGPT speed: Balanced" in text
    assert "provider refused" in text  # the error itself is still there to read


def test_a_task_result_reaches_the_log_without_what_was_asked(app, kitewake_log):
    from job import Job

    job = Job(Request("email my bank the password", mode="guide"))

    async def finished():
        job.result = "Done"

    job.work = finished
    job.run()

    written = kitewake_log.read_text(encoding="utf8")
    assert "guide task Done" in written
    assert "email my bank" not in written


def test_a_failure_reaches_the_log_and_the_log_rotates_with_the_key_scrubbed(tmp_path, monkeypatch, credentials):
    from engine import credential

    credential("anthropic", "nonrandomsavedsecret")  # saved keys are not in the environment between tasks
    monkeypatch.setattr(logs, "CAP", 2048)
    folder = tmp_path / "rotate"
    path = logs.start(folder)
    try:
        logs.log.error("provider refused Authorization: Bearer sk-not-a-real-key-0123456789")
        logs.log.error("provider refused: nonrandomsavedsecret was rejected")
        written = path.read_text(encoding="utf8")
        assert "sk-not-a-real-key" not in written and "Bearer [redacted]" in written
        assert "nonrandomsavedsecret" not in written
        for n in range(400):
            logs.log.info("task Done, dry-run mode %s", n)
        assert sorted(p.name for p in folder.iterdir()) == [
            "kitewake.log",
            "kitewake.log.1",
            "kitewake.log.2",
            "kitewake.log.3",
        ]
        assert all(p.stat().st_size <= logs.CAP for p in folder.iterdir())
        assert logs.tail(1)[0].endswith("task Done, dry-run mode 399")
    finally:
        logs.stop()
