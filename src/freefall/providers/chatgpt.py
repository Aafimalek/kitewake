"""ChatGPT plan provider: plans through the user's own Codex CLI.

`chatgpt:` runs the Codex CLI the user already installed and signed in with
(`codex login`), in app-server mode over stdio (JSON-RPC, one JSON object per
line). People with a ChatGPT plan can then run Freefall without an API key.

What Freefall does and does not do here:

- It finds `codex` in the usual install folders, then absolute PATH folders
  (never empty, relative or current-folder entries), or takes an absolute
  `codex_bin` / FREEFALL_CODEX_BIN. The file and its folder must be owned by
  root or the user and not writable by others. It never installs or downloads
  it, and every Codex command runs with that one path, a trimmed environment
  (no API keys) and the home or an empty folder as working folder.
- It never reads, copies or forwards the user's Codex credentials. It only
  runs the CLI, which signs in by itself; sign-in state comes from the
  protocol's `account/read` (account type and plan, no token) or from
  `codex login status`, whose output is classified and never printed.
- Codex runs locked down: the shell, apps, plugins, browser, computer use,
  image tools, sub-agents and web search are off, every configured MCP server
  is disabled for this process (the list must be read in full, and the running
  app-server must then report no MCP server on, or the provider stops), the sandbox is read-only, approvals are never
  granted, threads are ephemeral (not saved) and the working directory is an
  empty folder. Freefall gives the model no tool, and starts Codex so that it
  adds none of its own (`QUIET`, `write_catalog`).
- The model writes its command lines as its message. Each finished line is
  yielded as Codex streams it (`ReplyLines`), so the first action starts while
  the rest is written, and goes through the same LineParser, safety gate and
  mode (dry-run, background, drive) as every other provider. (Codex 0.179
  hands over a tool call only when all of it is written, so lines in a tool
  call would all wait for the last one.) If Codex starts any tool, the turn is
  interrupted and the step fails closed.

Each `stream()` call is one ephemeral thread with one turn: the brain sends a
fresh system prompt and context every turn, so no history is kept in Codex.
The next step's thread is started while this step's reply is written
(`prestart_thread`), so its setup is done before the step needs it.
One app-server process is shared per event loop and binary.
"""

from __future__ import annotations

import asyncio
import copy
import atexit
import contextlib
import json
import os
import re
import subprocess
import threading
from collections import deque
from glob import glob
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from .. import __version__
from ..commands import CHANGES_NOTHING, POINTER, Command, LineParser
from .base import ConnectionLost, Delta, Frame, Message, ProviderError, ServiceStopped, StreamTiming, ToolSpec

MAX_LINES_PER_REPLY = 24
MAX_LINE_CHARS = 2000

REPLY_PREAMBLE = (
    "You are running inside Freefall through the Codex CLI. You have no tools. Freefall runs each line of your "
    "message as soon as you finish it. Write this turn's command lines as one message, one command per line and "
    "nothing else, then end your turn.\n\n"
)

# Codex features turned off for the Freefall process, when this Codex version
# has them (an unknown `--disable` name makes Codex refuse to start).
DISABLE_FEATURES = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "in_app_browser",
    "image_generation",
    "view_image",
    "multi_agent",
    "multi_agent_v2",
    "memories",
    "hooks",
    "goals",
    "sleep_tool",
    "tool_suggest",
    "web_search_request",
    "web_search_cached",
    "standalone_web_search",
    "skill_mcp_dependency_install",
    "request_permissions_tool",
)
# What Codex 0.179 and later add to every request, features off or not: tools to start and message other agents, a
# "primary agent in a team" role, a guide to the user's skills, and the folder and shell in use. A model that is told
# it has no tools and then gets them sometimes calls one, and each call is one more request before the first command.
QUIET = (
    "agents.enabled=false",
    "skills.include_instructions=false",
    "include_environment_context=false",
    "include_permissions_instructions=false",
    "tools.experimental_request_user_input.enabled=false",
)
# The rest of Codex's own tools (`exec`, `wait`, `tool_search`, `apply_patch`) come with the model: its row in Codex's
# model list asks for them, and no setting takes them away. So Codex gets its own list back without these.
CATALOG_KEY = "model_catalog_json"
NO_TOOLS = {
    "tool_mode": "direct",
    "multi_agent_version": None,
    "experimental_supported_tools": [],
    "apply_patch_tool_type": None,
    "supports_search_tool": False,
}
CATALOG_TIMEOUT_S = 5.0  # 0.1 s when Codex's own copy is fresh; it downloads the list when it is not
# Fail closed: refuse to run a Codex that cannot turn these off.
REQUIRED_DISABLED = ("shell_tool",)
# Thread items a Freefall turn may contain. Anything else means Codex used a
# tool it should not have: the turn is interrupted and the step fails.
ALLOWED_ITEMS = {"userMessage", "agentMessage", "reasoning", "plan", "contextCompaction"}
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_V1_APPROVALS = {"execCommandApproval", "applyPatchApproval"}
_V2_APPROVALS = {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}

SIGN_IN_HINT = "Run `codex login` in Terminal and choose Sign in with ChatGPT."
CUT_REPLY = re.compile(r"incomplete", re.I)  # "Incomplete response returned, reason: max_output_tokens"
INSTALL_HINT = (
    "Freefall could not find a trusted Codex CLI. Install it yourself (see developers.openai.com/codex), "
    "run `codex login`, or set codex_bin / FREEFALL_CODEX_BIN to its absolute path."
)
# Codex 0.179 sends no sign of life while it waits for the model. It takes a connection that died without a word
# for a slow answer for 5 minutes, and without a network it tries again after 5, 10, 20, 40 and 60 s for as long as the
# turn runs. In 200 recorded turns at low effort the first line came after 2 s, and after 5.7 s at most.
# More effort thinks longer in silence, so there only the turn's own limit ends the wait.
SILENCE_S = 30.0
QUICK_EFFORTS = ("none", "minimal", "low")
NO_NETWORK = re.compile(r"waiting for network|connection failed", re.I)  # in an error Codex tries again after
ROUTING_FAILED = re.compile(r"workspace routing discovery (?:failed|timed out)", re.I)  # account/read, offline
# thread/start answers in 25-185 ms; a thread started ahead that is not answered by then is not waited for.
SPARE_WAIT_S = 2.0
MAX_SPARES = 2  # the planner's next step, and the done check (brain/done_check.py)
SPEEDS = ("balanced", "fast", "fastest")  # Config.codex_speed
FAST_MODEL = "gpt-6-luna"  # what "fast" and "fastest" ask for when the user picked no model
PRIORITY = "priority"  # the service tier "fastest" asks for
TIER_REFUSED = re.compile(r"service[ _-]?tier|priority (?:tier|processing)|unknown variant\W+priority|fast mode", re.I)
MODEL_NOT_ON_PLAN = re.compile(r"model_not_found|model is not supported|model[^.]{0,80}does not exist", re.I)


