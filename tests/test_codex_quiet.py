"""Codex adds none of its own tools or texts to Kitewake's requests (chatgpt.QUIET, write_catalog).

What the settings do was checked against Codex 0.180 with a local stand-in for the model's server: without them each
request carried 16,000 characters of tools and 6,000 of texts about agents and skills, with them none. These tests hold
what Kitewake asks for, and that a Codex that does not know it still runs. No network, no model, no real Codex.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from freefall.providers import chatgpt
from freefall.providers.base import ProviderError
from test_chatgpt_provider import MemoryTransport, fake_codex

ROW = {
    "slug": "gpt-6-luna",
    "display_name": "GPT-6-Luna",
    "tool_mode": "code_mode_only",
    "multi_agent_version": "v2",
    "supports_search_tool": True,
    "experimental_supported_tools": ["clock"],
    "apply_patch_tool_type": "freeform",
}


def codex(models):
    """The CLI's answers; `models`: what `codex debug models` prints, None when it does not know the command."""

    def run(argv, timeout=15):
        if "features" in argv:
            out = "shell_tool stable true\nmulti_agent stable true\n"
        elif "mcp" in argv:
            out = '[{"name": "demo", "enabled": true}]'
        elif models is None:
            return SimpleNamespace(returncode=2, stdout="", stderr="unrecognized subcommand")
        else:
            out = models
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    return run


def settings(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]


def test_codex_gets_its_own_model_list_back_without_the_tools(tmp_path):
    path = tmp_path / "data" / "models.json"
    older = {"slug": "old", "tool_mode": "code_mode_only"}  # a row keeps only the fields this Codex wrote
    argv = chatgpt.launch_argv("codex", codex(json.dumps({"models": [ROW, older], "etag": "x"})), path)
    assert f"model_catalog_json={json.dumps(str(path))}" in settings(argv)
    assert set(chatgpt.QUIET) <= set(settings(argv))
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "models": [
            {
                "slug": "gpt-6-luna",
                "display_name": "GPT-6-Luna",
                "tool_mode": "direct",
                "multi_agent_version": None,
                "supports_search_tool": False,
                "experimental_supported_tools": [],
                "apply_patch_tool_type": None,
            },
            {"slug": "old", "tool_mode": "direct"},
        ],
        "etag": "x",
    }
    assert [p.name for p in path.parent.iterdir()] == ["models.json"]  # nothing half written is left


@pytest.mark.parametrize("models", [None, "", "no json", "[]", '{"models": []}', '{"models": ["x"]}', "{}"])
def test_without_a_readable_model_list_codex_uses_its_own(tmp_path, models):
    argv = chatgpt.launch_argv("codex", codex(models), tmp_path / "models.json")
    assert not any(s.startswith("model_catalog_json") for s in settings(argv))
    assert "mcp_servers.demo.enabled=false" in settings(argv) and not list(tmp_path.iterdir())


def test_the_list_of_the_last_launch_stays_when_codex_cannot_print_a_new_one(tmp_path):
    """Another command line would start a second app-server beside the one that was warmed up."""
    path = tmp_path / "models.json"
    first = chatgpt.launch_argv("codex", codex(json.dumps({"models": [ROW]})), path)
    assert chatgpt.launch_argv("codex", codex(None), path) == first


def test_a_list_that_another_program_holds_open_does_not_stop_the_launch(tmp_path, monkeypatch):
    def held(self, *args, **kwargs):
        raise PermissionError(32, "used by another process")

    monkeypatch.setattr(chatgpt.Path, "replace", held)
    monkeypatch.setattr(chatgpt.Path, "unlink", held)
    argv = chatgpt.launch_argv("codex", codex(json.dumps({"models": [ROW]})), tmp_path / "models.json")
    assert not any(s.startswith("model_catalog_json") for s in settings(argv))


def start(monkeypatch, stops, account=True):
    """Start the app-server; one with `stops` in its command line ends before it answers. The command lines tried."""
    argv = chatgpt.launch_argv("codex", codex(None))
    tried = []

    class Transport(MemoryTransport):
        async def recv(self):
            return None if any(stops in a for a in tried[-1]) else await super().recv()

    def factory(argv, cwd):
        tried.append(argv)
        t = Transport()
        peers.append(asyncio.create_task(fake_codex(t, None)))
        return t

    async def no_servers(client, disabled):
        assert disabled == {"demo"}
        if not account:
            client.account = None

    monkeypatch.setattr(chatgpt, "verify_no_mcp", no_servers)
    peers = []

    async def go():
        try:
            await chatgpt.shared_client(argv, None, factory)
        finally:
            for peer in peers:
                peer.cancel()
            await chatgpt.close_all()

    error = None
    try:
        asyncio.run(go())
    except ProviderError as exc:
        error = str(exc)
    return tried, error


def test_a_codex_that_stops_on_these_settings_runs_without_them_as_locked_down(monkeypatch):
    (quiet, plain), error = start(monkeypatch, "agents.enabled")
    assert error is None
    assert [s for s in settings(quiet) if s not in chatgpt.QUIET] == settings(plain)
    assert "mcp_servers.demo.enabled=false" in settings(plain) and 'web_search="disabled"' in settings(plain)
    assert [a for a in quiet if a not in chatgpt.QUIET and a != "-c"] == [a for a in plain if a != "-c"]


def test_a_codex_that_stops_anyway_is_tried_twice_and_says_so(monkeypatch):
    tried, error = start(monkeypatch, "app-server")
    assert len(tried) == 2 and "the Codex CLI stopped" in error


def test_a_signed_out_codex_is_not_started_again(monkeypatch):
    tried, error = start(monkeypatch, "nothing", account=False)
    assert len(tried) == 1 and "not signed in" in error


def test_a_codex_that_does_not_run_is_not_called_too_old():
    with pytest.raises(ProviderError, match="did not start.*Try again"):
        chatgpt.launch_argv("codex", lambda argv, timeout=15: None)


def test_codex_output_is_read_as_utf8(monkeypatch):
    """Windows' own code page cannot read every byte Codex prints; one in an MCP server's settings stopped the launch."""
    seen = {}
    monkeypatch.setattr(chatgpt.subprocess, "run", lambda argv, **kw: seen.update(kw))
    monkeypatch.setattr(chatgpt, "child_env", lambda exe: {})
    chatgpt._run(["codex", "mcp", "list"])
    assert (seen["encoding"], seen["errors"]) == ("utf-8", "replace")
