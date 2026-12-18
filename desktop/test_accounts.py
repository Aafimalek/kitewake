"""Claude Code and the Antigravity CLI are found where they install, never run, and lead to the key that works."""

import sys

import accounts
import pytest
from PySide6.QtWidgets import QApplication, QPushButton

INSTALLED = accounts.installed  # the real lookup; conftest replaces it for every test


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


def folders(tmp_path):
    return {name: str(tmp_path / name) for name in ("LOCALAPPDATA", "USERPROFILE", "APPDATA")}


def place(env, *parts):
    path = accounts.os.path.join(*parts)
    accounts.os.makedirs(accounts.os.path.dirname(path), exist_ok=True)
    open(path, "w").close()


@pytest.mark.parametrize(
    ("folder", "path", "name"),
    [
        (
            "LOCALAPPDATA",
            "Microsoft/WinGet/Packages/Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe/claude.exe",
            "Claude Code",
        ),
        ("USERPROFILE", ".local/bin/claude.exe", "Claude Code"),
        ("APPDATA", "npm/claude.cmd", "Claude Code"),
        ("LOCALAPPDATA", "agy/bin/agy.exe", "Antigravity"),
        (
            "LOCALAPPDATA",
            "Microsoft/WinGet/Packages/Google.AntigravityCLI_Microsoft.Winget.Source_8wekyb3d8bbwe/agy.exe",
            "Antigravity",
        ),
    ],
)
def test_each_install_place_is_found(tmp_path, folder, path, name):
    env = folders(tmp_path)
    assert INSTALLED(env) == []
    place(env, env[folder], path)
    assert [a.name for a in INSTALLED(env)] == [name]


def test_a_folder_named_like_a_pattern_is_read_literally(tmp_path):
    env = folders(tmp_path)
    env["USERPROFILE"] = str(tmp_path / "me [work]")
    place(env, env["USERPROFILE"], ".local/bin/claude.exe")
    assert [a.name for a in INSTALLED(env)] == ["Claude Code"]


def test_a_missing_folder_variable_or_a_folder_in_place_of_the_file_finds_nothing(tmp_path):
    env = folders(tmp_path)
    accounts.os.makedirs(accounts.os.path.join(env["APPDATA"], "npm", "claude.cmd"))
    del env["LOCALAPPDATA"]
    assert INSTALLED(env) == []


def test_this_pc_answers_without_running_anything(monkeypatch):
    import subprocess

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("an agent CLI was started"))
    assert set(INSTALLED()) <= set(accounts.AGENTS)


@pytest.mark.parametrize(("title", "vendor"), [("Add Anthropic key", "anthropic"), ("Add Gemini key", "gemini")])
def test_the_first_run_points_each_agent_to_its_key(app, monkeypatch, title, vendor):
    from main import Panel

    from freefall.first_model import default_model

    monkeypatch.setattr(accounts, "installed", lambda env=None: list(accounts.AGENTS))
    panel = Panel(testing=True)
    try:
        panel.onboard()
        w = panel.wizard
        words = " ".join(label.text() for label in w.findChildren(type(w.position)))
        assert all(agent.line in words for agent in accounts.AGENTS)
        next(b for b in w.findChildren(QPushButton) if b.text() == title).click()
        assert w.models.model.currentText() == f"{vendor}:{default_model(vendor)}"
        assert w.models.vendor.currentText() == vendor  # the key field is this vendor's
    finally:
        panel.wizard.close()
        panel.deleteLater()
