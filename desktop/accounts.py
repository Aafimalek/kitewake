"""Agent apps on this PC whose sign-in Kitewake cannot plan with, so the first run points to the key that works.

The Windows counterpart of app/Sources/FreefallCore/AgentAccounts.swift. The Mac runs each CLI's status
command; Kitewake only looks where Claude Code and the Antigravity CLI install, and never runs them or reads
their files, the same boundary as the ChatGPT plan, which only the Microsoft Store Codex may serve
(choice.chatgpt_signed_in). Both cards lead to an API key, whatever the sign-in state.
"""

import glob
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Agent:
    name: str
    vendor: str  # the key that works instead
    line: str
    button: str
    places: tuple  # globs under environment folders, "{LOCALAPPDATA}/..."


AGENTS = (
    Agent(
        "Claude Code",
        "anthropic",
        "Claude Code is installed. Anthropic lets only its own apps use a Claude plan, so add an Anthropic API key "
        "instead.",
        "Add Anthropic key",
        (
            "{LOCALAPPDATA}/Microsoft/WinGet/Packages/Anthropic.ClaudeCode_*/claude.exe",
            "{USERPROFILE}/.local/bin/claude.exe",
            "{APPDATA}/npm/claude.cmd",
        ),
    ),
    Agent(
        "Antigravity",
        "gemini",
        "The Antigravity CLI is installed. Kitewake cannot use an Antigravity sign-in yet; a Gemini API key works "
        "today.",
        "Add Gemini key",
        (
            "{LOCALAPPDATA}/agy/bin/agy.exe",
            "{LOCALAPPDATA}/Microsoft/WinGet/Packages/Google.AntigravityCLI_*/agy.exe",
        ),
    ),
)


def installed(env=None):
    """The agents found on this PC, in AGENTS order. A folder variable that is not set finds nothing."""
    folders = {name: glob.escape(value) for name, value in (os.environ if env is None else env).items()}
    found = []
    for agent in AGENTS:
        for place in agent.places:
            try:
                pattern = place.format_map(folders)  # a folder's own [ or * is matched literally
            except KeyError:
                continue
            if any(os.path.isfile(path) for path in glob.glob(pattern)):
                found.append(agent)
                break
    return found