def codex_error(prefix: str, err: Any, model: str | None, *, by_speed: bool = False) -> str:
    """Codex's error in plain words. Codex often passes the API's JSON body
    on as its message; the readable part is the inner message, which a
    200-character cut of the raw JSON can lose. A model the ChatGPT plan does
    not offer gets a next step: `model` is the name Freefall asked for, "" when
    it asked for none (Codex then uses the model from its own settings), and
    None when the caller does not know. by_speed: the speed setting chose it,
    not the user."""
    raw = str((err.get("message") if isinstance(err, dict) else None) or "unknown")
    text, code = raw, ""
    start = raw.find("{")
    if start >= 0:
        try:
            body, _ = json.JSONDecoder().raw_decode(raw[start:])
        except ValueError:
            body = None
        inner = body.get("error") if isinstance(body, dict) else None
        inner = inner if isinstance(inner, dict) else body if isinstance(body, dict) else {}
        if isinstance(inner.get("message"), str) and inner["message"].strip():
            text = (raw[:start].strip(" :") + ": " if raw[:start].strip(" :") else "") + inner["message"].strip()
            code = str(inner.get("code") or "")
    out = f"{prefix}: {text[:300]}"
    if code == "model_not_found" or MODEL_NOT_ON_PLAN.search(raw):
        if by_speed:
            out += f' The speed setting chose "{model}". Set Speed to Balanced to use the default model.'
        elif model:
            out += f' Freefall asked Codex for "{model[:80]}". Set the model to "default" so Codex picks one your ChatGPT plan includes.'
        elif model == "":
            out += (
                ' Freefall asked for no model, so Codex used the model in its own settings (the "model" line in'
                " ~/.codex/config.toml). Remove that line or set a model your ChatGPT plan includes."
            )
        else:
            out += ' Set the model to "default", and check the "model" line in ~/.codex/config.toml.'
    return out


# ------------------------------------------------------------------ finding the CLI
# Groups whose members can already act as root (macOS): a folder they may write
# to is as trusted as a root-owned one. Homebrew's /opt/homebrew/bin is admin-writable.
_TRUSTED_GIDS = {0, 80}  # wheel, admin
_SYSTEM_PATH = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def _candidate_dirs(home: Path) -> list[str]:
    """Where `codex` usually lives. Searched before PATH, so an earlier PATH
    folder cannot shadow a normal install."""
    dirs = [
        str(home / ".local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        str(home / ".npm-global/bin"),
        str(home / ".bun/bin"),
        str(home / ".volta/bin"),
        str(home / ".cargo/bin"),
    ]
    dirs += sorted(glob(str(home / ".nvm/versions/node/*/bin")), reverse=True)
    return dirs


def ownership_issue() -> str | None:
    """Windows needs a native ownership check before we can trust a CLI."""
    if not hasattr(os, "getuid"):
        return (
            "Freefall could not find a trusted Codex CLI because file ownership checks "
            "are unavailable on this platform. Choose another provider."
        )
    return None


def _safe_owner(path: Path) -> bool:
    """Owned by root or this user, not writable by others (or by a group that is not wheel/admin)."""
    if ownership_issue():
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o002:
        return False
    return not (st.st_mode & 0o020) or st.st_gid in _TRUSTED_GIDS


def trusted_executable(path: str | Path) -> str | None:
    """`path` itself (absolute, unresolved) when it is an executable file that
    nobody but root, admins or this user can replace: the file, its folder,
    and the file and folder a symlink points to. Else None."""
    p = Path(path)
    if not p.is_absolute():
        return None
    try:
        real = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not real.is_file() or not os.access(real, os.X_OK):
        return None
    if all(_safe_owner(x) for x in {p.parent, real, real.parent}):
        return str(p)
    return None


def _path_dirs(env: dict[str, str]) -> list[str]:
    """PATH folders that may be searched: absolute only, never empty, relative or the current folder."""
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        cwd = None
    out = []
    for entry in env.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry) or os.path.realpath(entry) == cwd:
            continue
        out.append(entry)
    return out


