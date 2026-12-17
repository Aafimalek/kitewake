"""Every desktop test runs on a PC with no saved keys, no key variables, no Codex sign-in and no Ollama.

Keys live in a dict instead of Windows Credential Manager, and a key check never reaches the network.
"""

import os

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "real_credentials: uses the real Windows Credential Manager")


@pytest.fixture(autouse=True)
def credentials(request, monkeypatch):
    """The saved keys, by Credential Manager target name."""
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
    monkeypatch.setattr(choice, "ollama_models", lambda: [])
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
