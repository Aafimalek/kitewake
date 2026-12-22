"""`chatgpt:` provider: the user's own Codex CLI in app-server mode.

Never runs the real Codex CLI or a model. Unit tests use an in-memory
transport; integration tests start tests/codex_stub.py as the "Codex CLI" (a
real child process speaking the app-server protocol over stdio).
"""

import asyncio
import json
import os
import stat
import sys
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from PIL import Image
from websockets.asyncio.client import unix_connect
from websockets.asyncio.server import unix_serve

from freefall.cli import _key_vendor, chatgpt_plan_check
from freefall.config import Config
from freefall.providers import chatgpt, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.server import Hub
from freefall.server.session import HEADER
from freefall.types import Frame

STUB = Path(__file__).with_name("codex_stub.py")
MSGS = [Message("system", "SYSTEM PROMPT"), Message("user", "Task: open a new Safari tab")]
FRAME = Frame(b"\xff\xd8jpeg", 64, 40, 0.0)
# Trusting a Codex rests on POSIX owners and mode bits; on Windows none is
# trusted (test_doctor_without_posix_ownership_checks), and the stub runs by shebang.
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="no Codex is trusted on Windows yet")


@pytest.fixture(autouse=True)
def _ignore_real_codex_install(monkeypatch):
    """Tests pass a fake home. Keep the real system install folders (such as
    /opt/homebrew/bin) out of the search, or a machine that has Codex
    installed finds it and tests that expect "not found" fail."""
    real = chatgpt._candidate_dirs
    monkeypatch.setattr(chatgpt, "_candidate_dirs", lambda home: [d for d in real(home) if d.startswith(str(home))])