def find_codex(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to the user's Codex CLI, or None. Looks only; never installs.

    An explicit `codex_bin` / FREEFALL_CODEX_BIN must be an absolute path to
    a trusted executable, and nothing else is tried. Otherwise the usual install
    folders come first, then absolute PATH folders (empty, relative and
    current-folder entries are skipped). Every candidate must pass
    `trusted_executable`. Callers keep the returned path and use it for every
    Codex command they run."""
    if os.name == "nt" and getattr(config, "codex_bin", "") == "windows-store":
        from ._store import store_codex

        return store_codex()
    if ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = (getattr(config, "codex_bin", "") or env.get("FREEFALL_CODEX_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    for folder in [*_candidate_dirs(home or Path.home()), *_path_dirs(env)]:
        if folder in seen or not _safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = trusted_executable(os.path.join(folder, "codex"))
        if found:
            return found
    return None


# Environment the Codex CLI gets: what it needs to run and reach the network,
# never the brain's API keys (OPENAI_API_KEY and friends) or anything else.
_ENV_KEEP = {
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TMPDIR",
    "LANG",
    "TERM",
    "CODEX_HOME",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "all_proxy",
    "__CF_USER_TEXT_ENCODING",
}


# Folders, no secrets. Codex reads the machine's settings under ProgramData; without SystemDrive Windows cannot name
# that folder and makes one called "%SystemDrive%" where the process runs.
_WINDOWS_KEEP = {
    *("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "PROGRAMDATA"),
    *("USERPROFILE", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA"),
}


def child_env(codex: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """A trimmed environment for Codex. PATH holds only trusted folders: where
    `codex` was found, where it really lives (an npm install runs
    `#!/usr/bin/env node`), the usual install folders and the system ones."""
    env = os.environ if env is None else env
    out = {k: v for k, v in env.items() if k in _ENV_KEEP or k.startswith("LC_")}
    if os.name == "nt":
        import ctypes

        system = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)):
            raise OSError("Windows system directory unavailable")
        out.update({k: v for k, v in env.items() if k.upper() in _WINDOWS_KEEP})
        out["PATH"] = os.pathsep.join([os.path.dirname(codex), system.value])
        return out
    folders = [
        os.path.dirname(codex),
        os.path.dirname(os.path.realpath(codex)),
        *_candidate_dirs(home or Path.home()),
        *_SYSTEM_PATH,
    ]
    path: list[str] = []
    for f in folders:
        if f not in path and os.path.isdir(f) and _safe_owner(Path(f)):
            path.append(f)
    out["PATH"] = os.pathsep.join(path)
    return out


def _run(argv: list[str], timeout: float = 15) -> subprocess.CompletedProcess | None:
    """Run a Codex CLI command: trimmed environment, home folder as the working
    folder (no project config from wherever the brain was started)."""
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=child_env(argv[0]),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            cwd=str(Path.home()),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def login_status(codex: str, run: Callable[..., Any] = _run) -> str:
    """ "chatgpt", "api-key", "signed-out" or "unknown". Runs `codex login status`
    and classifies its words; the output itself is never returned or printed."""
    r = run([codex, "login", "status"])
    if r is None:
        return "unknown"
    text = f"{r.stdout or ''}\n{r.stderr or ''}".lower()
    if r.returncode != 0 or "not logged in" in text:
        return "signed-out"
    if "chatgpt" in text:
        return "chatgpt"
    if "api key" in text:
        return "api-key"
    return "unknown"


def available_features(codex: str, run: Callable[..., Any] = _run) -> set[str]:
    r = run([codex, "features", "list"])
    if r is None or r.returncode != 0:
        return set()
    return {line.split()[0] for line in r.stdout.splitlines() if line.strip()}


MCP_LIST_FAILED = "could not list Codex MCP servers, so Freefall cannot turn them off"


def mcp_server_names(codex: str, run: Callable[..., Any] = _run, flags: Sequence[str] = ()) -> list[str] | None:
    """Names of every MCP server in the user's Codex config (only the names are
    kept), or None when the list cannot be read completely. `flags` are the
    app-server's `--disable` flags: with plugins off, plugin servers are gone,
    and an override for a server Codex does not have makes it refuse to start."""
    r = run([codex, *flags, "mcp", "list", "--json"])
    if r is None or r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    names = []
    for s in data:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"]:
            return None  # an entry we cannot name is a server we cannot turn off
        names.append(s["name"])
    return names


def write_catalog(codex: str, path: Path, run: Callable[..., Any] = _run) -> bool:
    """Write Codex's own model list to `path`, with the tools each model brings
    taken out. False when this Codex cannot print the list (older versions) or
    the file cannot be written, and there is none from an earlier launch: Codex
    then runs with its own list, as before. The earlier one keeps the command
    line the same, so a task still finds the app-server its warm-up started.
    The list comes from Codex at every launch, so a new model is not missed."""
    return _new_catalog(codex, path, run) or path.is_file()


def _new_catalog(codex: str, path: Path, run: Callable[..., Any]) -> bool:
    r = run([codex, "debug", "models"], timeout=CATALOG_TIMEOUT_S)
    try:
        catalog = json.loads(r.stdout) if r is not None and r.returncode == 0 else None
        models = catalog["models"]
        if not models:
            return False
        for row in models:
            row.update({k: v for k, v in NO_TOOLS.items() if k in row})
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    fresh = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}")
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fresh.write_text(json.dumps(catalog), encoding="utf-8")
        fresh.replace(path)  # whole or not at all: another app-server may be reading it
    except OSError:
        with contextlib.suppress(OSError):  # a virus scanner may still have it open
            fresh.unlink(missing_ok=True)
        return False
    return True


def quiet_flags(catalog: str = "") -> list[str]:
    settings = [*QUIET, *([f"{CATALOG_KEY}={json.dumps(catalog)}"] if catalog else [])]
    return [x for setting in settings for x in ("-c", setting)]


def without_quiet(argv: Sequence[str]) -> list[str]:
    """The same command line without quiet_flags(). The lockdown stays."""
    out: list[str] = []
    for a in argv:
        if a in QUIET or a.startswith(f"{CATALOG_KEY}="):
            out.pop()  # its -c
        else:
            out.append(a)
    return out


def launch_argv(codex: str, run: Callable[..., Any] = _run, catalog: Path | None = None) -> list[str]:
    """The locked-down `codex app-server` command line. Raises ProviderError when
    this Codex cannot be locked down (fail closed). catalog: where to keep the
    model list without tools (write_catalog)."""
    features = available_features(codex, run)
    if not features:  # it did not run: "update Codex" would be the wrong advice
        raise ProviderError("the Codex CLI did not start or did not answer in time. Try again in a minute.")
    missing = [f for f in REQUIRED_DISABLED if f not in features]
    if missing:
        raise ProviderError(
            f"this Codex CLI cannot turn off {', '.join(missing)}, so Freefall will not run it. "
            "Update Codex (`codex --version`) and try again."
        )
    flags = [x for f in DISABLE_FEATURES if f in features for x in ("--disable", f)]
    names = mcp_server_names(codex, run, flags)
    if names is None:
        raise ProviderError(MCP_LIST_FAILED)
    argv = [codex, "app-server", *flags, "-c", 'web_search="disabled"']
    argv += quiet_flags(str(catalog) if catalog is not None and write_catalog(codex, catalog, run) else "")
    for name in names:  # every server, also those already off: the override is what we can prove
        if not _BARE_KEY.match(name):
            raise ProviderError(
                f"cannot turn off the Codex MCP server {name!r} for Freefall; rename or disable "
                "it in ~/.codex/config.toml"
            )
        argv += ["-c", f"mcp_servers.{name}.enabled=false"]
    return argv


def disabled_mcp_servers(argv: Sequence[str]) -> set[str]:
    """The MCP server names `launch_argv` turned off."""
    return {
        a[len("mcp_servers.") : -len(".enabled=false")]
        for a in argv
        if a.startswith("mcp_servers.") and a.endswith(".enabled=false")
    }


async def verify_no_mcp(client: "CodexClient", disabled: set[str]) -> None:
    """Ask the running app-server which MCP servers it has. Every one must be a
    server Freefall turned off, with no tools. Anything else, or no answer,
    stops the provider before any thread starts (fail closed)."""
    cursor = None
    for _ in range(50):
        params: dict[str, Any] = {"detail": "toolsAndAuthOnly"}
        if cursor:
            params["cursor"] = cursor
        try:
            page = await client.request("mcpServerStatus/list", params, timeout=30)
        except ProviderError as exc:
            raise ProviderError(
                f"could not confirm that Codex MCP servers are off ({exc}), so Freefall will not use this Codex"
            ) from exc
        data = page.get("data") if isinstance(page, dict) else None
        if not isinstance(data, list):
            raise ProviderError("could not confirm that Codex MCP servers are off (unexpected answer)")
        for server in data:
            name = server.get("name") if isinstance(server, dict) else None
            if name not in disabled or server.get("tools"):
                raise ProviderError(
                    f"the Codex MCP server {name!r} is still on, so Freefall will not use this Codex. "
                    "Disable it in ~/.codex/config.toml"
                )
        cursor = page.get("nextCursor")
        if not cursor:
            return
    raise ProviderError("could not confirm that Codex MCP servers are off (too many pages)")


# ---------------------------------------------------------------------- transport
class CodexStopped(ServiceStopped):
    """The Codex CLI ended while an answer was due."""


class Transport:
    """One JSON-RPC peer: newline-delimited JSON objects."""

    async def send(self, msg: dict) -> None:
        raise NotImplementedError

    async def recv(self) -> dict | None:
        """Next message, or None when the peer is gone."""
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError

    def stderr_tail(self) -> str:
        return ""


_LIVE_PIDS: set[int] = set()


@atexit.register
def _kill_leftovers() -> None:
    for pid in list(_LIVE_PIDS):
        try:
            os.kill(pid, 15)
        except OSError:
            pass


class ProcessTransport(Transport):
    """Runs the Codex CLI as a child process and speaks JSON-RPC on its stdio."""

    def __init__(self, argv: list[str], cwd: str | None = None, env: dict[str, str] | None = None):
        self.argv, self.cwd = argv, cwd
        self.env = child_env(argv[0]) if env is None else env
        self.proc: asyncio.subprocess.Process | None = None
        self._err: deque[str] = deque(maxlen=20)
        self._err_task: asyncio.Task | None = None

    async def start(self) -> None:
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.argv,
                cwd=self.cwd,
                env=self.env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=32 * 1024 * 1024,
            )
        except OSError as exc:
            raise ProviderError(f"could not start the Codex CLI ({exc.strerror or exc})") from exc
        _LIVE_PIDS.add(self.proc.pid)
        self._err_task = asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        while line := await self.proc.stderr.readline():
            self._err.append(line.decode("utf-8", "replace").rstrip())

    def stderr_tail(self) -> str:
        return " | ".join(list(self._err)[-3:])[-400:]

    async def send(self, msg: dict) -> None:
        if not self.proc or not self.proc.stdin or self.proc.stdin.is_closing():
            raise CodexStopped("the Codex CLI is not running")
        self.proc.stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode())
        try:
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise CodexStopped("the Codex CLI closed its input") from exc

    async def recv(self) -> dict | None:
        assert self.proc and self.proc.stdout
        while True:
            try:
                line = await self.proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue  # an oversized line: skip it rather than stall
            if not line:
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                return msg

    async def close(self) -> None:
        p = self.proc
        if p is None:
            return
        if p.returncode is None:
            try:
                if p.stdin and not p.stdin.is_closing():
                    p.stdin.close()
                async with asyncio.timeout(2):
                    await p.wait()
            except (TimeoutError, ProcessLookupError, OSError):
                try:
                    p.kill()
                    await p.wait()
                except ProcessLookupError:
                    pass
        _LIVE_PIDS.discard(p.pid)
        if self._err_task:
            self._err_task.cancel()


# ------------------------------------------------------------------ JSON-RPC client
class CodexClient:
    """JSON-RPC client for `codex app-server`. Routes server requests and
    notifications to the thread they belong to."""

    def __init__(self, transport: Transport):
        self.t = transport
        self._next = 0
        self._pending: dict[Any, asyncio.Future] = {}
        self._threads: dict[str, asyncio.Queue] = {}
        self._reader: asyncio.Task | None = None
        self.closed = False
        self.account: dict | None = None
        self.loop = asyncio.get_running_loop()
        # The next step's thread, started ahead (prestart_thread): its thread/start parameters and the request.
        self.spares: dict[str, asyncio.Future] = {}  # threads started ahead, by their parameters
        self.models: set[str] | None = None  # what Codex lists for this account, once asked
        self.refused: set[str] = set()  # models Codex would not run for this account (brain/done_check.py)
        self.tier_refused: dict[str, str] = {}  # model -> what to tell the user once Codex refused its priority tier

    async def start(self) -> None:
        self._reader = asyncio.create_task(self._read_loop())
        await self.request(
            "initialize",
            {
                "clientInfo": {"name": "freefall", "title": "Freefall", "version": __version__},
            },
            timeout=30,
        )
        await self.t.send({"method": "initialized"})
        try:
            acct = await self.request("account/read", {}, timeout=30)
        except ProviderError as exc:
            if ROUTING_FAILED.search(str(exc)):
                lost = "Codex could not reach its service to read your account"
                raise ProviderError(lost) from ConnectionLost(str(exc))
            raise
        self.account = acct.get("account") if isinstance(acct, dict) else None

    async def _read_loop(self) -> None:
        try:
            while (msg := await self.t.recv()) is not None:
                if "method" in msg:
                    tid = (msg.get("params") or {}).get("threadId") if isinstance(msg.get("params"), dict) else None
                    q = self._threads.get(tid) if isinstance(tid, str) else None
                    if q is not None:
                        q.put_nowait(msg)
                    elif "id" in msg:  # a server request for no thread we run: refuse it
                        await self._refuse(msg)
                elif isinstance(
                    msg.get("id"), int
                ):  # as we sent it; a list would end this loop, and the client with it
                    fut = self._pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
        except ProviderError:
            pass
        finally:
            self.closed = True
            gone = CodexStopped("the Codex CLI stopped" + (f": {self.t.stderr_tail()}" if self.t.stderr_tail() else ""))
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(gone)
            self._pending.clear()
            for q in self._threads.values():
                q.put_nowait(None)

    async def _refuse(self, msg: dict) -> None:
        await self.reply(msg, error={"code": -32601, "message": "not supported by Freefall"})

    async def request(self, method: str, params: dict, timeout: float = 60, *, speed_model: str = "") -> Any:
        """speed_model: the model the speed setting chose for this request, named in the error if Codex refuses it."""
        if self.closed:
            raise CodexStopped("the Codex CLI is not running")
        self._next += 1
        rid = self._next
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            # asyncio.timeout, not wait_for: on Python 3.11 wait_for drops a
            # cancel that lands as the reply arrives (see stream()).
            async with asyncio.timeout(timeout):
                await self.t.send({"method": method, "id": rid, "params": params})
                msg = await fut
        except TimeoutError as exc:
            raise ProviderError(f"the Codex CLI did not answer {method} in {timeout:.0f} s") from exc
        finally:
            if self._pending.pop(rid, None) is not None:
                fut.cancel()
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {}
            raise ProviderError(
                codex_error(f"Codex {method} failed", err, speed_model or None, by_speed=bool(speed_model))
            )
        return msg.get("result")

    async def reply(self, request: dict, result: Any = None, error: dict | None = None) -> None:
        body: dict[str, Any] = {"id": request["id"]}
        body.update({"error": error} if error is not None else {"result": result})
        try:
            await self.t.send(body)
        except ProviderError:
            pass

    def subscribe(self, thread_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._threads[thread_id] = q
        if self.closed:
            q.put_nowait(None)
        return q

    def unsubscribe(self, thread_id: str) -> None:
        self._threads.pop(thread_id, None)

    def drop_spares(self) -> None:
        for task in self.spares.values():
            task.cancel()
        self.spares.clear()

    async def close(self) -> None:
        self.closed = True
        self.drop_spares()
        await self.t.close()
        if self._reader:
            self._reader.cancel()


# What the last threads were started with, by their parameters, oldest first. They outlive an app-server.
_RECENT: dict[str, dict] = {}


def prestart_recent(client: CodexClient, models: set[str]) -> None:
    """Before a task: set up the threads the last one used, those for a model
    Codex still offers (`models`) or for Codex's own choice. Its first step
    then finds its thread ready, as every later step does. On a new one,
    gpt-6-luna wrote its first line after 3.4 s in place of 1.1 s."""
    for params in list(_RECENT.values()):
        if params.get("model", "") in models | {""}:
            prestart_thread(client, params)


def prestart_thread(client: CodexClient, params: dict) -> None:
    """Start the next step's thread now. Codex sets a new thread up for 0.5 to
    1.6 s after thread/start answers, and the first turn on it waits for that
    (Codex 0.179). A thread started while this step's reply is written is
    ready when the next step needs it. thread/start carries the instructions
    only, nothing about the screen, and calls no model. One spare for these
    exact parameters, and at most MAX_SPARES per app-server."""
    key = json.dumps(params, sort_keys=True)
    _RECENT.pop(key, None)
    _RECENT[key] = params
    while len(_RECENT) > MAX_SPARES:
        del _RECENT[next(iter(_RECENT))]
    if client.closed or key in client.spares:
        return
    while len(client.spares) >= MAX_SPARES:
        client.spares.pop(next(iter(client.spares))).cancel()  # the oldest
    try:
        task = asyncio.ensure_future(client.request("thread/start", params))
    except RuntimeError:
        return  # the event loop is shutting down
    task.add_done_callback(lambda t: t.cancelled() or t.exception())
    client.spares[key] = task


async def take_thread(client: CodexClient, params: dict) -> str:
    """The spare thread's id when it was started with these exact parameters
    and Codex accepted it, else "". A spare Codex has not answered within
    SPARE_WAIT_S is dropped, so a lost request never holds up a step."""
    task = client.spares.pop(json.dumps(params, sort_keys=True), None)
    if task is None:
        return ""
    if not task.done():
        await asyncio.wait([task], timeout=SPARE_WAIT_S)
    if not task.done():
        task.cancel()
        return ""
    if task.cancelled() or task.exception() is not None:
        return ""
    return str(((task.result() or {}).get("thread") or {}).get("id") or "")


# One app-server per command line, on the event loop that started it.
_CLIENTS: dict[tuple[str, ...], CodexClient] = {}
_LOCKS: dict[tuple[str, ...], tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = {}


async def shared_client(
    argv: list[str], cwd: str | None, transport_factory: Callable[[list[str], str | None], Transport] | None = None
) -> CodexClient:
    loop = asyncio.get_running_loop()
    key = tuple(argv)
    if key not in _LOCKS or _LOCKS[key][0] is not loop:
        _LOCKS[key] = (loop, asyncio.Lock())
    async with _LOCKS[key][1]:
        client = _CLIENTS.get(key)
        if client is not None and not client.closed and client.loop is loop:
            return client
        if client is not None and client.loop is loop:
            # It died. Its process may still run, and a process id left in _LIVE_PIDS can be another program's
            # by the time _kill_leftovers() ends it.
            await client.close()
        client = await _start_client(argv, cwd, transport_factory)
        _CLIENTS[key] = client
        return client


async def _start_client(
    argv: list[str], cwd: str | None, transport_factory: Callable[[list[str], str | None], Transport] | None
) -> CodexClient:
    """A signed-in app-server. A Codex that does not know quiet_flags() stops
    at once: then it runs without them, slower but as locked down."""
    try:
        return await _connect_client(argv, cwd, transport_factory)
    except CodexStopped:
        loud = without_quiet(argv)
        if loud == argv:
            raise
    return await _connect_client(loud, cwd, transport_factory)


async def _connect_client(
    argv: list[str], cwd: str | None, transport_factory: Callable[[list[str], str | None], Transport] | None
) -> CodexClient:
    transport = (transport_factory or ProcessTransport)(argv, cwd)
    if hasattr(transport, "start"):
        await transport.start()
    client = CodexClient(transport)
    try:
        await client.start()
        await verify_no_mcp(client, disabled_mcp_servers(argv))
        if not client.account:
            # A signed-out app-server is never kept: it read the login once at
            # start, so after `codex login` the next request must start a new
            # one to see it (public #1533).
            raise ProviderError(f"the Codex CLI is not signed in. {SIGN_IN_HINT}")
        return client
    except BaseException:
        await client.close()
        raise


async def recheck() -> None:
    """Revalidate a warm desktop process before a new task can send anything."""
    for key, client in list(_CLIENTS.items()):
        if client.loop is not asyncio.get_running_loop():
            continue
        try:
            reply = await client.request("account/read", {}, timeout=3)
            if isinstance(reply, dict) and client.account and reply.get("account") == client.account:
                async with asyncio.timeout(3):
                    await verify_no_mcp(client, disabled_mcp_servers(list(key)))
                continue
        except (ProviderError, TimeoutError):
            pass  # A fresh start repeats all checks and reports any error.
        del _CLIENTS[key]
        await client.close()


async def close_all() -> None:
    """Stop every app-server this process started (tests, shutdown)."""
    for key, client in list(_CLIENTS.items()):
        _CLIENTS.pop(key, None)
        await client.close()
    _LOCKS.clear()


# ------------------------------------------------------------------------ provider
class TurnFailed(ProviderError):
    """Codex or its connection failed during a turn (not a step Freefall refused)."""


# Codex's words for a failure that passes by itself. It has tried several times by then, but on one connection.
CUT_OFF = re.compile(
    r"stream (?:disconnected|closed|error|reset)|error sending request|connection (?:lost|reset|closed|failed|refused)"
    r"|(?:request|operation) timed out",
    re.I,
)
BUSY = re.compile(
    r"overloaded|high demand|at capacity|try again (?:later|in a)|internal server error|\b50[0234]\b", re.I
)


def turn_failed(prefix: str, err: Any, model: str, *, by_speed: bool) -> TurnFailed:
    """The turn's error, marked for one more try (base.blip_delay) when it passes by itself. A plan's limit does not."""
    failed = TurnFailed(codex_error(prefix, err, model, by_speed=by_speed))
    raw = str(err.get("message") if isinstance(err, dict) else "")
    if re.search(r"usage limit|quota|billing", raw, re.I):
        return failed
    if CUT_OFF.search(raw):
        failed.__cause__ = ConnectionLost(str(failed))
    elif BUSY.search(raw):
        failed.__cause__ = ServiceStopped(str(failed))
    return failed


def as_json(text: str) -> str:
    """A reply that is one JSON object or list (a structured decider asked for it), on one line; else ""."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].removeprefix("json").strip()
    try:
        value = json.loads(text) if text[:1] in ("{", "[") else None
    except ValueError:
        return ""
    return "" if value is None else json.dumps(value, ensure_ascii=False)


