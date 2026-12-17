"""`open` for the Windows client: the planner learns it only where the
client opens (full-screen Drive and Dry-run), drive paths are folders and
not links, a name that matched no app is feedback even in Drive, and a
Windows open is never failed for the app not being "in front" (the client
names no app in front in full screen).

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio

import pytest

from freefall.brain.prompt import WINDOWS_OPEN_COMMAND_LINE, system_prompt
from freefall.commands import Command, Rejected, parse_line
from freefall.open_links import REFUSED, link_error
from freefall.server.dispatch import RECOVERY_HINTS, recoverable
from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import ack, client, send, until


def test_the_windows_app_client_prompt_teaches_open_with_start_menu_names():
    prompt = system_prompt(platform="windows", app_client=True)
    assert WINDOWS_OPEN_COMMAND_LINE in prompt
    assert 'write open "Name" with the name the Start menu shows' in prompt
    assert 'open "Microsoft Edge"' in prompt and 'open "Downloads"' in prompt
    assert "Press win to open Start" in prompt, "Start stays for what open cannot find"
    # macOS-only parts never reach Windows.
    assert "copy X Y W H" not in prompt and "Safari" not in prompt and "cmd+v" not in prompt
    assert 'open "Name"' not in system_prompt(platform="windows")
    assert system_prompt(platform="windows", app_client=True, guide=True) == system_prompt(
        platform="windows", guide=True
    )


def test_a_drive_path_is_a_folder_not_a_scheme():
    for path in [r"C:\Data\Downloads", "d:/Projects", r" E:\ "]:
        assert link_error(path) is None, path
    cmd = parse_line(r'open "C:\\Data\\Downloads"')
    assert isinstance(cmd, Command) and cmd.args["text"] == r"C:\Data\Downloads"
    for refused in ["c:notepad", "ms-settings:display", r"shell:AppsFolder\Chrome"]:
        assert link_error(refused) == REFUSED, refused
        assert isinstance(parse_line(f'open "{refused}"'), Rejected)


@pytest.mark.parametrize(
    ("mode", "create", "teaches"),
    [
        ("drive", dict(drive_consent=True), True),
        ("dry-run", {}, True),
        # The Windows client names a target app for Private mode and no capture field.
        ("background", dict(target_app="notepad"), False),
        ("drive", dict(drive_consent=True, target_app="notepad"), False),
    ],
)
def test_the_planner_learns_open_only_where_the_windows_client_opens(monkeypatch, mode, create, teaches):
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [['done "OK"']], seen)

    async def run():
        async with client(mode, platform="windows", **create) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="look at the screen")
            last = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, last)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    system = seen[0][0]
    assert (WINDOWS_OPEN_COMMAND_LINE in system) is teaches
    assert "Press win to open Start" in system


def test_an_open_name_that_matched_nothing_or_several_is_feedback_even_in_drive():
    """The client launched nothing, so the planner may try a listed name or Start."""
    not_found = "open_not_found: no Start menu app or folder has that name"
    assert recoverable(not_found, "drive") == RECOVERY_HINTS["open_not_found"]
    hint = recoverable("open_ambiguous: Google Chrome, Google\nDrive", "drive")
    assert "(Google Chrome, Google Drive)" in hint and "full name" in hint
    assert recoverable("open_ambiguous: A, B", "guide") is None
    for error in ("open_failed: access denied", "open_timeout", "off_target_app", "no_target_app"):
        assert recoverable(error, "drive") is None, error


def test_a_drive_run_goes_on_after_an_open_name_matched_nothing(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [['open "Photoshop"'], ['done "searched Start instead"']], seen)

    async def run():
        async with client("drive", platform="windows", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="start the photo editor for me")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"] == 'open "Photoshop"'
            error = "open_not_found: no Start menu app or folder has that name"
            await send(
                ws, "computer.command.results", results=[dict(cmd_id=first["cmd_id"], at=1, ok=False, error=error)]
            )
            last = (await until(ws, "computer.commands"))["cmds"][0]
            assert last["line"] == 'done "searched Start instead"'
            await ack(ws, last)
            await until(ws, "task.updated", state="done")
            assert not s.stopped

    asyncio.run(run())
    assert 'open "Photoshop" did not run (open_not_found)' in seen[1][1]


def test_a_windows_open_finishes_without_a_front_app_report(monkeypatch):
    """Full screen, the Windows client never names the app in front
    (privacy::frontmost_for_wire), so the post-open check has nothing to
    compare and the reported display name cannot fail it."""
    as_brain_host(monkeypatch, "windows")
    seen = []
    planner(monkeypatch, [['open "chrome"', 'done "OK"']], seen)

    async def run():
        async with client("drive", platform="windows", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="start the web browser for me")
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["line"] == 'open "chrome"' and cmd["mode"] == "drive"
            observed = {"via": "open", "open": "app", "opened_app": "Google Chrome"}
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True, observed=observed)],
            )
            last = (await until(ws, "computer.commands"))["cmds"][0]
            assert last["line"] == 'done "OK"'
            await ack(ws, last)
            await until(ws, "task.updated", state="done")
            assert not s.stopped

    asyncio.run(run())