@pytest.fixture
def codex(tmp_path, monkeypatch):
    """A `codex` executable that is the stub, plus its JSONL log. Freefall gives
    Codex a trimmed environment, so the stub's settings travel in a file the
    wrapper loads, not in environment variables."""
    if sys.platform == "win32":
        pytest.skip("no Codex is trusted on Windows yet")
    exe = tmp_path / "bin" / "codex"
    exe.parent.mkdir()
    settings = tmp_path / "stub-settings.json"
    log = tmp_path / "codex.jsonl"
    exe.write_text(
        f"#!{sys.executable}\nimport json, os, runpy\n"
        f"os.environ.update(json.load(open({str(settings)!r}, encoding='utf-8')))\n"
        f"runpy.run_path({str(STUB)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    def mode(value):
        settings.write_text(json.dumps({"CODEX_STUB_LOG": str(log), "CODEX_STUB_MODE": value}), encoding="utf-8")

    mode("lines")

    def entries():
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    return SimpleNamespace(exe=str(exe), log=log, entries=entries, home=tmp_path, mode=mode)


def provider_for(codex, **kw):
    cfg = Config(provider="chatgpt:", codex_bin=codex.exe, data_dir=str(codex.home / "data"))
    p = get_provider("chatgpt:", cfg)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def collect(provider, messages=MSGS, images=(FRAME,)):
    async def go():
        try:
            return "".join([c async for c in provider.stream(messages, images=images)])
        finally:
            await chatgpt.close_all()

    return asyncio.run(go())


# ------------------------------------------------------------------ finding and sign-in
def make_exe(path: Path, mode=0o755) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(mode)
    return path


@posix_only
def test_find_codex_uses_trusted_folders_and_never_installs(tmp_path):
    home = tmp_path / "home"
    exe = make_exe(home / ".local/bin/codex")
    # The GUI app's bare PATH has no codex; ~/.local/bin is searched too.
    assert chatgpt.find_codex(None, env={"PATH": "/usr/bin:/bin"}, home=home) == str(exe)
    assert chatgpt.find_codex(None, env={"PATH": "/usr/bin"}, home=tmp_path / "nobody") is None
    # An explicit absolute path wins and must be a trusted executable file.
    assert chatgpt.find_codex(SimpleNamespace(codex_bin=str(exe)), env={}, home=home) == str(exe)
    assert chatgpt.find_codex(SimpleNamespace(codex_bin=str(tmp_path / "missing")), env={}, home=home) is None
    assert chatgpt.find_codex(None, env={"FREEFALL_CODEX_BIN": str(exe)}, home=tmp_path / "x") == str(exe)


def unexpected_status(_):
    pytest.fail("doctor must not probe Codex login status")


def test_doctor_without_posix_ownership_checks(tmp_path, monkeypatch):
    """Windows has no getuid. Neither discovery nor an explicit path can establish trust."""
    exe = make_exe(tmp_path / "bin/codex")
    monkeypatch.delattr(os, "getuid", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PATH", str(exe.parent))
    monkeypatch.delenv("FREEFALL_CODEX_BIN", raising=False)

    assert chatgpt.find_codex() is None
    assert chatgpt.trusted_executable(exe) is None
    line, fix = chatgpt_plan_check(Config(provider="fake:demo"), status=unexpected_status)
    assert "lookup skipped" in line and "ownership" in line and "not found" not in line
    assert fix is None
    cfg = Config(provider="codex:", codex_bin=str(exe))
    assert chatgpt.find_codex(cfg) is None
    selected_line, fix = chatgpt_plan_check(cfg, status=unexpected_status)
    assert selected_line == line
    assert fix and "Choose another provider" in fix and "could not find" not in fix
    assert chatgpt_plan_check(Config(provider="chatgpt:"), status=unexpected_status) == (line, fix)
    with pytest.raises(ProviderError, match="ownership"):
        collect(get_provider("codex:", cfg))


@posix_only
def test_relative_empty_and_current_folder_path_entries_never_run(tmp_path, monkeypatch):
    """PATH=. or an empty PATH entry must not pick ./codex from wherever the brain runs."""
    work = tmp_path / "work"
    planted = make_exe(work / "codex")
    monkeypatch.chdir(work)
    nobody = tmp_path / "nobody"
    for path in [".", "", ":", "./", "work", f"{work}", f"::{work}:", "bin:."]:
        assert chatgpt.find_codex(None, env={"PATH": path}, home=nobody) is None, path
    # A relative explicit choice is refused too, even though ./codex exists.
    assert chatgpt.find_codex(SimpleNamespace(codex_bin="codex"), env={}, home=nobody) is None
    assert chatgpt.find_codex(SimpleNamespace(codex_bin="./codex"), env={}, home=nobody) is None
    assert chatgpt.find_codex(None, env={"FREEFALL_CODEX_BIN": "codex"}, home=nobody) is None
    # An absolute PATH folder that is not the current folder is fine.
    other = make_exe(tmp_path / "tools/codex")
    assert chatgpt.find_codex(None, env={"PATH": f".:{other.parent}"}, home=nobody) == str(other)
    assert planted.exists()


def test_a_cloned_repo_config_cannot_choose_the_codex_binary(tmp_path, monkeypatch, capsys):
    import freefall.config as config

    planted = make_exe(tmp_path / "repo/tools/codex")
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "none.toml", config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path / "repo")
    (tmp_path / "repo/freefall.toml").write_text(
        f'codex_bin = {json.dumps(str(planted))}\ncodex_effort = "medium"\n', encoding="utf-8"
    )
    cfg = config.load_config()
    assert cfg.codex_bin == "" and cfg.codex_effort == "medium"  # harmless settings still apply
    assert "codex_bin" in capsys.readouterr().err
    assert config.load_config(tmp_path / "repo/freefall.toml").codex_bin == str(planted)  # explicit --config


@posix_only
def test_usual_install_folders_win_over_earlier_path_folders(tmp_path):
    home = tmp_path / "home"
    installed = make_exe(home / ".local/bin/codex")
    shadow = make_exe(tmp_path / "early/codex")
    assert chatgpt.find_codex(None, env={"PATH": str(shadow.parent)}, home=home) == str(installed)


@posix_only
@pytest.mark.parametrize("what", ["file", "folder", "link-target"])
def test_codex_others_can_replace_is_refused(tmp_path, what):
    nobody = tmp_path / "nobody"
    if what == "file":
        exe = make_exe(tmp_path / "a/codex", 0o757)  # world-writable file
    elif what == "folder":
        exe = make_exe(tmp_path / "b/codex")
        exe.parent.chmod(0o777)  # anyone can swap it
    else:
        target = make_exe(tmp_path / "shared/codex.js")
        target.parent.chmod(0o777)
        exe = tmp_path / "c/codex"
        exe.parent.mkdir()
        exe.symlink_to(target)
    try:
        assert chatgpt.trusted_executable(exe) is None
        assert chatgpt.find_codex(None, env={"PATH": str(exe.parent)}, home=nobody) is None
        assert chatgpt.find_codex(SimpleNamespace(codex_bin=str(exe)), env={}, home=nobody) is None
    finally:
        for d in tmp_path.iterdir():
            d.chmod(0o755)
    good = make_exe(tmp_path / "d/codex")
    link = tmp_path / "e/codex"
    link.parent.mkdir()
    link.symlink_to(good)
    assert chatgpt.trusted_executable(link) == str(link)  # the path found is kept, not its target


def test_doctor_with_a_hostile_path_runs_nothing(tmp_path, monkeypatch):
    work = tmp_path / "work"
    marker = tmp_path / "ran"
    exe = work / "codex"
    work.mkdir()
    exe.write_text(f"#!/bin/sh\ntouch {marker}\necho Logged in using ChatGPT\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.chdir(work)
    monkeypatch.setattr(chatgpt, "_candidate_dirs", lambda home: [])  # exercise only PATH
    expected = "lookup skipped" if chatgpt.ownership_issue() else "not found"
    for path in [".", ""]:
        monkeypatch.setenv("PATH", path)
        monkeypatch.delenv("FREEFALL_CODEX_BIN", raising=False)
        line, _ = chatgpt_plan_check(Config(provider="chatgpt:"), status=unexpected_status)
        assert expected in line
    assert not marker.exists()


@pytest.mark.parametrize(
    "rc,out,expected",
    [
        (0, "Logged in using ChatGPT", "chatgpt"),
        (0, "Logged in using an API key - sk-proj-***ABCDE", "api-key"),
        (1, "Not logged in", "signed-out"),
        (0, "something new", "unknown"),
    ],
)
def test_login_status_is_a_category_never_the_output(rc, out, expected):
    run = lambda argv: SimpleNamespace(returncode=rc, stdout=out, stderr="")  # noqa: E731
    assert chatgpt.login_status("/x/codex", run) == expected
    assert chatgpt.login_status("/x/codex", lambda argv: None) == "unknown"


def test_login_status_runs_only_the_cli(codex):
    assert chatgpt.login_status(codex.exe) == "chatgpt"
    assert [e["argv"] for e in codex.entries()] == [["login", "status"]]
    env = set(codex.entries()[0]["env"]) - {"CODEX_STUB_LOG", "CODEX_STUB_MODE"}
    assert env <= chatgpt._ENV_KEEP | {"PATH"} | {k for k in env if k.startswith("LC_")}


def test_doctor_reports_presence_and_sign_in_without_tokens(codex):
    cfg = Config(provider="chatgpt:", codex_bin=codex.exe)
    line, fix = chatgpt_plan_check(cfg)
    assert "signed in with ChatGPT" in line and codex.exe in line and fix is None
    codex.mode("api-key")
    line, _ = chatgpt_plan_check(cfg)
    assert "API key" in line and "sk-" not in line and "1234" not in line  # the CLI's masked key is never echoed
    codex.mode("signed-out")
    line, fix = chatgpt_plan_check(cfg)
    assert "not signed in" in line and "codex login" in fix


@pytest.mark.parametrize("provider", ["fake:demo", "chatgpt:", "codex:"])
def test_doctor_missing_cli_with_ownership_checks(monkeypatch, provider):
    monkeypatch.setattr(chatgpt, "ownership_issue", lambda: None)
    line, fix = chatgpt_plan_check(Config(provider=provider), find=lambda cfg: None, status=unexpected_status)
    assert "Codex CLI not found" in line and "ownership" not in line
    if provider == "fake:demo":
        assert fix is None
    else:
        assert fix == chatgpt.INSTALL_HINT and "Install it yourself" in fix and "never" not in fix


def test_chatgpt_needs_no_api_key_and_no_model():
    assert _key_vendor("chatgpt:") is None and _key_vendor("codex:gpt-5") is None
    p = get_provider("chatgpt:", Config(codex_bin="/nonexistent/codex"))
    assert p.name == "chatgpt:default" and p.codex_bin is None and p.coordinate_space == "pixels"
    assert get_provider("chatgpt:some-model", Config()).name == "chatgpt:some-model"


def test_missing_cli_fails_with_plain_words():
    p = get_provider("chatgpt:", Config(codex_bin="/nonexistent/codex"))
    with pytest.raises(ProviderError, match="could not find a trusted Codex CLI"):
        collect(p)


# ------------------------------------------------------------------------ lockdown
def test_launch_argv_turns_off_tools_and_mcp_servers(codex):
    argv = chatgpt.launch_argv(codex.exe)
    disabled = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
    assert argv[:2] == [codex.exe, "app-server"]
    assert {
        "shell_tool",
        "unified_exec",
        "apps",
        "plugins",
        "web_search_request",
        "view_image",
        "multi_agent",
        "image_generation",
    } == disabled  # only names this Codex knows: unknown ones make it refuse to start
    assert "fast_mode" not in disabled
    assert 'web_search="disabled"' in argv
    assert "mcp_servers.demo-server.enabled=false" in argv
    assert "mcp_servers.already-off.enabled=false" in argv  # off in the config is not proof: override it too
    assert chatgpt.disabled_mcp_servers(argv) == {"demo-server", "already-off"}
    # Discovery ran with the app-server's own --disable flags: with plugins off,
    # the plugin's server is gone, and an override for it would stop Codex starting.
    mcp_run = next(e["argv"] for e in codex.entries() if "mcp" in e.get("argv", []))
    assert mcp_run[-3:] == ["mcp", "list", "--json"] and "plugins" in mcp_run
    assert not any("plugin-server" in a for a in argv)


def test_plugin_servers_seen_without_the_disable_flags_would_break_the_launch(codex):
    """The real bug this guards: listing MCP servers without --disable plugins
    names plugin servers the app-server never loads; Codex then refuses to start."""
    full = chatgpt.mcp_server_names(codex.exe)
    assert "plugin-server" in full
    argv = chatgpt.launch_argv(codex.exe)
    bad = argv + ["-c", "mcp_servers.plugin-server.enabled=false"]

    async def go(a):
        try:
            await chatgpt.shared_client(a, None)
        finally:
            await chatgpt.close_all()

    with pytest.raises(ProviderError, match="invalid transport"):
        asyncio.run(go(bad))
    asyncio.run(go(argv))  # the real command line starts and passes the MCP check


def test_a_codex_that_cannot_turn_off_the_shell_is_refused(codex, monkeypatch):
    codex.mode("no-shell-feature")
    with pytest.raises(ProviderError, match="cannot turn off shell_tool"):
        chatgpt.launch_argv(codex.exe)


def test_mcp_server_names_that_cannot_be_turned_off_are_refused():
    def run(argv):
        if argv[1:3] == ["features", "list"]:
            return SimpleNamespace(returncode=0, stdout="shell_tool stable true\n", stderr="")
        return SimpleNamespace(returncode=0, stdout=json.dumps([{"name": "my.server", "enabled": True}]), stderr="")

    with pytest.raises(ProviderError, match="my.server"):
        chatgpt.launch_argv("/x/codex", run)


@pytest.mark.parametrize("mode", ["mcp-list-fails", "mcp-list-garbage"])
def test_mcp_list_that_cannot_be_read_stops_the_launch(codex, monkeypatch, mode):
    codex.mode(mode)
    with pytest.raises(ProviderError, match="could not list Codex MCP servers"):
        chatgpt.launch_argv(codex.exe)
    with pytest.raises(ProviderError, match="could not list Codex MCP servers"):
        collect(provider_for(codex))
    assert not any(e.get("argv", [None])[0] == "app-server" for e in codex.entries())  # never started


@pytest.mark.parametrize(
    "stdout,rc",
    [
        ("", 0),
        ("{}", 0),
        ('{"name": "x"}', 0),
        ('[{"enabled": true}]', 0),
        ('[{"name": 3}]', 0),
        ('["x"]', 0),
        (None, 0),
        ("[]", 2),
    ],
)
def test_mcp_names_are_all_or_nothing(stdout, rc):
    run = lambda argv: SimpleNamespace(returncode=rc, stdout=stdout, stderr="")  # noqa: E731
    assert chatgpt.mcp_server_names("/x/codex", run) is None
    assert chatgpt.mcp_server_names("/x/codex", lambda argv: None) is None
    ok = lambda argv: SimpleNamespace(returncode=0, stdout="[]", stderr="")  # noqa: E731
    assert chatgpt.mcp_server_names("/x/codex", ok) == []


@pytest.mark.parametrize(
    "mode,match",
    [
        ("mcp-still-on", "'plugin-server' is still on"),
        ("mcp-status-unsupported", "could not confirm that Codex MCP servers are off"),
    ],
)
def test_app_server_must_prove_no_mcp_server_is_on(codex, monkeypatch, mode, match):
    codex.mode(mode)
    with pytest.raises(ProviderError, match=match):
        collect(provider_for(codex))
    sent = [e["in"].get("method") for e in codex.entries() if "in" in e]
    assert "mcpServerStatus/list" in sent and "thread/start" not in sent  # stopped before any model turn


def test_codex_gets_a_trimmed_environment_and_no_api_keys(codex, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-for-codex-0000")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-0000")
    monkeypatch.setenv("FREEFALL_APP_KEYS", "OPENAI_API_KEY")
    monkeypatch.setenv("PATH", f".:{codex.home}/bin:/usr/bin")
    collect(provider_for(codex))
    runs = [e for e in codex.entries() if "argv" in e]
    kinds = {
        "features"
        if e["argv"][:1] == ["features"]
        else "app-server"
        if e["argv"][:1] == ["app-server"]
        else "mcp"
        if "mcp" in e["argv"]
        else "other"
        for e in runs
    }
    assert kinds == {"features", "mcp", "app-server"}
    for e in runs:
        assert not {"OPENAI_API_KEY", "OPENROUTER_API_KEY", "FREEFALL_APP_KEYS"} & set(e["env"]), e["argv"]
        assert all(os.path.isabs(d) for d in e["path"].split(os.pathsep)), e["path"]
        assert e["cwd"] in (str(Path.home().resolve()), str((codex.home / "data" / "chatgpt-workdir").resolve()))


def test_tool_lines_are_cleaned_and_capped():
    assert chatgpt.split_lines({"lines": ["press cmd+t", " ", 3, "a\nb", "  wait 10  "]}) == [
        "press cmd+t",
        "a",
        "b",
        "wait 10",
    ]
    assert chatgpt.split_lines({"lines": 'done "x"'}) == ['done "x"']
    assert chatgpt.split_lines({"nope": 1}) == [] and chatgpt.split_lines(None) == []
    assert len(chatgpt.split_lines({"lines": ["wait 1"] * 100})) == chatgpt.MAX_LINES_PER_CALL
    assert len(chatgpt.split_lines({"lines": ["x" * 5000]})[0]) == chatgpt.MAX_LINE_CHARS


def test_input_keeps_images_in_memory_and_prompt_in_instructions():
    instructions, items = chatgpt.build_input(MSGS, [FRAME])
    assert instructions.startswith(chatgpt.TOOL_PREAMBLE) and instructions.endswith("SYSTEM PROMPT")
    assert items[0] == {"type": "image", "url": FRAME.data_url()}  # a data URL: no screenshot file on disk
    assert items[1]["type"] == "text" and items[1]["text"] == "Task: open a new Safari tab"


# ----------------------------------------------------------- in-memory transport
class MemoryTransport(chatgpt.Transport):
    """Codex on the other end of two queues, driven by a test coroutine."""

    def __init__(self):
        self.to_codex: asyncio.Queue = asyncio.Queue()
        self.from_codex: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []

    async def send(self, msg):
        self.sent.append(msg)
        await self.to_codex.put(msg)

    async def recv(self):
        return await self.from_codex.get()

    async def close(self):
        await self.from_codex.put(None)


async def fake_codex(t: MemoryTransport, on_turn, user_agent="freefall/0.179.0-alpha.5.1 (Windows 10.0.26300; x86_64)"):
    while True:
        msg = await t.to_codex.get()
        m, rid = msg.get("method"), msg.get("id")
        if m == "initialize":
            await t.from_codex.put({"id": rid, "result": {"userAgent": user_agent}})
        elif m == "account/read":
            await t.from_codex.put({"id": rid, "result": {"account": {"type": "chatgpt", "planType": "plus"}}})
        elif m == "mcpServerStatus/list":
            await t.from_codex.put({"id": rid, "result": {"data": [], "nextCursor": None}})
        elif m == "thread/start":
            await t.from_codex.put({"id": rid, "result": {"thread": {"id": "T"}}})
        elif m == "turn/start":
            await t.from_codex.put({"id": rid, "result": {"turn": {"id": "U", "status": "inProgress", "items": []}}})
            await on_turn(t)
        elif m == "turn/interrupt":
            await t.from_codex.put({"id": rid, "result": {}})


def run_memory(on_turn, consume, **codex):
    async def go():
        t = MemoryTransport()
        peer = asyncio.create_task(fake_codex(t, on_turn, **codex))
        p = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        try:
            return await consume(p), t
        finally:
            peer.cancel()
            await chatgpt.close_all()

    return asyncio.run(go())


def note(method, **params):
    return {"method": method, "params": {"threadId": "T", "turnId": "U", **params}}


def test_the_chatgpt_picker_lists_visible_vision_models_without_starting_a_turn():
    class Catalog(MemoryTransport):
        async def send(self, msg):
            await super().send(msg)
            if msg.get("method") != "model/list":
                return
            if msg["params"].get("cursor") == "more":
                page = {"data": [{"model": "fast", "inputModalities": ["image", "text"]}]}
            else:
                page = {
                    "data": [
                        {"model": "heavy", "displayName": "Heavy", "inputModalities": ["text", "image"]},
                        {"model": "hidden", "hidden": True, "inputModalities": ["image"]},
                        {"model": "chat", "inputModalities": ["text"]},
                    ],
                    "nextCursor": "more",
                }
            await self.from_codex.put({"id": msg["id"], "result": page})

    async def go():
        catalog = Catalog()
        peer = asyncio.create_task(fake_codex(catalog, None))
        provider = chatgpt.ChatGPTProvider(argv=["codex", "app-server"], transport_factory=lambda *_: catalog)
        try:
            assert await provider.list_models() == {"heavy": "Heavy", "fast": "fast"}
            assert not any(m.get("method") in ("thread/start", "turn/start") for m in catalog.sent)
        finally:
            peer.cancel()

    asyncio.run(go())


def test_tool_call_lines_stream_out_and_codex_gets_an_answer():
    async def turn(t):
        await t.from_codex.put(note("item/started", item={"type": "reasoning", "id": "r"}))
        await t.from_codex.put(
            {
                "id": 7,
                **note(
                    "item/tool/call",
                    callId="c",
                    tool="freefall_commands",
                    arguments={"lines": ["press cmd+t", 'done "ok"']},
                ),
            }
        )
        await t.from_codex.put(note("item/agentMessage/delta", itemId="a", delta="All queued."))
        await t.from_codex.put(note("turn/completed", turn={"id": "U", "status": "completed"}))

    async def consume(p):
        return [c async for c in p.stream(MSGS, images=[FRAME])]

    chunks, t = run_memory(turn, consume)
    assert chunks == ["press cmd+t\n", 'done "ok"\n']  # the chat text after the tool call is not a command
    answer = next(m for m in t.sent if m.get("id") == 7)
    assert answer["result"]["success"] is True and answer["result"]["contentItems"][0]["type"] == "inputText"
    start = next(m for m in t.sent if m.get("method") == "thread/start")["params"]
    assert start["sandbox"] == "read-only" and start["approvalPolicy"] == "never" and start["ephemeral"] is True
    assert [tool["name"] for tool in start["dynamicTools"]] == ["freefall_commands"]
    init = next(m for m in t.sent if m.get("method") == "initialize")["params"]
    assert init["capabilities"] == {"experimentalApi": True}
    assert not any(m.get("method") == "turn/interrupt" for m in t.sent)  # completed turns are not interrupted


USAGE = {"last": {"inputTokens": 1200, "outputTokens": 30}}


def tool_call(rid, call, lines):
    return {"id": rid, **note("item/tool/call", callId=call, tool="freefall_commands", arguments={"lines": lines})}


def test_a_step_ends_when_the_reply_that_carried_its_lines_ends():
    """After our answer to the tool call, Codex asks the model again only to
    end the turn, 1.5 s or more on real models. The step does not wait for it."""

    async def turn(t):
        await t.from_codex.put(tool_call(7, "c", ["press cmd+t", 'done "ok"']))
        await t.from_codex.put(note("thread/tokenUsage/updated", tokenUsage=USAGE))
        # No turn/completed: Codex is still asking the model.

    async def consume(p):
        async with asyncio.timeout(5):
            chunks = [c async for c in p.stream(MSGS, images=[FRAME])]
        await asyncio.sleep(0.05)  # let the fire-and-forget interrupt go out
        t = next(iter(chatgpt._CLIENTS.values())).t
        await t.from_codex.put(tool_call(8, "late", ["press return"]))  # from the interrupted turn
        await asyncio.sleep(0.05)
        return chunks, (p.timing.input_tokens, p.timing.output_tokens)

    (chunks, tokens), t = run_memory(turn, consume)
    assert chunks == ["press cmd+t\n", 'done "ok"\n']
    assert tokens == (1200, 30)
    assert any(m.get("method") == "turn/interrupt" and m["params"] == {"threadId": "T", "turnId": "U"} for m in t.sent)
    assert {"id": 8, "error": {"code": -32601, "message": "not supported by Freefall"}} in t.sent


async def numbered_codex(t: MemoryTransport, refuse=(), unanswered=(), stalled=()):
    """Codex with numbered threads (T1, T2, ...). A turn records the user
    message, then calls the tool once and reports usage, on its own thread.
    A turn on a thread in `refuse` fails; a thread/start in `unanswered` and a turn/start
    on a thread in `stalled` get no reply."""
    threads = 0
    while True:
        msg = await t.to_codex.get()
        m, rid, p = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if m == "initialize":
            await t.from_codex.put({"id": rid, "result": {"userAgent": "freefall/0.179.0 (Windows)"}})
        elif m == "account/read":
            await t.from_codex.put({"id": rid, "result": {"account": {"type": "chatgpt"}}})
        elif m == "mcpServerStatus/list":
            await t.from_codex.put({"id": rid, "result": {"data": [], "nextCursor": None}})
        elif m == "thread/start":
            threads += 1
            if f"T{threads}" not in unanswered:
                await t.from_codex.put({"id": rid, "result": {"thread": {"id": f"T{threads}"}}})
        elif m == "turn/start" and p["threadId"] in stalled:
            continue
        elif m == "turn/start" and p["threadId"] in refuse:
            await t.from_codex.put({"id": rid, "error": {"code": -32600, "message": "thread not found"}})
        elif m == "turn/start":
            on = {"threadId": p["threadId"], "turnId": "U"}
            await t.from_codex.put({"id": rid, "result": {"turn": {"id": "U", "status": "inProgress"}}})
            await t.from_codex.put({"method": "item/started", "params": {**on, "item": {"type": "userMessage"}}})
            await asyncio.sleep(0.05)  # the model writes its reply
            call = {**on, "callId": p["threadId"], "tool": "freefall_commands", "arguments": {"lines": ["click 10 10"]}}
            await t.from_codex.put({"id": 100 + threads, "method": "item/tool/call", "params": call})
            await t.from_codex.put({"method": "thread/tokenUsage/updated", "params": {**on, "tokenUsage": USAGE}})
        elif m == "turn/interrupt":
            await t.from_codex.put({"id": rid, "result": {}})


def run_steps(steps, refuse=(), unanswered=(), stalled=()):
    """Run each list of messages as one planner step; returns each step's lines,
    the thread/start count when each step began, and everything sent."""

    async def go():
        t = MemoryTransport()
        peer = asyncio.create_task(numbered_codex(t, refuse, unanswered, stalled))
        p = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        out, started = [], []
        try:
            for messages in steps:
                started.append(sum(m.get("method") == "thread/start" for m in t.sent))
                async with asyncio.timeout(5):
                    out.append([c async for c in p.stream(messages, images=[FRAME])])
            return out, started, t.sent
        finally:
            peer.cancel()
            await chatgpt.close_all()

    return asyncio.run(go())


def sent_params(sent, method):
    return [m["params"] for m in sent if m.get("method") == method]


def test_the_next_step_runs_on_a_thread_started_during_this_one():
    """Codex sets a new thread up for 0.5-1.6 s before its first turn reaches
    the model. The next step's thread is started while this step's reply is
    written, so the next step does not wait for that."""
    out, started, sent = run_steps([MSGS, MSGS])
    assert out == [["click 10 10\n"], ["click 10 10\n"]]
    assert started == [0, 2]  # the second step's thread existed before that step began
    assert [p["threadId"] for p in sent_params(sent, "turn/start")] == ["T1", "T2"]
    first, spare = sent_params(sent, "thread/start")[:2]
    assert spare == first  # the same locked-down thread: ephemeral, read-only, one tool, the same instructions


def test_a_thread_started_with_other_instructions_is_not_used():
    other = [Message("system", "ANOTHER PROMPT"), MSGS[1]]
    out, started, sent = run_steps([MSGS, other])
    assert out == [["click 10 10\n"], ["click 10 10\n"]]
    starts = sent_params(sent, "thread/start")
    turn_thread = sent_params(sent, "turn/start")[1]["threadId"]
    assert turn_thread == "T3" and starts[2]["baseInstructions"].endswith("ANOTHER PROMPT")


def test_a_thread_started_ahead_that_codex_refuses_is_replaced_once():
    out, started, sent = run_steps([MSGS, MSGS], refuse={"T2"})
    assert out == [["click 10 10\n"], ["click 10 10\n"]]
    assert [p["threadId"] for p in sent_params(sent, "turn/start")] == ["T1", "T2", "T3"]


def test_a_turn_codex_never_answers_on_a_thread_started_ahead_is_not_started_twice(monkeypatch):
    """No answer to turn/start may still mean a turn that runs: the step fails rather than start another."""
    monkeypatch.setattr(chatgpt.CodexClient.request, "__defaults__", (0.2,))  # every request times out after 0.2 s
    with pytest.raises(ProviderError, match="did not answer turn/start"):
        run_steps([MSGS, MSGS], stalled={"T2"})


def test_a_thread_started_ahead_that_codex_never_answers_does_not_hold_the_step(monkeypatch):
    monkeypatch.setattr(chatgpt, "SPARE_WAIT_S", 0.1)
    out, started, sent = run_steps([MSGS, MSGS], unanswered={"T2"})  # each step must end within 5 s
    assert out == [["click 10 10\n"], ["click 10 10\n"]]
    assert [p["threadId"] for p in sent_params(sent, "turn/start")] == ["T1", "T3"]


def model_row(model, tiers=("priority",)):
    return {"model": model, "inputModalities": ["text", "image"], "serviceTiers": [{"id": t} for t in tiers]}


LISTED = [model_row("gpt-6-luna"), model_row("large")]
TIER_ERROR = "Service tier priority is not available on your plan."


class SpeedCodex(MemoryTransport):
    """Codex with a model list and numbered threads. Its plan may refuse the priority tier: at "thread/start", at
    "turn/start", in the "turn", or by a "warning" that it leaves the tier out."""

    def __init__(self, rows=LISTED, refuse="", error=TIER_ERROR):
        super().__init__()
        self.rows, self.refuse, self.error = rows, refuse, error
        self.asked, self.threads = [], {}  # (model, tier) of every thread/start, and its parameters by thread

    async def send(self, msg):
        self.sent.append(msg)
        m, p, rid = msg.get("method"), msg.get("params") or {}, msg.get("id")
        on = {"threadId": p.get("threadId"), "turnId": "U"}
        params = p if m == "thread/start" else self.threads.get(p.get("threadId"), {})
        refuse = self.refuse if params.get("serviceTier") else ""
        out = []
        if m == "initialize":
            result = {"userAgent": "freefall/0.179.0 (Windows)"}
        elif m == "account/read":
            result = {"account": {"type": "chatgpt"}}
        elif m == "mcpServerStatus/list":
            result = {"data": []}
        elif m == "model/list":
            result = {"data": self.rows}
        elif m == "thread/start":
            self.asked.append((p.get("model"), p.get("serviceTier")))
            self.threads[f"T{len(self.asked)}"] = p
            result = {"thread": {"id": f"T{len(self.asked)}"}}
        elif m == "turn/start":
            result = {"turn": {"id": "U"}}
            call = {**on, "callId": "c", "tool": "freefall_commands", "arguments": {"lines": ["click 10 10"]}}
            out = [
                {"method": "item/started", "params": {**on, "item": {"type": "userMessage"}}},
                {"method": "item/tool/call", "id": f"call-{rid}", "params": call},
                {"method": "thread/tokenUsage/updated", "params": {**on, "tokenUsage": USAGE}},
            ]
            if refuse == "warning":
                out.insert(0, {"method": "warning", "params": {**on, "message": self.error}})
            if refuse == "turn":
                failed = {"status": "failed", "error": {"message": self.error}}
                out = [{"method": "turn/completed", "params": {**on, "turn": failed}}]
        elif m == "turn/interrupt":
            result = {}
        else:
            return
        failed = refuse == m or m == "model/list" and self.rows is None
        await self.from_codex.put({"id": rid, **({"error": {"message": self.error}} if failed else {"result": result})})
        for event in [] if failed else out:
            await self.from_codex.put(event)


def run_speed(speeds, model="", *, steps=1, **codex):
    """Run one task of some steps at each speed, on one app-server. Returns each step's lines, the notices and Codex."""

    async def go():
        t = SpeedCodex(**codex)
        out, notices = [], []
        try:
            for speed in speeds:
                p = chatgpt.ChatGPTProvider(
                    model, speed=speed, argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t
                )
                p.on_notice = notices.append
                for _ in range(steps):
                    async with asyncio.timeout(5):
                        out.append([c async for c in p.stream(MSGS, images=[FRAME])])
            return out, notices, t
        finally:
            await chatgpt.close_all()

    return asyncio.run(go())


CLICK = ["click 10 10\n"]


@pytest.mark.parametrize(
    "speed, picked, asked",
    [
        ("balanced", "default", (None, None)),
        ("balanced", "large", ("large", None)),
        ("fast", "default", ("gpt-6-luna", None)),
        ("fast", "large", ("large", None)),  # the user's own model always wins
        ("fastest", "default", ("gpt-6-luna", "priority")),
        ("fastest", "large", ("large", "priority")),
        ("fastest", "unlisted", ("unlisted", "priority")),
    ],
)
def test_speed_sets_the_model_only_when_the_user_picked_none(speed, picked, asked):
    out, notices, t = run_speed([speed], picked)
    assert out == [CLICK] and not notices
    assert set(t.asked) == {asked}
    if speed == "balanced":
        assert not sent_params(t.sent, "model/list")  # exactly the requests it made before there was a speed


def test_a_faster_speed_still_plans_the_next_step_on_the_thread_started_ahead():
    out, _, t = run_speed(["fastest"], steps=3)
    assert out == [CLICK] * 3
    assert [p["threadId"] for p in sent_params(t.sent, "turn/start")] == ["T1", "T2", "T3"]
    assert len(sent_params(t.sent, "model/list")) == 1  # once per task


def test_a_changed_speed_never_runs_on_the_thread_started_ahead_for_the_old_one():
    out, _, t = run_speed(["fast", "balanced"])
    assert out == [CLICK, CLICK]
    turns = [p["threadId"] for p in sent_params(t.sent, "turn/start")]
    assert [t.threads[i].get("model") for i in turns] == ["gpt-6-luna", None]


@pytest.mark.parametrize("speed", ["fast", "fastest"])
@pytest.mark.parametrize("rows", [[model_row("large")], [], None])
def test_an_account_without_the_fast_model_stays_balanced_and_is_told_once(speed, rows):
    out, notices, t = run_speed([speed], steps=2, rows=rows)
    assert out == [CLICK, CLICK]
    assert set(t.asked) == {(None, None)}
    assert len(notices) == 1 and "does not list gpt-6-luna" in notices[0] and "Balanced" in notices[0]


def test_a_model_without_the_priority_tier_runs_without_it():
    out, notices, t = run_speed(["fastest"], rows=[model_row("gpt-6-luna", tiers=())])
    assert out == [CLICK] and set(t.asked) == {("gpt-6-luna", None)}
    assert len(notices) == 1 and "does not offer the priority tier" in notices[0]


@pytest.mark.parametrize("where", ["thread/start", "turn/start", "turn"])
def test_a_refused_priority_tier_shows_codex_words_and_the_task_goes_on_without_it(where):
    out, notices, t = run_speed(["fastest", "fastest"], steps=2, refuse=where)
    assert out == [CLICK] * 4
    assert [tier for _, tier in t.asked].count("priority") == 1  # not asked again, in this task or the next
    assert {model for model, _ in t.asked} == {"gpt-6-luna"}
    assert len(notices) == 2 and all(TIER_ERROR in n for n in notices)  # once per task


def test_codex_leaving_the_tier_out_is_shown_and_the_step_runs_once():
    out, notices, t = run_speed(["fastest"], refuse="warning")
    assert out == [CLICK] and len(sent_params(t.sent, "turn/start")) == 1
    assert notices == ["Codex: " + TIER_ERROR]


def test_another_failure_at_the_priority_tier_is_not_retried():
    with pytest.raises(ProviderError, match="usage limit"):
        run_speed(["fastest"], refuse="turn", error="You have hit your usage limit.")


def test_a_fast_model_the_plan_refuses_points_to_speed_not_to_a_model_the_user_never_picked():
    with pytest.raises(ProviderError, match="Set Speed to Balanced") as caught:
        run_speed(["fastest"], refuse="turn", error=PLAN_MODEL_ERROR)
    assert 'Set the model to "default"' not in str(caught.value)


def test_speed_comes_from_the_config():
    assert get_provider("chatgpt:", Config()).speed == "balanced"
    assert get_provider("chatgpt:", Config(codex_speed="fast")).speed == "fast"
    with pytest.raises(ProviderError, match="unknown codex_speed"):
        get_provider("chatgpt:", Config(codex_speed="warp"))


def test_every_tool_call_in_the_reply_runs_in_order():
    async def turn(t):
        await t.from_codex.put(tool_call(7, "c1", ["click 10 10"]))
        await t.from_codex.put(tool_call(8, "c2", ['type "hi"', 'done "ok"']))
        await t.from_codex.put(note("thread/tokenUsage/updated", tokenUsage=USAGE))

    async def consume(p):
        async with asyncio.timeout(5):
            return [c async for c in p.stream(MSGS)]

    chunks, t = run_memory(turn, consume)
    assert chunks == ["click 10 10\n", 'type "hi"\n', 'done "ok"\n']
    assert {m.get("id") for m in t.sent if "result" in m} >= {7, 8}


@pytest.mark.parametrize(
    "user_agent",
    ["codex_cli_rs/0.130.0 (Windows 10.0.26100; x86_64)", "freefall/0.140.0-alpha.3 (Windows)", "codex-stub/0.0"],
)
def test_an_older_or_unknown_codex_keeps_a_call_sent_after_the_usage_event(user_agent):
    """Before 0.140, Codex sent a reply's usage event before it waited for its
    later tool calls, so the step waits for the turn to end as it used to."""

    async def turn(t):
        await t.from_codex.put(tool_call(7, "c1", ["click 10 10"]))
        await t.from_codex.put(note("thread/tokenUsage/updated", tokenUsage=USAGE))
        await t.from_codex.put(tool_call(8, "c2", ['type "hi"']))
        await t.from_codex.put(note("turn/completed", turn={"id": "U", "status": "completed"}))

    async def consume(p):
        async with asyncio.timeout(5):
            chunks = [c async for c in p.stream(MSGS)]
        await asyncio.sleep(0.05)
        return chunks

    chunks, t = run_memory(turn, consume, user_agent=user_agent)
    assert chunks == ["click 10 10\n", 'type "hi"\n']
    assert not any(m.get("method") == "turn/interrupt" for m in t.sent)


def test_lines_written_as_chat_text_wait_for_codex_to_end_the_turn():
    async def turn(t):
        await t.from_codex.put(note("item/agentMessage/delta", itemId="a", delta="press cmd+t\n"))
        await t.from_codex.put(note("item/agentMessage/delta", itemId="a", delta='done "ok"'))
        await t.from_codex.put(note("thread/tokenUsage/updated", tokenUsage=USAGE))
        await t.from_codex.put(note("turn/completed", turn={"id": "U", "status": "completed"}))

    async def consume(p):
        chunks = [c async for c in p.stream(MSGS)]
        await asyncio.sleep(0.05)
        return chunks

    chunks, t = run_memory(turn, consume)
    assert chunks == ['press cmd+t\ndone "ok"\n']
    assert not any(m.get("method") == "turn/interrupt" for m in t.sent)


def test_a_cancelled_request_is_cancelled_at_every_loop_step():
    """CodexClient.request (thread/start, turn/start) cancelled at each loop
    step around Codex's immediate reply: a cancel the task accepted always
    ends in CancelledError, never in a returned reply."""

    class Echo(MemoryTransport):
        async def send(self, msg):
            await super().send(msg)
            if "id" in msg and "method" in msg:
                self.from_codex.put_nowait({"id": msg["id"], "result": {"ok": True}})

    async def go():
        t = Echo()
        client = chatgpt.CodexClient(t)
        client._reader = asyncio.create_task(client._read_loop())
        lost = []
        try:
            for step in range(12):
                task = asyncio.create_task(client.request("ping", {}, timeout=5))
                for _ in range(step):
                    await asyncio.sleep(0)
                if not task.cancel():
                    continue  # it had already finished: nothing to drop
                try:
                    await task
                    lost.append(step)
                except asyncio.CancelledError:
                    pass
        finally:
            await client.close()
        return lost

    assert asyncio.run(go()) == []


def test_a_cancel_that_lands_as_a_message_arrives_still_cancels_the_turn():
    """The brain cancels a speculative planner turn when step_done says the
    task is done. On Python 3.11, asyncio.wait_for dropped that cancel when
    Codex's next message (here turn/completed) arrived in the same loop step:
    the stream then ended normally and the brain waited forever for a turn
    it had cancelled. The cancel must win."""
    got: list[str] = []
    outcome: dict = {}

    async def turn(t):
        await t.from_codex.put(
            {
                "id": 7,
                **note("item/tool/call", callId="c", tool="freefall_commands", arguments={"lines": ['done "ok"']}),
            }
        )

    async def consume(p):
        async def read():
            async for chunk in p.stream(MSGS, images=[FRAME]):
                got.append(chunk)

        task = asyncio.create_task(read())
        while not got:
            await asyncio.sleep(0)
        for _ in range(5):
            await asyncio.sleep(0)  # the stream is back waiting for Codex's next message
        client = next(iter(chatgpt._CLIENTS.values()))
        # The message and the cancel in the same loop step: the turn is still
        # running when it is cancelled.
        client._threads["T"].put_nowait(note("turn/completed", turn={"id": "U", "status": "completed"}))
        assert task.cancel()
        try:
            await asyncio.wait_for(task, 5)
            outcome["result"] = "finished"
        except asyncio.CancelledError:
            outcome["result"] = "cancelled"

    run_memory(turn, consume)
    assert got == ['done "ok"\n']
    assert outcome["result"] == "cancelled"


@pytest.mark.parametrize(
    "item",
    [
        {"type": "commandExecution", "id": "c", "command": "ls"},
        {"type": "webSearch", "id": "w", "query": "x"},
        {"type": "mcpToolCall", "id": "m", "server": "s", "tool": "t"},
        {"type": "dynamicToolCall", "id": "d", "tool": "something_else"},
    ],
)
def test_any_other_tool_stops_the_step_and_interrupts_codex(item):
    async def turn(t):
        await t.from_codex.put(note("item/started", item=item))

    async def consume(p):
        with pytest.raises(ProviderError, match="does not allow"):
            async for _ in p.stream(MSGS):
                pass
        await asyncio.sleep(0.05)  # let the fire-and-forget interrupt go out

    _, t = run_memory(turn, consume)
    assert {"method": "turn/interrupt", "id": t.sent[-1]["id"], "params": {"threadId": "T", "turnId": "U"}} in t.sent


def test_approval_requests_are_cancelled():
    async def turn(t):
        await t.from_codex.put({"id": 9, **note("item/commandExecution/requestApproval", itemId="c", command="rm")})

    async def consume(p):
        with pytest.raises(ProviderError, match="does not allow"):
            async for _ in p.stream(MSGS):
                pass

    _, t = run_memory(turn, consume)
    assert {"id": 9, "result": {"decision": "cancel"}} in t.sent


# What Codex sent in public issue #1492: the API's JSON body as its message.
PLAN_MODEL_ERROR = json.dumps(
    {
        "type": "error",
        "status": 400,
        "error": {
            "type": "invalid_request_error",
            "message": "The 'gpt-6.1-terra' model is not supported when using Codex with a ChatGPT account.",
            "code": "model_not_found",
            "subreason": "chatgpt_account_model_not_supported",
        },
    },
    separators=(",", ":"),
)


@pytest.mark.parametrize(
    "model, hint",
    [
        ("", "Codex used the model in its own settings"),
        ("gpt-6.1-terra", 'Freefall asked Codex for "gpt-6.1-terra". Set the model to "default"'),
    ],
)
def test_a_model_the_plan_does_not_offer_reads_plainly_and_says_what_to_do(model, hint):
    async def turn(t):
        await t.from_codex.put(note("error", error={"message": PLAN_MODEL_ERROR}, willRetry=False))

    async def consume(p):
        p.model = model
        with pytest.raises(ProviderError) as caught:
            async for _ in p.stream(MSGS):
                pass
        return str(caught.value)

    text, _ = run_memory(turn, consume)
    assert text.startswith(
        "Codex error: The 'gpt-6.1-terra' model is not supported when using Codex with a ChatGPT account."
    )
    assert '{"type"' not in text and hint in text


def test_codex_error_keeps_plain_messages_and_cut_json():
    assert chatgpt.codex_error("Codex error", {"message": "rate limited"}, "") == "Codex error: rate limited"
    assert chatgpt.codex_error("Codex error", {}, "") == "Codex error: unknown"
    assert chatgpt.codex_error("Codex turn failed", "not a dict", None) == "Codex turn failed: unknown"
    # A prefix before the JSON stays; a body with no inner message stays raw.
    assert chatgpt.codex_error("Codex error", {"message": 'upstream 400: {"error":{"message":"bad"}}'}, "") == (
        "Codex error: upstream 400: bad"
    )
    assert chatgpt.codex_error("Codex error", {"message": '{"detail":1}'}, "") == 'Codex error: {"detail":1}'
    # A body cut short is not JSON: the raw text stays, and the hint still comes.
    cut = chatgpt.codex_error("Codex error", {"message": PLAN_MODEL_ERROR[:200]}, None)
    assert cut.startswith('Codex error: {"type":"error"') and 'Set the model to "default"' in cut


def test_stopping_mid_turn_interrupts_codex():
    """Esc twice cancels the brain's task while Codex is still thinking."""

    async def turn(t):
        await t.from_codex.put(
            {
                "id": 7,
                **note("item/tool/call", callId="c", tool="freefall_commands", arguments={"lines": ["press cmd+t"]}),
            }
        )

    async def consume(p):
        gen = p.stream(MSGS)
        first = await gen.__anext__()
        task = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.05)
        return first

    first, t = run_memory(turn, consume)
    assert first == "press cmd+t\n"
    assert any(m.get("method") == "turn/interrupt" for m in t.sent)


# ---------------------------------------------------------------- the stub process
def test_stub_process_round_trip_is_locked_down_on_the_wire(codex):
    p = provider_for(codex)
    out = collect(p)
    assert out == 'press cmd+t\ndone "opened a new Safari tab"\n'
    assert (p.timing.input_tokens, p.timing.output_tokens) == (1200, 30)
    entries = codex.entries()
    argvs = [e["argv"] for e in entries if "argv" in e]
    assert ["features", "list"] in argvs and any(a[-3:] == ["mcp", "list", "--json"] for a in argvs)
    assert not any(a[:2] == ["login", "status"] for a in argvs)  # sign-in comes from account/read
    sent = [e["in"] for e in entries if "in" in e]
    methods = [m.get("method") for m in sent]
    assert methods[:5] == ["initialize", "initialized", "account/read", "mcpServerStatus/list", "mcpServerStatus/list"]
    assert methods[5] == "thread/start"  # the MCP check (two pages) passes before any thread starts
    start = sent[methods.index("thread/start")]["params"]
    assert Path(start["cwd"]) == codex.home / "data" / "chatgpt-workdir"  # an empty folder, not the user's project
    assert oct(Path(start["cwd"]).stat().st_mode & 0o777) == "0o700"
    assert not list(Path(start["cwd"]).iterdir())


def test_signed_out_codex_fails_with_the_sign_in_hint(codex, monkeypatch):
    codex.mode("signed-out")
    with pytest.raises(ProviderError, match="not signed in.*codex login"):
        collect(provider_for(codex))


def test_shell_attempt_from_stub_fails_closed(codex, monkeypatch):
    codex.mode("shell")
    with pytest.raises(ProviderError, match="commandExecution"):
        collect(provider_for(codex))


def test_lines_written_as_text_still_go_to_the_parser(codex, monkeypatch):
    codex.mode("text")
    assert collect(provider_for(codex)) == 'press cmd+t\ndone "typed as text"\n'


def test_a_hung_turn_times_out_and_is_interrupted(codex, monkeypatch):
    codex.mode("hang")
    p = provider_for(codex, turn_timeout_s=0.5)

    async def go():
        try:
            with pytest.raises(ProviderError, match="longer than"):
                async for _ in p.stream(MSGS):
                    pass
            await asyncio.sleep(0.3)
        finally:
            await chatgpt.close_all()

    asyncio.run(go())
    assert any(e.get("in", {}).get("method") == "turn/interrupt" for e in codex.entries())


def test_codex_login_works_without_restarting_the_brain(codex):
    """Public #1533: a brain started while Codex was signed out kept that
    app-server, so `codex login` was ignored until Freefall restarted."""
    codex.mode("signed-out")
    p = provider_for(codex)

    async def go():
        try:
            for _ in range(2):
                with pytest.raises(ProviderError, match="not signed in"):
                    "".join([c async for c in p.stream(MSGS)])
            codex.mode("lines")  # the user runs `codex login`
            return "".join([c async for c in p.stream(MSGS)])
        finally:
            await chatgpt.close_all()

    assert asyncio.run(go()) == 'press cmd+t\ndone "opened a new Safari tab"\n'
    starts = [e for e in codex.entries() if e.get("argv", [None])[0] == "app-server"]
    assert len(starts) == 3  # each signed-out app-server was closed, not reused
    assert not chatgpt._CLIENTS or all(c.account for c in chatgpt._CLIENTS.values())


def test_one_codex_process_serves_many_turns(codex):
    p = provider_for(codex)

    async def go():
        try:
            return [("".join([c async for c in p.stream(MSGS)])) for _ in range(3)]
        finally:
            await chatgpt.close_all()

    assert len(asyncio.run(go())) == 3
    assert sum(1 for e in codex.entries() if e.get("argv", [None])[0] == "app-server") == 1


# ------------------------------------------------- end to end: brain -> dry-run action
def jpeg_frame(seq=1):
    buf = BytesIO()
    Image.new("RGB", (1280, 800), "white").save(buf, "JPEG")
    return HEADER.pack(1, 0.5, seq) + buf.getvalue()


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, data=data)))