# A `done` line whose summary has begun, after what LineParser lets stand before a command (a bullet, a number, `).
DONE_BEGUN = re.compile(r"\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?(?:done|finish)\s*[\"“]", re.I)
# A line that acts on an element. LineParser refuses it here: only the brain has the element table.
ON_ELEMENT = re.compile(r"\W*(?:press|type|focus|click)\s+#\d", re.I)


def acts(line: str, commands: list) -> bool:
    """A line, read as `commands`, that certainly does not leave the app as it
    was. A done after one is a claim; after any other its summary is waited for."""
    return any(
        c.verb not in CHANGES_NOTHING if isinstance(c, Command) else ON_ELEMENT.match(line) is not None
        for c in commands
    )


class ReplyLines:
    """The command lines of one reply, out of Codex's message events.

    `feed` returns each line once its newline is written. The last line has no
    newline: `end` returns it once the whole reply has arrived, so a line cut
    in the middle (`click 640 3` for `click 640 300`) never runs. Each line is
    a Delta at its offset in the reply. A retry, or a finished message that
    differs from what was streamed, counts as a new attempt, so the brain runs
    only what did not already run and stops when the two disagree
    (brain/stream_guard.py).

    Lines wait for the end of the reply:
    - from the first line at a screenshot position on. Sent one by one, the
      effect of the first click reaches the next screenshot before the second
      click goes out, and the stale-target check then often refuses it, which
      costs a whole step. A `done` that has begun is the end of that wait: no
      line after it runs.
    - from the first line of prose on. What follows may quote the screen
      ("The page says:", then "press return"), so no command after prose runs:
      `end` returns the prose alone, and the brain asks for commands.
    - in a message that Codex does not call the final answer, until it is
      finished. Only then is it certain that it is not commentary.

    cut_claims: a `done` after a line that may act is a claim, checked on the
    screen after those lines. Its summary is not waited for: `done` goes out as
    soon as it begins, and `claimed` says the rest of the reply is not needed.

    Text that Codex marks as commentary is not the reply. It is read only when
    the turn ends with nothing else."""

    def __init__(self, cut_claims: bool = False) -> None:
        self.attempt = 0
        self.sent = False  # a line went out, in any attempt
        self.cut_claims = cut_claims
        self.claimed = False
        self._clear()

    def _clear(self) -> None:
        self._texts: dict[str, str] = {}  # message id -> its text, in the order they were written
        self._phases: dict[str, Any] = {}
        self._finished: set[str] = set()
        self._lines = self._offset = 0  # sent in this attempt

    def restart(self) -> None:
        """Codex asks the model again: the reply starts over."""
        self.attempt += 1
        self._clear()

    def start(self, item: dict) -> None:
        item_id = str(item.get("id") or "")
        self._texts.setdefault(item_id, "")
        self._phases[item_id] = item.get("phase")

    def feed(self, item_id: str, text: str) -> list[Delta]:
        self._texts[item_id] = self._texts.get(item_id, "") + text
        return self._take(whole=False)

    def finish(self, item: dict) -> list[Delta]:
        """Codex finished a message and sends all of its text."""
        item_id = str(item.get("id") or "")
        streamed, phase = self._texts.get(item_id, ""), self._phases.get(item_id)
        text = item["text"] if isinstance(item.get("text"), str) else streamed
        if self._lines and (text != streamed or item.get("phase") == "commentary" != phase):
            self.attempt += 1  # not the message its lines went out from: the brain compares the two
            self._lines = self._offset = 0
        self._texts[item_id] = text
        self._phases[item_id] = item.get("phase") or phase
        self._finished.add(item_id)
        return self._take(whole=False)

    def end(self) -> list[Delta]:
        """The whole reply arrived: its last line too."""
        return self._take(whole=True)

    @property
    def complete(self) -> bool:
        """The reply has text, and Codex finished every message of it."""
        return self._texts.keys() <= self._finished and bool(self._text(whole=True).strip())

    def _text(self, whole: bool, commentary: bool = False) -> str:
        parts = []
        for item_id, text in self._texts.items():
            phase = self._phases.get(item_id)
            if (phase == "commentary") != commentary:
                continue
            if not whole and item_id not in self._finished and phase != "final_answer":
                break
            parts.append(text)
        return "\n".join(parts)

    def _take(self, whole: bool) -> list[Delta]:
        text = self._text(whole)
        if whole and not self.sent and not text.strip():
            text = self._text(whole, commentary=True)
        if whole and not self.sent and (value := as_json(text)):
            return self._out([value])
        written = text.replace("\r", "\n").split("\n")
        done_begun = not whole and DONE_BEGUN.match(written.pop()) is not None  # the last one is still being written
        parser = LineParser()  # reads each line as the brain will
        lines: list[str] = []
        prose: list[str] = []
        acted = False
        ready = 0  # lines up to the last command: a code fence says nothing yet about what follows
        for line in filter(None, map(str.strip, written)):
            seen = len(parser.prose)
            commands = parser.feed(line + "\n")
            if len(parser.prose) > seen:
                prose.append(line)
            at_position = any(isinstance(c, Command) and c.verb in POINTER for c in commands)
            if not whole and (prose or at_position and not done_begun):
                break
            acted = acted or acts(line, commands)
            if not prose and len(lines) < MAX_LINES_PER_REPLY:
                lines.append(line[:MAX_LINE_CHARS])
                ready = len(lines) if commands or whole or done_begun else ready
        out = self._out(lines[self._lines : ready] + (prose if whole else []))
        if done_begun and self.cut_claims and not prose and acted:
            out += self._out(["done"])
            self.claimed = True
        return out

    def _out(self, lines: list[str]) -> list[Delta]:
        out = []
        for line in lines:
            out.append(Delta(line + "\n", self._offset, self.attempt))
            self._offset += len(line) + 1
        self._lines += len(out)
        self.sent = self.sent or bool(out)
        return out


