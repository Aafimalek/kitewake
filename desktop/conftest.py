"""Every desktop test runs on a PC with no saved keys, no key variables, no Codex sign-in, no Ollama, no sign-in entry and no agent apps.

Keys live in a dict instead of Windows Credential Manager, a key check never reaches the network, the update
check never reaches GitHub, Kitewake's log goes to a directory of the test's own, and the speech voices are
stand-ins, so no test lists the real ones or reads anything aloud.
"""

import os
from types import SimpleNamespace

import pytest

VOICES = ["Microsoft David Desktop", "Microsoft Zira Desktop"]


def pytest_configure(config):
    config.addinivalue_line("markers", "real_credentials: uses the real Windows Credential Manager")


class Spoken:
    """A stand-in for a Windows speech voice. It records the lines it was given instead of playing them."""

    def __init__(self, name, rate):
        self.name, self.rate, self.lines = name, rate, []

    def Speak(self, text, flags):  # the name SAPI gives it
        self.lines.append((text, flags))


@pytest.fixture(autouse=True)
def sapi(monkeypatch):
    """Every voice made while this test runs, in the order they were made."""
    import voices

    made = []

    def speaker(name, rate):
        made.append(Spoken(name, rate))
        return made[-1]

    monkeypatch.setattr(voices, "names", lambda: list(VOICES))
    monkeypatch.setattr(voices, "speaker", speaker)
    return made


@pytest.fixture(autouse=True)
def paint_errors():
    """A window's paint code logs its errors instead of raising them (widgets.painted), so a test that caused one
    fails here."""
    import logging

    failed = []
    handler = logging.Handler(logging.ERROR)
    handler.emit = lambda record: (
        failed.append(record.getMessage()) if str(record.msg).startswith("Painting ") else None
    )
    log = logging.getLogger("kitewake")
    log.addHandler(handler)
    yield failed
    log.removeHandler(handler)
    assert not failed, failed[0]


@pytest.fixture(autouse=True)
def full_motion(monkeypatch):
    """Windows' Animation effects on, whatever this PC's setting. A test turns them off with `reduced[0] = True`."""
    import motion

    reduced = [False]
    monkeypatch.setattr(motion, "reduced", lambda: reduced[0])
    return reduced


@pytest.fixture(autouse=True)
def sign_in(monkeypatch):
    """The Run key that opens Kitewake at sign-in, moved to a key of its own so no test touches the real one."""
    import uuid
    import winreg

    import startup

    key = r"Software\KitewakeTests\Run-" + uuid.uuid4().hex
    monkeypatch.setattr(startup, "RUN", key)
    yield key
    for path in (key, key.rpartition("\\")[0]):  # then the parent, once no other test holds a key in it
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            pass  # never created, or still in use


@pytest.fixture(autouse=True)
def github(monkeypatch):
    """The releases API, answered from `payload` instead of the network. `asked` counts the calls made."""
    import updates

    feed = SimpleNamespace(payload=[], asked=0)

    def releases(timeout=updates.TIMEOUT):
        feed.asked += 1
        return feed.payload

    monkeypatch.setattr(updates, "releases", releases)
    return feed


@pytest.fixture(autouse=True)
def kitewake_log(tmp_path):
    """Kitewake's rotating log, in this test's own directory. Only main() opens the real one."""
    import logs

    path = logs.start(tmp_path / "logs")
    yield path
    logs.stop()  # Windows keeps an open file undeletable


@pytest.fixture(autouse=True)
def credentials(request, monkeypatch):
    """The saved keys, by Credential Manager target name."""
    import accounts
    import choice
    import keycheck
    import pywintypes
    import win32cred

    from freefall.config import DEFAULT_KEY_ENVS

    for name in [n for names in DEFAULT_KEY_ENVS.values() for n in names]:
        monkeypatch.delenv(name, raising=False)
    for name in list(os.environ):
        if name.startswith("FREEFALL_") and (name.endswith("_BASE_URL") or name.startswith("FREEFALL_ALLOW_CLEAR")):
            monkeypatch.delenv(name)
    monkeypatch.setattr(choice, "chatgpt_signed_in", lambda: False)
    monkeypatch.setattr(choice, "chatgpt_models", lambda: {})
    monkeypatch.setattr(choice, "ollama_models", lambda: [])
    monkeypatch.setattr(accounts, "installed", lambda env=None: [])  # no Claude Code or Antigravity CLI
    monkeypatch.setattr(keycheck, "status_of", lambda url, headers: None)
    saved = {}
    if request.node.get_closest_marker("real_credentials"):
        return saved

    def missing():
        return pywintypes.error(1168, "CredRead", "Element not found.")

    def read(target, kind):
        if target not in saved:
            raise missing()
        return {"CredentialBlob": saved[target].encode("utf-16-le")}

    def write(credential, flags):
        saved[credential["TargetName"]] = credential["CredentialBlob"]

    def delete(target, kind):
        if saved.pop(target, None) is None:
            raise missing()

    monkeypatch.setattr(win32cred, "CredRead", read)
    monkeypatch.setattr(win32cred, "CredWrite", write)
    monkeypatch.setattr(win32cred, "CredDelete", delete)
    return saved