def test_open_a_new_safari_tab_reaches_a_dry_run_action_on_fixture_app(codex):
    """The done check: speech-free text task -> Freefall brain -> chatgpt: provider ->
    stub Codex app-server -> freefall_commands tool -> safety gate -> dry-run
    command for the FixtureApp client, acknowledged, task done."""
    cfg = Config(provider="chatgpt:", decider="local", codex_bin=codex.exe, data_dir=str(codex.home / "data"))

    async def run():
        hub = Hub(cfg)
        events = []
        try:
            with TemporaryDirectory(dir="/tmp") as tmp:
                async with (
                    unix_serve(hub.websocket, tmp + "/ws"),
                    unix_connect(tmp + "/ws", uri="ws://localhost/v1/session") as ws,
                ):
                    await send(
                        ws,
                        "session.create",
                        mode="dry-run",
                        modes=["dry-run", "background", "drive"],
                        target_app="FixtureApp",
                    )
                    await ws.send(jpeg_frame())
                    await send(ws, "input.text.append", text="open a new Safari tab")
                    async with asyncio.timeout(15):
                        while True:
                            ev = json.loads(await ws.recv())
                            events.append(ev)
                            d = ev["data"]
                            if ev["type"] == "computer.commands":
                                for c in d["cmds"]:
                                    await send(
                                        ws,
                                        "computer.command.results",
                                        results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)],
                                    )
                            elif ev["type"] == "error":
                                raise AssertionError(d)
                            elif ev["type"] == "task.updated" and d.get("state") in ("done", "stopped", "failed"):
                                break
        finally:
            await chatgpt.close_all()
        return events

    events = asyncio.run(run())
    final = [e["data"] for e in events if e["type"] == "task.updated"][-1]
    assert final["state"] == "done", final
    cmds = [c for e in events if e["type"] == "computer.commands" for c in e["data"]["cmds"]]
    assert [c["line"] for c in cmds] == ["press cmd+t", 'done "opened a new Safari tab"']
    safety = [e["data"] for e in events if e["type"] == "computer.safety.finished"]
    assert safety and all(s["outcome"] == "allow" for s in safety)  # the same gate as every provider
    created = next(e["data"] for e in events if e["type"] == "session.created")
    assert created.get("mode", "dry-run") == "dry-run"
    sent = [e["in"] for e in codex.entries() if "in" in e]
    tool_answers = [m for m in sent if "result" in m and "contentItems" in m["result"]]
    assert len(tool_answers) == 1
    print(
        f"\nDONE CHECK: {len(cmds)} dry-run command(s) {[c['line'] for c in cmds]}, "
        f"{len(safety)} safety check(s) allow, final state {final['state']}"
    )