def build_input(messages: Sequence[Message], images: Sequence[Frame]) -> tuple[str, list[dict]]:
    """(instructions, turn input). Images go inline as data URLs, never to disk."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    convo = [m for m in messages if m.role != "system" and m.content]
    if len(convo) == 1:
        text = convo[0].content
    else:
        text = "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    items: list[dict] = [{"type": "image", "url": f.data_url()} for f in images]
    items.append(
        {"type": "text", "text": text or "Look at the screen and choose the next commands.", "text_elements": []}
    )
    return REPLY_PREAMBLE + system, items


def thread_instructions(system: str) -> str:
    """What stream() starts a thread with for this system prompt, so one started ahead is the one it takes."""
    return build_input([Message("system", system)], [])[0]


class ChatGPTProvider:
    """Plans with the user's ChatGPT plan through their own Codex CLI."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(
        self,
        model: str = "",
        *,
        codex_bin: str | None = None,
        workdir: str | None = None,
        effort: str = "low",
        speed: str = "balanced",
        argv: list[str] | None = None,
        transport_factory: Callable[[list[str], str | None], Transport] | None = None,
        turn_timeout_s: float = 90.0,
        silence_s: float = SILENCE_S,
        find: Callable[[], str | None] | None = None,
    ):
        if speed not in SPEEDS:
            raise ProviderError(f"unknown codex_speed {speed!r}; use one of {', '.join(SPEEDS)}")
        self.model = "" if model in ("", "default") else model
        self.name = f"chatgpt:{self.model or 'default'}"
        self.codex_bin = codex_bin
        self._find = find  # looks for Codex again when codex_bin is gone
        self.workdir = workdir
        self.effort = effort
        self.speed = speed
        self.on_notice: Callable[[str], None] | None = None  # told, once each, how a task differs from its speed
        self._noticed: set[str] = set()
        self._rows: dict[str, dict] | None = None  # Codex's models, read once per task by a faster speed
        self.cut_claims = False  # ReplyLines; set by the brain's done check, which looks at the screen instead
        self.on_asked: Callable[[], None] | None = None  # called once the model has this step's request
        self._list_failed = False
        self._argv = argv
        self._launch_lock = asyncio.Lock()
        self._factory = transport_factory
        self.turn_timeout_s = turn_timeout_s
        self.silence_s = silence_s if effort in QUICK_EFFORTS else turn_timeout_s
        self.timing = StreamTiming()

    def _moved(self) -> bool:
        """The Store updated Codex during this task: its folder is named after the version."""
        return bool(self._find and self.codex_bin) and not os.path.isfile(self.codex_bin)

    def _launch(self) -> list[str]:
        if self._moved():
            self.codex_bin, self._argv = self._find(), None
        if self._argv is None:
            if not self.codex_bin:
                raise ProviderError(ownership_issue() or INSTALL_HINT)
            catalog = Path(self.workdir).with_name("chatgpt-models.json") if self.workdir else None
            self._argv = launch_argv(self.codex_bin, catalog=catalog)
        return self._argv

    async def _client(self, *, shared: bool = True) -> CodexClient:
        # The first turn can arrive while warm() is checking the local installation.
        async with self._launch_lock:
            known = self._argv is not None and not self._moved()
            argv = self._argv if known else await asyncio.to_thread(self._launch)
        if self.workdir:
            Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        connect = shared_client if shared else _start_client
        return await connect(argv, self.workdir, self._factory)

    async def list_models(self) -> dict[str, str]:
        """Visible screenshot planners, keyed by the model to send to thread/start.

        Settings runs on another event loop and may close while a task starts.
        Its short-lived app-server never owns the task's connection.
        """
        client = await self._client(shared=False)
        try:
            if not client.account or client.account.get("type") != "chatgpt":
                return {}
            models = {}
            for model, row in (await self._model_rows(client)).items():
                name = row.get("displayName")
                models[model] = name if isinstance(name, str) and name else model
            return models
        finally:
            await client.close()

    @staticmethod
    async def _model_rows(client: CodexClient) -> dict[str, dict]:
        """Codex's model/list rows for visible models that accept screenshots."""
        rows = {}
        params: dict[str, Any] = {"includeHidden": False}
        for _ in range(50):
            page = await client.request("model/list", params, timeout=10)
            for row in page["data"]:
                if row.get("hidden") or "image" not in row.get("inputModalities", []):
                    continue
                model = row.get("model")
                if isinstance(model, str) and model and model != "default":
                    rows[model] = row
            if not page.get("nextCursor"):
                return rows
            params["cursor"] = page["nextCursor"]
        raise ProviderError("Codex returned too many model pages")

    def _notice(self, text: str) -> None:
        if text not in self._noticed:
            self._noticed.add(text)
            if self.on_notice:
                self.on_notice(text)

    async def _choose(self, client: CodexClient) -> tuple[str, str]:
        """The model and service tier this step asks for, "" for Codex's own.
        A model the user picked always wins: speed then sets only the tier.
        The local app-server answers model/list in 7 to 30 ms, with no model call."""
        if self.speed == "balanced" or (self.model and self.speed == "fast"):
            return self.model, ""
        if self._rows is None:
            try:
                self._rows = await self._model_rows(client)
            except (ProviderError, KeyError, TypeError, AttributeError):
                self._rows, self._list_failed = {}, True
        model = self.model
        if not model:
            if FAST_MODEL not in self._rows:
                why = f"Codex does not list {FAST_MODEL} for your account"
                if self._list_failed:
                    why = "Kitewake could not read the model list from Codex"
                self._notice(f"{why}, so this task runs at Balanced speed.")
                return "", ""
            model = FAST_MODEL
        if self.speed == "fast":
            return model, ""
        row = self._rows.get(model)
        if row is not None and not any(t.get("id") == PRIORITY for t in row.get("serviceTiers") or []):
            self._notice(f"Codex does not offer the priority tier for {model}, so this task runs without it.")
            return model, ""
        if why := client.tier_refused.get(model):
            self._notice(why)
            return model, ""
        return model, PRIORITY

    async def warm(self) -> None:
        """Start the shared app-server now (no turn, nothing sent about the
        screen), so the first request does not wait for it, and the threads
        the last task used (prestart_recent). A failure here changes nothing:
        the first request reports it as before. It also asks Codex which
        models the account has (offers), a local answer in 7 to 30 ms."""
        client = await self._client()
        with contextlib.suppress(ProviderError, KeyError, TypeError, AttributeError):
            prestart_recent(client, await self._listed(client))

    async def _listed(self, client: CodexClient) -> set[str]:
        if client.models is None:
            client.models = set(await self._model_rows(client))
        return client.models - client.refused

    def offers(self, model: str) -> bool:
        """Codex lists this model for the account and has not refused it, as
        far as is known now. Never waits: False until warm() or a step asked."""
        client = _CLIENTS.get(tuple(self._argv or ()))
        return bool(client and not client.closed and client.models and model in client.models - client.refused)

    def with_model(self, model: str) -> "ChatGPTProvider":
        """Another model on this provider's app-server, with the same lockdown. The user's Speed is the planner's:
        this model never asks for the priority tier, which uses more of the plan."""
        other = copy.copy(self)
        other.speed = "balanced"
        other.cut_claims, other.on_asked = False, None
        other.model, other.name, other.timing = model, f"chatgpt:{model}", StreamTiming()
        return other

    async def prepare(self, instructions: str) -> bool:
        """Start the thread for a coming stream() with these instructions
        (prestart_thread). False when Codex does not list this model for the
        account, or refused it before. No model is called."""
        client = await self._client()
        if self.model not in await self._listed(client):
            return False
        prestart_thread(client, self._thread_params(thread_instructions(instructions), self.model, ""))
        return True

    async def refuse(self) -> None:
        """Codex would not run this model: never ask this app-server for it again."""
        (await self._client()).refused.add(self.model)

    def _thread_params(self, instructions: str, model: str, tier: str) -> dict:
        p: dict[str, Any] = {
            "baseInstructions": instructions,
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "ephemeral": True,
            "config": {"web_search": "disabled"},
            "serviceName": "freefall",
        }
        if self.workdir:
            p["cwd"] = self.workdir
        if model:
            p["model"] = model
        if tier:
            p["serviceTier"] = tier
        return p

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        client = await self._client()
        instructions, items = build_input(messages, images)
        model, tier = await self._choose(client)
        started = False
        # aclosing: a stopped step interrupts its Codex turn now, not when the inner generator is collected.
        try:
            async with contextlib.aclosing(self._turn(client, instructions, items, model, tier)) as turn:
                async for part in turn:
                    started = True
                    yield part
            return
        except ProviderError as exc:
            if started and isinstance(exc, TurnFailed):
                # Lines of this reply already ran, so the turn is never planned again on the screenshot from
                # before them. The step ends with them, and the next one plans on a new screenshot. If Codex
                # still fails then, that step fails before any line runs, and the task ends with its error.
                self.timing.failed = str(exc)
                return
            if not tier or started or client.closed or not TIER_REFUSED.search(str(exc)):
                raise
            why = f"Codex refused the priority tier, so this task runs without it. {exc}"
        client.tier_refused[model] = why
        self._notice(why)
        async with contextlib.aclosing(self._turn(client, instructions, items, model, "")) as turn:
            try:
                async for part in turn:
                    started = True
                    yield part
            except TurnFailed as exc:
                if not started:
                    raise
                self.timing.failed = str(exc)

    async def _turn(
        self, client: CodexClient, instructions: str, items: list[dict], model: str, tier: str
    ) -> AsyncIterator[str]:
        """One turn on one thread."""
        by_speed = bool(model) and not self.model
        speed_model = model if by_speed else ""
        thread_params = self._thread_params(instructions, model, tier)
        spare = await take_thread(client, thread_params)
        thread_id = spare or await self._start_thread(client, thread_params, speed_model)
        queue = client.subscribe(thread_id)
        turn_id = ""
        finished = ended = offline = False
        reply = ReplyLines(self.cut_claims)
        try:
            turn_params: dict[str, Any] = {"threadId": thread_id, "input": items}
            if self.effort:
                turn_params["effort"] = self.effort
            try:
                turn = await client.request("turn/start", turn_params, speed_model=speed_model)
            except ProviderError as exc:
                if not spare or client.closed or isinstance(exc.__cause__, TimeoutError):
                    raise  # an unanswered turn/start may still run: never start a second turn
                # Codex refused the thread started ahead ("thread not found"): one fresh thread.
                client.unsubscribe(thread_id)
                thread_id = await self._start_thread(client, thread_params, speed_model)
                queue = client.subscribe(thread_id)
                turn = await client.request(
                    "turn/start", {**turn_params, "threadId": thread_id}, speed_model=speed_model
                )
            turn_id = str(((turn or {}).get("turn") or {}).get("id") or "")
            self.timing.mark_headers()
            # A deadline per read, never around the yields below: those would
            # make it cancel the brain's own task. asyncio.timeout, not
            # wait_for: on Python 3.11, wait_for drops a cancel that lands as
            # the message arrives, and the brain then waits forever for a
            # turn it cancelled (an early done during the Codex turn).
            now = asyncio.get_running_loop().time
            deadline = now() + self.turn_timeout_s
            waiting_since = now()  # for a sign that the model answers
            while True:
                if not offline:
                    waiting_since = now()
                until = min(deadline, waiting_since + self.silence_s)
                if deadline - now() <= 0:
                    raise TimeoutError
                async with asyncio.timeout_at(until):
                    msg = await queue.get()
                if msg is None:
                    stopped = "the Codex CLI stopped mid-turn"
                    stopped += f": {client.t.stderr_tail()}" if client.t.stderr_tail() else ""
                    raise TurnFailed(stopped) from CodexStopped(stopped)
                method = msg.get("method")
                params = msg.get("params") or {}
                item = params.get("item") or {}
                lines: list[Delta] = []
                offline = False
                if "id" in msg:  # a request from Codex: an approval or a tool, never allowed
                    await self._deny(client, msg)
                    raise ProviderError(
                        f"Codex asked for {method or 'a tool'}, which Freefall does not allow; the step was stopped"
                    )
                if method == "item/started":
                    kind = item.get("type")
                    if kind not in ALLOWED_ITEMS:
                        raise ProviderError(
                            f"Codex started a {kind} step, which Freefall does not allow; the step was stopped"
                        )
                    if kind == "userMessage":
                        # This thread is set up and the model is being asked: set the next step's up meanwhile.
                        prestart_thread(client, thread_params)
                        if self.on_asked:
                            self.on_asked()
                    elif kind == "agentMessage":
                        reply.start(item)
                elif method == "item/agentMessage/delta":
                    lines = reply.feed(str(params.get("itemId") or ""), str(params.get("delta") or ""))
                    ended = reply.claimed
                elif method == "item/completed" and item.get("type") == "agentMessage":
                    lines = reply.finish(item)
                elif method == "thread/tokenUsage/updated":
                    last = (params.get("tokenUsage") or {}).get("last") or {}
                    self.timing.input_tokens = last.get("inputTokens", self.timing.input_tokens)
                    self.timing.output_tokens = last.get("outputTokens", self.timing.output_tokens)
                    if reply.complete:
                        # Codex reports usage when the model's reply has ended. The step ends with it: a turn
                        # that went on would plan more without a new screenshot. The finally below interrupts it.
                        lines, ended = reply.end(), True
                elif method == "warning" and tier and TIER_REFUSED.search(str(params.get("message") or "")):
                    self._notice(f"Codex: {str(params['message'])[:300]}")  # it runs the turn without the tier
                elif method == "error" and not params.get("willRetry"):
                    err = params.get("error") or {}
                    raise turn_failed("Codex error", err, model, by_speed=by_speed)
                elif method == "error":
                    if reply.complete and not CUT_REPLY.search(str((params.get("error") or {}).get("message") or "")):
                        # The connection was lost after the model finished its message: nothing is missing.
                        lines, ended = reply.end(), True
                    else:
                        reply.restart()
                        err = params.get("error") or {}
                        if NO_NETWORK.search(f"{err.get('message')} {err.get('additionalDetails')}"):
                            offline = True  # this says that nothing arrives
                            self._notice("Codex has no connection and keeps trying. Check your internet connection.")
                elif method == "turn/completed":
                    finished = ended = True
                    t = params.get("turn") or {}
                    if t.get("status") == "failed":
                        err = t.get("error") or {}
                        raise turn_failed("Codex turn failed", err, model, by_speed=by_speed)
                    if t.get("status") == "completed":
                        lines = reply.end()
                for line in lines:
                    self.timing.mark_token()
                    yield line
                if ended:
                    break
        except TimeoutError as exc:
            if until == deadline and not offline:
                raise TurnFailed(f"the Codex turn took longer than {self.turn_timeout_s:.0f} s") from exc
            # The threads started ahead may hold a connection that died with this one's.
            client.drop_spares()
            why = "had no connection" if offline else "sent nothing"
            lost = f"Codex {why} for {now() - waiting_since:.0f} s"
            raise TurnFailed(lost) from ConnectionLost(lost)
        finally:
            client.unsubscribe(thread_id)
            if turn_id and not finished and not client.closed:
                # Done with the lines, or stopped (Esc twice, a new utterance,
                # an error): stop Codex too. Fire and forget, so cancellation
                # is never held up. Late messages for this thread are dropped
                # or refused by CodexClient._read_loop.
                try:
                    task = asyncio.ensure_future(
                        client.request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id}, timeout=5)
                    )
                    task.add_done_callback(lambda t: t.cancelled() or t.exception())
                except RuntimeError:
                    pass  # the event loop is already shutting down
            self.timing.mark_done()

    @staticmethod
    async def _start_thread(client: CodexClient, params: dict, speed_model: str = "") -> str:
        started = await client.request("thread/start", params, speed_model=speed_model)
        thread_id = str(((started or {}).get("thread") or {}).get("id") or "")
        if not thread_id:
            raise ProviderError("Codex thread/start returned no thread id")
        return thread_id

    @staticmethod
    async def _deny(client: CodexClient, msg: dict) -> None:
        method = msg.get("method")
        if method in _V2_APPROVALS:
            await client.reply(msg, {"decision": "cancel"})
        elif method in _V1_APPROVALS:
            await client.reply(msg, {"decision": "abort"})
        else:
            await client.reply(msg, error={"code": -32601, "message": "not supported by Freefall"})


def create(model: str, config: Any) -> ChatGPTProvider:
    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".freefall").expanduser()
    return ChatGPTProvider(
        model,
        codex_bin=find_codex(config),
        workdir=str(data_dir / "chatgpt-workdir"),
        effort=getattr(config, "codex_effort", "low"),
        speed=getattr(config, "codex_speed", "balanced"),
        find=lambda: find_codex(config),
    )
